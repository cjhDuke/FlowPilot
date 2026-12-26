import {createGitHubPR} from './github-pr.js'
import {createConfirmController, createConfirmDialog} from './confirm-dialog.js'
import {useAnimatedPresence} from './sheet-motion.js'
import {
  forgetRecent, readLastRepo, readRecent, rememberLastRepo, rememberRecent, preloadTopology,
} from './git-tree.js?v=glisse9'

const pathValue = item => typeof item === 'string' ? item : item?.repo || item?.path || ''
export function mergeProjectPaths(recent = [], known = [], currentRepo = '') {
  return [...new Set([currentRepo, ...recent, ...known].map(pathValue).map(value => value.trim()).filter(Boolean))]
}
export function canRemoveProjectPath(value, recent = [], known = [], currentRepo = '') {
  const target = pathValue(value)
  return Boolean(target && recent.map(pathValue).includes(target) && !known.map(pathValue).includes(target) && target !== currentRepo)
}
export function projectPathAction(inspectResult) {
  if (!inspectResult || inspectResult.exists === false || inspectResult.is_missing) return 'missing'
  return inspectResult.is_git_repo ? 'bind' : 'confirm_init'
}

export function createProjectSettings(React, glass, request, Choice) {
  const {createElement: h, useEffect, useId, useState, useRef, useCallback} = React
  const {Button, Modal, Input} = glass
  const GitHubPR = createGitHubPR(React, glass, request, Choice)
  const ConfirmDialog = createConfirmDialog(React, glass)
  const useConfirmDialog = createConfirmController(React, ConfirmDialog)

  function ProjectDialog({open = true, project, initialPath, onSave, onClose, confirm}) {
    const [repo, setRepo] = useState(initialPath ?? (project.repo || readLastRepo()))
    const [source, setSource] = useState(project.source || 'local')
    const [remote, setRemote] = useState(project.github_remote || 'upstream')
    const [recent, setRecent] = useState(readRecent)
    const [known, setKnown] = useState([])
    const [busy, setBusy] = useState(false)
    const [picking, setPicking] = useState(false)
    const [error, setError] = useState('')
    const [menuOpen, setMenuOpen] = useState(false)
    const recentMenuMotion = useAnimatedPresence(React, menuOpen, {mode: 'popover'})
    const [pendingInit, setPendingInit] = useState(null)
    const locked = busy || picking
    const wrap = useRef(null)
    const toggleRef = useRef(null)
    const menuRef = useRef(null)
    const menuId = useId()
    const initPending = pendingInit && pendingInit.path === repo.trim() ? pendingInit : null
    useEffect(() => {
      if (!open) { setMenuOpen(false); return }
      setRepo(initialPath ?? (project.repo || readLastRepo()))
      setSource(project.source || 'local')
      setRemote(project.github_remote || 'upstream')
      setRecent(readRecent())
      setBusy(false)
      setPicking(false)
      setError('')
      setMenuOpen(false)
      setPendingInit(null)
      let live = true
      request('/kanban/projects').then(data => {
        if (live) setKnown(data.items || [])
      }).catch(() => {})
      return () => { live = false }
    }, [open, initialPath, project.repo, project.source, project.github_remote])
    const paths = mergeProjectPaths(recent, known, project.repo)
    useEffect(() => {
      if (!menuOpen) return
      const outside = event => { if (!wrap.current?.contains(event.target)) setMenuOpen(false) }
      const escape = event => {
        if (event.key !== 'Escape') return
        event.preventDefault()
        event.stopPropagation()
        setMenuOpen(false)
        toggleRef.current?.focus()
      }
      document.addEventListener('pointerdown', outside)
      document.addEventListener('keydown', escape)
      return () => { document.removeEventListener('pointerdown', outside); document.removeEventListener('keydown', escape) }
    }, [menuOpen])
    useEffect(() => {
      if (!menuOpen) return
      menuRef.current?.querySelector('[data-project-option]')?.focus()
    }, [menuOpen])
    function closeMenu(refocus = false) {
      setMenuOpen(false)
      if (refocus) toggleRef.current?.focus()
    }
    function handleToggleKeyDown(event) {
      if (event.key === 'Escape' && menuOpen) {
        event.preventDefault()
        event.stopPropagation()
        closeMenu(true)
        return
      }
      if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return
      event.preventDefault()
      event.stopPropagation()
      if (!menuOpen) { setMenuOpen(true); return }
      const options = menuRef.current ? Array.from(menuRef.current.querySelectorAll('[data-project-option]')) : []
      if (options.length) options[event.key === 'ArrowUp' ? options.length - 1 : 0].focus()
    }
    function handleMenuKeyDown(event) {
      if (event.key === 'Escape') {
        event.preventDefault()
        event.stopPropagation()
        closeMenu(true)
        return
      }
      const options = menuRef.current ? Array.from(menuRef.current.querySelectorAll('[data-project-option]')) : []
      if (!options.length) return
      const index = options.indexOf(document.activeElement)
      let next = null
      if (event.key === 'ArrowDown') next = index < 0 ? 0 : (index + 1) % options.length
      else if (event.key === 'ArrowUp') next = index < 0 ? options.length - 1 : (index - 1 + options.length) % options.length
      else if (event.key === 'Home') next = 0
      else if (event.key === 'End') next = options.length - 1
      if (next === null) return
      event.preventDefault()
      event.stopPropagation()
      options[next].focus()
    }
    function changeRepo(value) {
      setRepo(value)
      if (pendingInit && pendingInit.path !== value.trim()) setPendingInit(null)
      setError('')
    }
    function selectPath(value) {
      changeRepo(value)
      closeMenu(true)
    }
    async function removeRecent(value) {
      closeMenu()
      const ok = await confirm({
        title: '移除最近项目',
        message: '从最近项目中移除 ' + value + '？只删除历史记录，不会删除磁盘目录。',
        confirmLabel: '移除',
        cancelLabel: '取消',
        danger: true,
      })
      toggleRef.current?.focus()
      if (ok) setRecent(forgetRecent(value))
    }
    async function commit(targetPath, initGit = false) {
      const saved = await request('/kanban/settings', 'PUT', {
        repo: targetPath, source, github_remote: remote, init_git: initGit,
      })
      rememberLastRepo(saved.repo)
      rememberRecent(saved.repo)
      onSave(saved)
    }
    async function browse() {
      if (locked) return
      closeMenu()
      setPicking(true)
      setError('')
      try {
        const res = await request('/kanban/projects/pick-folder', 'POST', {
          initial_path: repo.trim(), title: '选择或新建项目文件夹',
        })
        if (res.cancelled) return
        changeRepo(res.path || '')
        setPendingInit(res.path && !res.is_git_repo ? {path: res.path, isEmpty: Boolean(res.is_empty)} : null)
      } catch (problem) {
        setError(String(problem))
      } finally {
        setPicking(false)
      }
    }
    async function save(event) {
      event.preventDefault()
      if (locked) return
      setBusy(true)
      setError('')
      try {
        const target = repo.trim()
        if (!target) { await commit('', false); return }
        if (pendingInit?.path === target) { await commit(target, true); return }
        const inspected = await request('/kanban/projects/inspect', 'POST', {path: target})
        const action = projectPathAction(inspected)
        if (action === 'missing') { setError('找不到该文件夹，请检查项目路径。'); setBusy(false); return }
        if (action === 'confirm_init') {
          setPendingInit({path: target, isEmpty: Boolean(inspected.is_empty)})
          setBusy(false)
          return
        }
        await commit(target, false)
      } catch (problem) {
        setError(String(problem))
        setBusy(false)
      }
    }
    return h(Modal, {open: Boolean(open), title: '项目设置', className: 'fp-dialog kanban-dialog kanban-repo-dialog',
      dismissible: !locked, closeButton: true, onOpenChange: open => { if (!open && !locked) onClose() },
      footer: h(React.Fragment, null,
        h(Button, {type: 'button', size: 'md', onClick: onClose, disabled: locked}, '取消'),
        h(Button, {type: 'submit', form: 'project-settings', size: 'md', variant: 'filled', loading: busy,
          disabled: locked || (!project.repo && !repo.trim())},
          initPending ? '确认初始化并绑定' : repo.trim() ? '保存项目' : '解除绑定'))},
      h('form', {id: 'project-settings', className: 'kanban-form', onSubmit: save},
        h('p', {className: 'kanban-claim-copy'}, 'Git 树与需求看板共用此仓库。'),
        h('section', {className: 'project-path-field', ref: wrap},
          h('div', {className: 'project-path-head'}, h('strong', null, '项目路径'),
            h('div', {className: 'project-path-actions'},
              paths.length > 0 && h(Button, {type: 'button', size: 'sm', className: 'project-recent-toggle', disabled: locked,
                ref: toggleRef, 'aria-expanded': menuOpen, 'aria-haspopup': 'true',
                'aria-controls': menuOpen ? menuId : undefined, onKeyDown: handleToggleKeyDown,
                onClick: () => setMenuOpen(open => !open)}, '最近项目 (' + paths.length + ')'),
              h(Button, {type: 'button', size: 'sm', loading: picking, disabled: locked, onClick: browse}, '浏览 / 新建'))),
          h('div', {className: 'project-path-combo'},
            h('div', {className: 'project-path-row'},
              h(Input, {value: repo, maxLength: 4096, disabled: locked, onValueChange: changeRepo,
                placeholder: '输入项目文件夹路径', 'aria-label': '项目路径'})),
            recentMenuMotion.present && h('div', {className: 'project-recent-menu', id: menuId, role: 'group', 'aria-label': '最近项目',
              ref: node => { menuRef.current = node; recentMenuMotion.ref.current = node },
              style: recentMenuMotion.exiting ? {pointerEvents: 'none'} : undefined,
              onKeyDown: handleMenuKeyDown},
              ...paths.map(value => h('div', {className: 'project-recent-item' + (value === repo.trim() ? ' is-current' : ''), key: value},
                h('button', {type: 'button', title: value, 'data-project-option': '',
                  'aria-current': value === repo.trim() ? 'true' : undefined, onClick: () => selectPath(value)},
                  h('span', null, value), value === repo.trim() && h('span', {'aria-hidden': true}, '✓')),
                canRemoveProjectPath(value, recent, known, project.repo) && h('button', {type: 'button', className: 'project-recent-remove',
                  'aria-label': '从最近项目移除 ' + value, onClick: () => removeRecent(value),
                  onContextMenu: event => { event.preventDefault(); removeRecent(value) }}, '移除'))))),
          initPending && h('div', {className: 'project-init-confirm'},
            h('p', null, `${initPending.isEmpty ? '所选文件夹为空' : '所选文件夹包含已有文件'}，将初始化 Git 仓库并绑定。`),
            h('div', null,
              h(Button, {type: 'button', size: 'sm', disabled: locked, onClick: () => {
                setPendingInit(null)
                wrap.current?.querySelector('input')?.focus()
              }}, '返回修改')))),
        h('label', null, '需求来源', h(Choice, {disabled: locked, value: source, onValueChange: setSource,
          items: [{value: 'local', label: '本机（SQLite）'}, {value: 'github', label: 'GitHub Issues'}],
          'aria-label': '需求来源'})),
        source === 'github' && h('label', null, 'Issue 仓库', h(Choice, {
          value: remote, disabled: locked, onValueChange: setRemote, 'aria-label': 'Issue 仓库远端',
          items: [{value: 'upstream', label: 'upstream · 原始仓库'}, {value: 'origin', label: 'origin · 当前远端'}],
        })),
        error && h('p', {className: 'kanban-error', role: 'alert'}, error)))
  }

  return function useProjectSettings(notify) {
    const [project, setProject] = useState(null)
    const [dialog, setDialog] = useState(null)
    const lastDialogRef = useRef(null)
    if (dialog) lastDialogRef.current = dialog
    const [accountOpen, setAccountOpen] = useState(false)
    const [status, setStatus] = useState(null)
    const sequence = useRef(0)
    const [confirm, confirmDialog] = useConfirmDialog()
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
        project && lastDialogRef.current && h(ProjectDialog, {
          open: Boolean(dialog), project, initialPath: lastDialogRef.current.initialPath,
          onSave: apply, onClose: () => setDialog(null), confirm}),
        h(GitHubPR, {repo, data: null, status, open: accountOpen, initialView: 'connect',
          ignoreUpstream: true, onOpenChange: setAccountOpen, onStatusRefresh: refresh, onNotify: notify}),
        confirmDialog),
    }
  }
}
