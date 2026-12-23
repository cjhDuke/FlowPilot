import {createGitHubPR} from './github-pr.js'
import {
  forgetRecent, readLastRepo, readRecent, rememberLastRepo, rememberRecent, preloadTopology,
} from './git-tree.js?v=glisse9'

export function createProjectSettings(React, glass, request, Choice) {
  const {createElement: h, useEffect, useState, useRef, useCallback} = React
  const {Button, Modal, Input} = glass
  const GitHubPR = createGitHubPR(React, glass, request, Choice)

  function ProjectDialog({project, initialPath, onSave, onClose}) {
    const [repo, setRepo] = useState(initialPath ?? (project.repo || readLastRepo()))
    const [source, setSource] = useState(project.source || 'local')
    const [remote, setRemote] = useState(project.github_remote || 'upstream')
    const [recent, setRecent] = useState(readRecent)
    const [known, setKnown] = useState([])
    const [busy, setBusy] = useState(false)
    const [error, setError] = useState('')
    useEffect(() => {
      let live = true
      request('/kanban/projects').then(data => {
        if (live) setKnown(data.items || [])
      }).catch(() => {}) // Manual entry remains available.
      return () => { live = false }
    }, [])
    const paths = [...new Set([...recent, ...known, project.repo].filter(Boolean))]
    async function save(event) {
      event.preventDefault()
      if (busy) return
      setBusy(true)
      setError('')
      try {
        const saved = await request('/kanban/settings', 'PUT', {
          repo: repo.trim(), source, github_remote: remote,
        })
        rememberLastRepo(saved.repo)
        rememberRecent(saved.repo)
        onSave(saved)
      } catch (problem) {
        setError(String(problem))
        setBusy(false)
      }
    }
    return h(Modal, {open: true, title: '项目设置', className: 'fp-dialog kanban-dialog kanban-repo-dialog',
      dismissible: !busy, closeButton: false, onOpenChange: open => { if (!open && !busy) onClose() },
      footer: h(React.Fragment, null,
        h(Button, {onClick: onClose, disabled: busy}, '取消'),
        h(Button, {type: 'submit', form: 'project-settings', variant: 'filled', loading: busy,
          disabled: busy || (!project.repo && !repo.trim())}, repo.trim() ? '保存项目' : '解除绑定'))},
      h('form', {id: 'project-settings', className: 'kanban-form', onSubmit: save},
        h('p', {className: 'kanban-claim-copy'}, 'Git 树和需求看板共用此仓库。切换项目会同时更新两个页面。'),
        paths.length > 0 && h('label', null, '最近仓库与已有项目',
          h(Choice, {disabled: busy, items: paths.map(value => ({value, label: value,
            removable: recent.includes(value) && !known.includes(value) && value !== project.repo})),
            value: paths.includes(repo) ? repo : '', placeholder: '选择已有项目', onValueChange: setRepo,
            onItemRemove: value => {
              if (window.confirm('从最近仓库中移除 ' + value + '？只删除历史记录，不会删除磁盘目录。')) {
                setRecent(forgetRecent(value))
              }
            }, 'aria-label': '已有项目'})),
        h('label', null, '本地 Git 仓库',
          h(Input, {value: repo, maxLength: 4096, disabled: busy, onValueChange: setRepo,
            placeholder: '输入仓库文件夹路径', 'aria-label': '项目仓库路径'})),
        h('label', null, '需求来源', h(Choice, {disabled: busy, value: source, onValueChange: setSource,
          items: [{value: 'local', label: '本机（SQLite）'}, {value: 'github', label: 'GitHub Issues'}],
          'aria-label': '需求来源'})),
        source === 'github' && h('label', null, 'Issue 仓库', h(Choice, {
          value: remote, disabled: busy, onValueChange: setRemote, 'aria-label': 'Issue 仓库远端',
          items: [{value: 'upstream', label: 'upstream · 原始仓库'}, {value: 'origin', label: 'origin · 当前远端'}],
        })),
        error && h('p', {className: 'kanban-error', role: 'alert'}, error)))
  }

  return function useProjectSettings(notify) {
    const [project, setProject] = useState(null)
    const [dialog, setDialog] = useState(null)
    const [accountOpen, setAccountOpen] = useState(false)
    const [status, setStatus] = useState(null)
    const sequence = useRef(0)
    const repo = project?.repo || ''
    useEffect(() => {
      let live = true
      request('/kanban/settings').then(saved => {
        if (live) setProject(saved)
      }).catch(error => {
        if (live) {
          notify(String(error))
          setProject({})
        }
      })
      return () => { live = false }
    }, [])
    const refresh = useCallback(async () => {
      const id = ++sequence.current
      let next
      try {
        next = await request('/github/status' + (repo ? '?repo=' + encodeURIComponent(repo) : ''))
      } catch (error) {
        next = {connected: false, repository_error: String(error), unavailable: true}
      }
      if (sequence.current === id) setStatus(next)
      return next
    }, [repo])
    useEffect(() => {
      if (!project) return
      refresh()
      window.addEventListener('focus', refresh)
      return () => {
        sequence.current++
        window.removeEventListener('focus', refresh)
      }
    }, [project, refresh])
    useEffect(() => {
      if (!status?.unavailable) return
      const timer = setTimeout(refresh, 30000)
      return () => clearTimeout(timer)
    }, [status, refresh])
    useEffect(() => {
      if (!repo) return
      const timer = setTimeout(() => preloadTopology(request, repo), 450)
      return () => clearTimeout(timer)
    }, [repo])
    function apply(saved) {
      setDialog(null)
      setStatus(null)
      setProject(saved)
      if (saved.github_target_error) notify(saved.github_target_error)
      else if (saved.repo && saved.source === 'github') {
        request('/kanban/github/sync', 'POST', {repo: saved.repo}).catch(error => notify(String(error)))
      }
    }
    return {
      project, repo, status, refresh,
      open: initialPath => setDialog({initialPath}),
      openAccount: () => { setAccountOpen(true); refresh() },
      dialogs: h(React.Fragment, null,
        dialog && project && h(ProjectDialog, {project, initialPath: dialog.initialPath,
          onSave: apply, onClose: () => setDialog(null)}),
        accountOpen && h(GitHubPR, {repo, data: null, status, open: true, initialView: 'connect',
          ignoreUpstream: true, onOpenChange: setAccountOpen, onStatusRefresh: refresh, onNotify: notify})),
    }
  }
}
