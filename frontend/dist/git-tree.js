import {foldMergedTracks, graphGeometry, layoutGraph, topologyLayout} from './git-graph.js'

const STATUS = {
  developing: {label: '开发中', tone: 'doing'},
  testing: {label: '测试通过', tone: 'testing'},
  ready: {label: '待提交', tone: 'ready'},
  blocked: {label: '阻塞', tone: 'blocked'},
  integrated: {label: '已集成', tone: 'done'},
}
const STATUS_ITEMS = Object.entries(STATUS).map(([value, item]) => ({value, label: item.label}))
const RECENT_KEY = 'flowpilot.git.repos'
const FOLD_KEY = 'flowpilot.git.foldMerged'
const COLLAPSE_KEY = 'flowpilot.git.collapseCommits'
const REMOTE_LABEL_KEY = 'flowpilot.git.hideRemoteLabels'
const LANE_WIDTH = 18
const ROW_HEIGHT = 46

function dateText(value) {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString('zh-CN', {
    month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false,
  })
}

function shortRef(ref) {
  if (ref.group === 'tag') return `tag ${ref.name}`
  return ref.name
}

function refKind(ref) {
  if (ref.group === 'tag') return '标签'
  if (ref.group === 'remote') return '远端'
  if (ref.group === 'head') return 'HEAD'
  return '分支'
}

function withRepo(repo, params = {}) {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && String(value) !== '') search.set(key, String(value))
  }
  if (repo) search.set('repo', repo)
  const text = search.toString()
  return text ? `?${text}` : ''
}

function problemText(problem) {
  return String(problem).replace(/^Error:\s*/, '')
}

function readRecent() {
  try {
    const value = JSON.parse(localStorage.getItem(RECENT_KEY) || '[]')
    return Array.isArray(value) ? value.filter(item => typeof item === 'string').slice(0, 6) : []
  } catch {
    return []
  }
}

function rememberRecent(path) {
  if (!path) return readRecent()
  const next = [path, ...readRecent().filter(item => item !== path)].slice(0, 6)
  try {
    localStorage.setItem(RECENT_KEY, JSON.stringify(next))
  } catch {
    // Local storage is optional; the path stays usable for this session.
  }
  return next
}

function readFoldMerged() {
  try {
    return localStorage.getItem(FOLD_KEY) !== '0'
  } catch {
    return true
  }
}

function rememberFoldMerged(value) {
  try {
    localStorage.setItem(FOLD_KEY, value ? '1' : '0')
  } catch {
    // The current session still keeps the selected state.
  }
}

function readDisplayFlag(key, fallback) {
  try {
    const value = localStorage.getItem(key)
    return value === null ? fallback : value === '1'
  } catch {
    return fallback
  }
}

function rememberDisplayFlag(key, value) {
  try {
    localStorage.setItem(key, value ? '1' : '0')
  } catch {
    // The current session still keeps the selected state.
  }
}

function statusTone(status) {
  return STATUS[status]?.tone || 'doing'
}

function statusLabel(status) {
  return STATUS[status]?.label || status || '未设置'
}

export function createGitTree(React, glass, request, Choice) {
  const {createElement: h, useEffect, useMemo, useState} = React
  const {Button, Input, Modal, SearchField, SegmentedControl} = glass
  const glyph = path => h('svg', {viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor',
    strokeWidth: 1.7, strokeLinecap: 'round', strokeLinejoin: 'round', 'aria-hidden': true},
  h('path', {d: path}))
  const icons = {
    refresh: glyph('M20 11a8 8 0 1 0-2.3 6M20 4v7h-7'),
    copy: glyph('M8 8h12v12H8zM16 5V3H4v12h2'),
    external: glyph('M14 4h6v6M20 4l-9 9M18 14v5H5V6h5'),
    folder: glyph('M2 6Q2 4 4 4H9L12 7H20Q22 7 22 9V18Q22 20 20 20H4Q2 20 2 18ZM2 10H22'),
    branch: glyph('M6 4v12a3 3 0 0 0 3 3h3M6 9h6a3 3 0 0 1 3 3v1M6 21a2 2 0 1 0 0-4 2 2 0 0 0 0 4ZM15 9a2 2 0 1 0 0-4 2 2 0 0 0 0 4Z'),
    fork: glyph('M7 3v6a4 4 0 0 0 4 4h6M7 21v-4a4 4 0 0 1 4-4M17 9l4 4-4 4'),
    sliders: glyph('M4 7h10M18 7h2M4 17h4M12 17h8M14 4v6M8 14v6'),
    close: glyph('M6 6l12 12M18 6 6 18'),
  }
  const btn = (label, onClick, props = {}) => h(Button, {type: 'button', onClick, ...props}, label)

  function RefBadge({item, current}) {
    return h('span', {className: `git-ref ${item.group}${current ? ' current' : ''}`,
      title: `${refKind(item)} · ${item.name}`},
    item.group === 'head' ? 'HEAD' : shortRef(item))
  }

  function CopyButton({value, label = '复制'}) {
    const [done, setDone] = useState(false)
    async function copy() {
      try {
        await navigator.clipboard.writeText(value)
      } catch {
        const area = document.createElement('textarea')
        area.value = value
        area.style.position = 'fixed'
        area.style.opacity = '0'
        document.body.appendChild(area)
        area.select()
        document.execCommand('copy')
        area.remove()
      }
      setDone(true)
      window.setTimeout(() => setDone(false), 1400)
    }
    return btn(done ? '已复制' : label, copy, {size: 'sm', icon: icons.copy})
  }

  function Diff({text}) {
    const lines = (text || '').split('\n')
    const shown = lines.length > 4000 ? lines.slice(0, 4000) : lines
    return h('pre', {className: 'git-diff'},
      ...shown.map((line, index) => {
        let tone = 'ctx'
        if (line.startsWith('+++') || line.startsWith('---')) tone = 'meta'
        else if (line.startsWith('@@')) tone = 'hunk'
        else if (line.startsWith('+')) tone = 'add'
        else if (line.startsWith('-')) tone = 'del'
        return h('span', {key: index, className: tone}, line + '\n')
      }))
  }

  function CommitDetail({detail, busy, error, onSelect, onClose}) {
    const closeButton = onClose && btn(null, onClose, {size: 'sm', icon: icons.close,
      className: 'git-detail-close', 'aria-label': '关闭提交详情', title: '关闭提交详情'})
    if (busy) return h('aside', {className: 'git-detail'},
      h('div', {className: 'git-detail-head'}, h('strong', null, '正在读取提交…'), closeButton))
    if (error) return h('aside', {className: 'git-detail'},
      h('div', {className: 'git-detail-head'}, h('strong', null, '无法读取提交'), closeButton),
      h('p', {className: 'git-error', role: 'alert'}, error))
    if (!detail) return null
    return h('aside', {className: 'git-detail'},
      h('div', {className: 'git-detail-head'},
        h('div', {className: 'git-detail-title'},
          h('strong', {className: 'git-detail-subject'}, detail.subject),
          h('code', null, detail.short)),
        h('div', {className: 'git-detail-tools'},
          h(CopyButton, {value: detail.sha, label: '复制编号'}), closeButton)),
      detail.refs.length > 0 && h('div', {className: 'git-refs inline'},
        ...detail.refs.map((item, index) => h(RefBadge, {key: index, item}))),
      h('dl', {className: 'git-meta-grid'},
        h('div', null, h('dt', null, '作者'),
          h('dd', null, detail.author, h('small', null, ` <${detail.email}>`))),
        h('div', null, h('dt', null, '提交时间'), h('dd', null, dateText(detail.created))),
        h('div', null, h('dt', null, '父提交'), h('dd', null,
          detail.parents.length
            ? detail.parents.map(parent => h('button', {key: parent, className: 'git-parent',
              onClick: () => onSelect(parent), title: parent}, parent.slice(0, 7)))
            : '初始提交')),
        h('div', null, h('dt', null, '变更'), h('dd', null,
          `${detail.files.length} 个文件 · +${detail.additions} / -${detail.deletions}`))),
      detail.github_url && h('div', {className: 'git-detail-actions'},
        h('a', {className: 'git-link', href: detail.github_url, target: '_blank',
          rel: 'noreferrer'}, icons.external, '在 GitHub 打开')),
      detail.body && h('pre', {className: 'git-body'}, detail.body),
      h('h3', null, `修改文件 · ${detail.files.length}`),
      h('ul', {className: 'git-files'},
        ...detail.files.map(file => h('li', {key: file.path},
          h('span', {title: file.path}, file.path),
          h('code', {className: file.binary ? 'binary' : ''},
            file.binary ? '二进制' : `+${file.additions} -${file.deletions}`)))),
      h('h3', null, '差异'),
      h('div', {className: 'git-diff-wrap'}, h(Diff, {text: detail.patch})))
  }

  function useCommitDetail(repo, sha, refresh) {
    const [detail, setDetail] = useState(null)
    const [busy, setBusy] = useState(false)
    const [error, setError] = useState('')
    useEffect(() => {
      if (!sha) { setDetail(null); setError(''); setBusy(false); return }
      let live = true
      setBusy(true)
      setDetail(null)
      setError('')
      request('/git/commits/' + sha + withRepo(repo)).then(result => {
        if (live) setDetail(result)
      }).catch(problem => {
        if (live) setError(String(problem))
      }).finally(() => {
        if (live) setBusy(false)
      })
      return () => { live = false }
    }, [repo, sha, refresh])
    return {detail, busy, error}
  }

  function RowGraph({row, width, head, laneCount}) {
    const geometry = graphGeometry(row, 13, ROW_HEIGHT)
    const offset = (width - (laneCount - 1) * 13 - 18) / 2
    return h('svg', {className: 'git-row-graph',
      viewBox: `0 0 ${laneCount * LANE_WIDTH} ${ROW_HEIGHT}`,
      width, height: ROW_HEIGHT, 'aria-hidden': 'true'},
    h('g', {transform: `translate(${Math.max(0, offset)}, 0)`},
      ...geometry.segments.map((segment, index) => h('line', {key: `s${index}`,
        x1: segment.x, y1: segment.from, x2: segment.x, y2: segment.to,
        stroke: segment.color, strokeWidth: 2, opacity: 0.55})),
      ...geometry.links.map((link, index) => h('path', {key: `e${index}`,
        d: `M ${link.from} ${geometry.nodeY} C ${link.from} ${ROW_HEIGHT - 2}, ${link.to} ${ROW_HEIGHT - 2}, ${link.to} ${ROW_HEIGHT}`,
        fill: 'none', stroke: link.color, strokeWidth: 2, opacity: 0.9})),
      h('circle', {cx: geometry.nodeX, cy: geometry.nodeY, r: head ? 7 : 6,
        fill: head ? geometry.nodeColor : '#ffffff', stroke: geometry.nodeColor, strokeWidth: 2.4}),
      head && h('circle', {cx: geometry.nodeX, cy: geometry.nodeY, r: 2.4, fill: '#ffffff'})))
  }

  function Graph({data, repo, onSelect, onEdit, onManage, page, setPage}) {
    const [expanded, setExpanded] = useState(new Set())
    const [panel, setPanel] = useState(false)
    const [foldMerged, setFoldMerged] = useState(readFoldMerged)
    const [collapseCommits, setCollapseCommits] = useState(
      () => readDisplayFlag(COLLAPSE_KEY, true))
    const [hideRemoteLabels, setHideRemoteLabels] = useState(
      () => readDisplayFlag(REMOTE_LABEL_KEY, false))
    const [displayOpen, setDisplayOpen] = useState(false)
    const [camera, setCamera] = useState({left: 0, top: 0, zoom: 1})
    const {left, top, zoom} = camera
    const [focus, setFocus] = useState(data.head.sha)
    const [hover, setHover] = useState('')
    const [loading, setLoading] = useState(false)
    const [error, setError] = useState('')
    const viewport = React.useRef(null)
    const drag = React.useRef(null)
    const pending = React.useRef('')
    const [size, setSize] = useState([900, 400])
    const headBranch = data.head?.branch || ''
    const mergedLanes = useMemo(() => data.lanes.filter(lane =>
      lane.merged && lane.branch !== headBranch), [data.lanes, headBranch])
    const mergedRemoteRefs = useMemo(() => data.merged_remote_refs || [],
      [data.merged_remote_refs])
    const foldableCount = mergedLanes.length + mergedRemoteRefs.length
    const foldedNames = useMemo(() => new Set(foldMerged
      ? [...mergedLanes.map(lane => lane.branch), ...mergedRemoteRefs]
      : []), [foldMerged, mergedLanes, mergedRemoteRefs])
    const model = useMemo(() => ({
      ...data,
      lanes: foldMerged
        ? data.lanes.filter(lane => !foldedNames.has(lane.branch)) : data.lanes,
      refs: data.refs.filter(ref => {
        if (foldMerged && ref.group === 'branch' && foldedNames.has(ref.name)) return false
        if (ref.group === 'remote'
            && ((foldMerged && foldedNames.has(ref.name)) || hideRemoteLabels)) return false
        return true
      }),
    }), [data, foldMerged, foldedNames, hideRemoteLabels])
    const displayCommits = useMemo(() => foldMerged
      ? foldMergedTracks(page.commits, data) : page.commits, [foldMerged, page, data])
    const layout = useMemo(() => topologyLayout(displayCommits, model, expanded, collapseCommits),
      [displayCommits, model, expanded, collapseCommits])
    const {nodes, edges, columns, rows} = layout
    const branches = [model.primary, ...model.lanes].filter(Boolean)
    const rowGap = rows > 4 ? 112 : 154
    const height = rows * rowGap + 48
    const fitY = Math.max(.65, Math.min(1, (size[1] - 80) / height))
    const gap = Math.max(52, Math.min(108, (size[0] / fitY - 443) / Math.max(1, columns)))
    const width = columns * gap + 443
    const x = n => 110 + n.column * gap
    const y = n => 88 + n.row * rowGap
    const localBranches = data.refs.filter(ref => ref.group === 'branch').map(ref => ref.name)
    const current = nodes.get(hover) || nodes.get(focus)
    const active = nodes.get(focus) || nodes.values().next().value
    useEffect(() => {
      const el = viewport.current
      const observer = new ResizeObserver(() => setSize([el.clientWidth, el.clientHeight]))
      observer.observe(el)
      return () => observer.disconnect()
    }, [])
    function center(n, scale = zoom) {
      setCamera({left: size[0] / 2 - (n ? x(n) : width / 2) * scale,
        top: size[1] / 2 - (n ? y(n) : height / 2 + 14) * scale, zoom: scale})
    }

    function fit() {
      const scale = Math.min(1.25, size[0] / width, (size[1] - 80) / height)
      center(scale < .49 ? active : null, scale < .49 ? .85 : scale)
    }

    function magnify(factor, px = size[0] / 2, py = size[1] / 2) {
      setCamera(old => {
        const scale = Math.min(3, Math.max(.25, old.zoom * factor))
        return {zoom: scale, left: px - (px - old.left) * scale / old.zoom,
          top: py - (py - old.top) * scale / old.zoom}
      })
    }

    useEffect(() => {
      if (pending.current && nodes.has(pending.current)) center(nodes.get(pending.current))
      else fit()
      pending.current = ''
    }, [size, layout])
    useEffect(() => {
      const el = viewport.current
      function wheel(e) {
        e.preventDefault()
        const rect = el.getBoundingClientRect()
        magnify(Math.exp(-Math.max(-200, Math.min(200, e.deltaY)) * .0018),
          e.clientX - rect.left, e.clientY - rect.top)
      }
      el.addEventListener('wheel', wheel, {passive: false})
      return () => el.removeEventListener('wheel', wheel)
    }, [])

    async function loadMore(target) {
      if (loading) return
      setLoading(true)
      setError('')
      try {
        let next = page
        do {
          const result = await request('/git/graph' + withRepo(repo, {skip: next.commits.length}))
          next = {...result, commits: next.commits.concat(result.commits)}
        } while (target && next.truncated && !next.commits.some(c => c.sha === target)
          && next.commits.length < page.commits.length + 1500)
        pending.current = target || ''
        setPage(next)
        if (target && !next.commits.some(c => c.sha === target))
          setError('定位点超出已加载的历史范围，可继续加载或打开提交详情。')
      } catch (problem) { setError(String(problem)) }
      finally { setLoading(false) }
    }

    function locate(sha, open = false) {
      setError('')
      setFocus(sha)
      setHover('')
      const n = nodes.get(sha)
      setPanel(false)
      if (n) center(n)
      else if (page.truncated) loadMore(sha)
      if (open) onSelect(sha)
    }

    function edge({parent, child, merge}) {
      const a = x(parent), b = x(child), u = y(parent), v = y(child)
      const selected = hover && (hover === parent.sha || hover === child.sha)
      const stroke = merge ? parent.color : child.color
      const bend = Math.min(94, (b - a) * .38)
      const d = u === v ? `M${a},${u} H${b}` :
        `M${a},${u} C${a + bend},${u} ${b - bend},${v} ${b},${v}`
      return h('g', {key: parent.sha + child.sha, opacity: hover && !selected ? .24 : 1},
        h('path', {d, stroke: '#f4f9ff', strokeWidth: selected ? 10 : 7, fill: 'none'}),
        h('path', {d, stroke, strokeWidth: selected ? 6 : 4, fill: 'none'}),
        (selected || u !== v) && h('path', {fill: stroke,
          d: `M${b-10},${v} l-11,-6 v12 Z`, transform:
            `rotate(${Math.atan2(v-u, b-a)*30} ${b} ${v})`}))
    }

    function node(n) {
      if (n.folded) return h('button', {key: n.sha, className: 'gt-fold',
        style: {left: x(n), top: y(n), '--track': n.color},
        title: '展开 ' + n.folded.length + ' 条连续提交',
        onClick: () => setExpanded(old => new Set([...old, n.sha]))}, '+' + n.folded.length)
      const adjacent = hover && (current?.children.includes(n.sha) || current?.parents.includes(n.sha))
      const head = n.sha === data.head.sha
      const fork = n.children.length > 1
      const merge = n.parents.length > 1
      const refs = n.labels.map(r => r.name)
      const trees = n.trees.map(w => w.label)
      const flags = [head && 'HEAD', fork && '分叉', merge && '合并'].filter(Boolean)
      const relation = current?.parents.includes(n.sha) ? '父提交' : '子提交'
      const label = [...refs, ...trees]
      const title = [...flags, ...label, n.short, n.subject, n.author, dateText(n.created)].join(' · ')
      return h('button', {key: n.sha, type: 'button', title, 'aria-label': title,
        className: 'gt-dot' + (!n.children.length ? ' terminal' : '') + (adjacent ? ' adjacent' : '') + (head ? ' head' : '') + (focus === n.sha ? ' focused' : ''),
        style: {left: x(n), top: y(n), '--track': n.color},
        onMouseEnter: () => setHover(n.sha), onMouseLeave: () => setHover(''),
        onFocus: e => { if (e.target.matches(':focus-visible')) { center(n); setHover(n.sha) } }, onBlur: () => setHover(''),
        onClick: () => { setFocus(n.sha); onSelect(n.sha) }},
        h('i', {className: merge ? 'merge' : fork ? 'fork' : ''}),
        label.length > 0 && h('span', {className: 'gt-pin'},
          h('b', null, refs.slice(0, 2).join(' · ') || '分离 HEAD'),
          refs.length > 2 && h('small', null, refs.slice(2).join(' · ')),
          trees.length > 0 && h('small', null, trees.join(' · '))),
        (adjacent || flags.length > 0 || focus === n.sha) && h('span', {className: 'gt-flag'},
          adjacent ? relation : flags.join(' · ') || n.short))
    }

    function card(lane) {
      const trees = data.worktrees.filter(w => w.branch === lane.branch)
      const same = lane.sha === data.main_sha
      const main = lane === data.primary
      const rebaseReady = trees.some(wt => wt.dirty === 0 && !wt.locked && !wt.bare)
      const mergeTargets = localBranches.filter(name => name !== lane.branch
        && data.worktrees.some(wt => wt.branch === name && wt.dirty === 0 && !wt.locked && !wt.bare))
      const base = same ? '与主线同点' : lane.merged ? '主线已包含' : !lane.fork ? '无共同祖先'
        : lane.fork === data.main_sha ? '基于主线顶端' : '共同祖先'
      return h('article', {key: lane.branch, className: 'gt-card' + (lane.sha === focus ? ' selected' : ''),
        style: {'--track': nodes.get(lane.sha)?.color || lane.color}},
        h('div', null,
          h('button', {className: 'gt-name', title: lane.branch, onClick: () => locate(lane.sha)},
            icons.branch, lane.branch),
          h('button', {className: 'gt-hash', onClick: () => locate(lane.sha, true)}, lane.short)),
        h('div', null, main ? '集成主线' : base,
          !main && !same && lane.fork && h('button', {className: 'gt-hash',
            title: '定位与 ' + data.main + ' 的共同祖先并查看提交',
            onClick: () => locate(lane.fork, true)}, lane.fork_short),
          !main && h('span', null, `↑${lane.ahead} ↓${lane.behind}`)),
        h('div', {title: '相对本地记录的上游状态'}, lane.upstream
          ? `${lane.upstream}  ↑${lane.up_ahead} ↓${lane.up_behind}` : '未设置上游'),
        trees.map(treeLink),
        !main && h('div', {className: 'gt-card-actions'},
          btn('合并', () => onManage(lane, 'merge'), {size: 'sm', disabled: !mergeTargets.length,
            title: mergeTargets.length ? '合并到另一个有干净工作树的分支'
              : '没有其他带干净工作树的目标分支'}),
          btn('变基', () => onManage(lane, 'rebase'), {size: 'sm', disabled: !rebaseReady,
            title: rebaseReady ? '把当前分支变基到另一个分支'
              : 'Rebase 需要源分支有干净的已检出工作树'}),
          btn('删除', () => onManage(lane, 'delete'), {size: 'sm', className: 'gt-danger'})),
        h('button', {className: 'gt-edit', title: lane.note || '编辑负责人、状态与备注',
          onClick: () => onEdit(lane)}, lane.agent && lane.agent + ' · ',
          statusLabel(lane.status), '  ·  编辑'),
        lane.note && h('span', null, lane.note))
    }

    function treeLink(wt) {
      return h('button', {key: wt.path, className: 'gt-wt', title: wt.path, disabled: !wt.head || !/[^0]/.test(wt.head),
        onClick: () => locate(wt.head, true)}, icons.folder,
        h('span', null, wt.label, ' · ', wt.path), wt.locked && '锁定 ',
        wt.dirty == null ? '不可用' : wt.dirty ? wt.dirty + ' 项改动' : '干净')
    }

    return h('div', {className: 'gt-space'},
      h('div', {className: 'gt-map'},
        h('div', {className: 'gt-key'},
          h('span', null, '旧 → 新'), h('span', null, '主线 · ', data.main),
          h('span', null, '拖动画布 · 滚轮缩放')),
        h('div', {className: 'gt-controls'},
          btn('−', () => magnify(1/1.2), {size: 'sm', 'aria-label': '缩小'}),
          btn(Math.round(zoom * 100) + '%', () => magnify(1 / zoom), {size: 'sm', title: '重置缩放'}),
          btn('+', () => magnify(1.2), {size: 'sm', 'aria-label': '放大'})),
        h('div', {className: 'gt-tools'},
          btn(null, () => locate(data.head.sha), {size: 'sm', disabled: !data.head.sha,
            icon: glyph('M3 12h4m10 0h4M12 3v4m0 10v4M5 12a7 7 0 1 0 14 0 7 7 0 1 0-14 0M11 12h2'),
            title: '定位 HEAD', 'aria-label': '定位 HEAD'}),
          btn(null, fit, {size: 'sm', title: '恢复视图', 'aria-label': '恢复视图',
            icon: glyph('M4 9V4h5m6 0h5v5m0 6v5h-5m-6 0H4v-5M9 9h6v6H9z')})),
        h('div', {className: 'gt-browser'},
          h('div', {className: 'gt-display-settings'},
            btn('显示设置', () => setDisplayOpen(value => !value), {size: 'sm',
              icon: icons.sliders, 'aria-expanded': displayOpen,
              title: '调整 Git 树的显示方式'}),
            displayOpen && h('div', {className: 'gt-display-panel', role: 'group',
              'aria-label': 'Git 树显示设置'},
            h('strong', null, 'Git 树显示'),
            h('label', {className: 'gt-display-row' + (foldableCount ? '' : ' disabled')},
              h('input', {type: 'checkbox', checked: foldMerged, disabled: !foldableCount,
                onChange: () => setFoldMerged(value => {
                  rememberFoldMerged(!value)
                  return !value
                })}),
              h('span', null, h('b', null, '隐藏已合并的历史分叉'),
                h('small', null, foldableCount
                  ? `已识别 ${foldableCount} 条可折叠轨迹` : '当前没有已合并轨迹'))),
            h('label', {className: 'gt-display-row'},
              h('input', {type: 'checkbox', checked: collapseCommits,
                onChange: event => {
                  setCollapseCommits(event.target.checked)
                  rememberDisplayFlag(COLLAPSE_KEY, event.target.checked)
                }}),
              h('span', null, h('b', null, '折叠连续历史提交'),
                h('small', null, '把长直线上连续提交收成 +N'))),
            h('label', {className: 'gt-display-row'
                + (data.refs.some(ref => ref.group === 'remote') ? '' : ' disabled')},
              h('input', {type: 'checkbox', checked: hideRemoteLabels,
                disabled: !data.refs.some(ref => ref.group === 'remote'),
                onChange: event => {
                  setHideRemoteLabels(event.target.checked)
                  rememberDisplayFlag(REMOTE_LABEL_KEY, event.target.checked)
                }}),
              h('span', null, h('b', null, '隐藏远端分支标签'),
                h('small', null, '只隐藏标签，不删除远端引用'))),
            h('em', null, '仅改变展示方式，不修改仓库。'))),
          expanded.size > 0 && btn('收起连续提交', () => setExpanded(new Set()), {size: 'sm'}),
          page.truncated && btn(loading ? '加载中…' : '更早提交', () => loadMore(), {disabled: loading, size: 'sm'}),
          btn('分支与工作树', () => setPanel(!panel), {icon: icons.branch, 'aria-expanded': panel})),
        error && h('p', {className: 'git-error'}, error),
        h('div', {className: 'gt-viewport', ref: viewport,
          onPointerDown: e => {
            if (e.target.closest('button') || e.button) return
            const el = e.currentTarget
            el.setPointerCapture(e.pointerId)
            drag.current = [left - e.clientX, top - e.clientY]
            setPanel(false)
            setDisplayOpen(false)
          },
          onPointerMove: e => {
            if (drag.current && (e.buttons & 1)) setCamera({zoom, left: drag.current[0] + e.clientX, top: drag.current[1] + e.clientY})
          },
          onPointerUp: () => { drag.current = null },
          onPointerCancel: () => { drag.current = null },
          onLostPointerCapture: () => { drag.current = null }},
          nodes.size ? h('div', {className: 'gt-world', style: {width, height, '--pin-scale': Math.max(1, Math.min(1.55, .94 / zoom)), transform: `translate(${left}px,${top}px) scale(${zoom})`}},
            h('svg', {width, height, 'aria-hidden': true}, edges.map(edge)),
            [...nodes.values()].map(node))
            : h('p', {className: 'git-empty'}, '这个仓库还没有提交。')),
        hover && current && h('div', {className: 'gt-preview'},
          h('code', null, current.short), h('strong', null, current.subject),
          h('span', null, current.author, ' · ', dateText(current.created)))),
      panel && h('div', {className: 'gt-cards'},
        h('div', {className: 'gt-caption'}, '点击分支定位 · 点击编号查看提交'),
        branches.map(card),
        data.worktrees.filter(w => !branches.some(l => l.branch === w.branch)
          && !foldedNames.has(w.branch)).map(w =>
          h('article', {className: 'gt-card', key: w.path},
            h('strong', null, w.branch || '分离 HEAD', ' · ', w.short), treeLink(w))),
        data.refs.filter(r => r.group === 'remote' && !hideRemoteLabels
          && !foldedNames.has(r.name)).map(r =>
          h('article', {className: 'gt-card remote', key: 'remote:' + r.name},
            h('button', {className: 'gt-name', onClick: () => locate(r.sha)}, icons.branch, r.name),
            h('div', null, '远端跟踪', h('button', {className: 'gt-hash',
              onClick: () => locate(r.sha, true)}, r.short))))))
  }

  function History({repo, topo}) {
    const [ref, setRef] = useState('')
    const [query, setQuery] = useState('')
    const [skip, setSkip] = useState(0)
    const [data, setData] = useState(null)
    const [selected, setSelected] = useState('')
    const [busy, setBusy] = useState(false)
    const [error, setError] = useState('')
    const [tick, setTick] = useState(0)
    const detail = useCommitDetail(repo, selected, tick)

    useEffect(() => {
      let live = true
      const timer = window.setTimeout(async () => {
        setBusy(true)
        setError('')
        try {
          const params = {limit: 80, skip, ref, query: query.trim()}
          const result = await request('/git/commits' + withRepo(repo, params))
          if (!live) return
          setData(old => skip && old ? {...result, commits: [...old.commits, ...result.commits]} : result)
          setSelected(current => skip || result.commits.some(item => item.sha === current)
            ? current : result.commits[0]?.sha || '')
        } catch (problem) {
          if (live) setError(String(problem))
        } finally {
          if (live) setBusy(false)
        }
      }, query.trim() ? 260 : 0)
      return () => { live = false; window.clearTimeout(timer) }
    }, [repo, ref, query, skip, tick])

    const layout = useMemo(() => layoutGraph(data?.commits || []), [data])
    const laneCount = Math.max(layout.width, 1)
    const graphWidth = laneCount * LANE_WIDTH
    const refItems = useMemo(() => {
      const items = [{value: '', label: '全部引用'}]
      for (const item of topo?.refs || []) {
        const prefix = item.group === 'branch' ? 'refs/heads/'
          : item.group === 'remote' ? 'refs/remotes/' : 'refs/tags/'
        items.push({value: prefix + item.name, label: `${refKind(item)} · ${item.name}`})
      }
      return items
    }, [topo])

    return h('div', {className: 'git-workbench'},
      h('section', {className: 'git-panel git-history'},
        h('div', {className: 'git-toolbar'},
          h(Choice, {items: refItems, value: ref, onValueChange: v => { setSkip(0); setRef(v) },
            'aria-label': '筛选分支或标签'}),
          h(SearchField, {className: 'git-filter', value: query, onValueChange: v => { setSkip(0); setQuery(v) },
            placeholder: '搜索最近 1000 条提交、作者或引用…', 'aria-label': '搜索提交'}),
          btn(null, () => { setSkip(0); setTick(value => value + 1) }, {size: 'sm', icon: icons.refresh,
            'aria-label': '刷新 Git 历史', title: '刷新 Git 历史'})),
        error && h('p', {className: 'git-error', role: 'alert'}, error),
        !data && busy && h('p', {className: 'git-empty'}, '正在读取 Git 历史…'),
        data && !data.commits.length && h('p', {className: 'git-empty'}, '没有匹配的提交。'),
        data && data.commits.length > 0 && h('div', {className: 'git-graph-scroll'},
          h('div', {className: 'git-graph history', style: {'--git-lane-width': `${LANE_WIDTH}px`,
            '--git-graph-width': `${graphWidth}px`, '--git-row-height': `${ROW_HEIGHT}px`}},
          ...layout.rows.map(row => h('button', {key: row.sha, type: 'button',
            className: 'git-graph-row' + (selected === row.sha ? ' chosen' : ''),
            onClick: () => setSelected(row.sha), title: row.subject},
          h(RowGraph, {row, width: graphWidth, head: row.sha === topo?.head?.sha, laneCount}),
          h('span', {className: 'git-row-main'},
            h('span', {className: 'git-row-subject'}, row.subject),
            h('span', {className: 'git-row-meta'},
              h('code', null, row.short),
              h('span', null, row.author),
              h('span', null, dateText(row.created)))),
          h('span', {className: 'git-row-refs'},
            ...row.refs.map((item, index) => h(RefBadge, {key: index, item,
              current: item.group === 'branch' && item.name === topo?.head?.branch}))))))),
        data?.has_more && h('div', {className: 'git-more'},
          btn('加载更多提交', () => setSkip(data.commits.length), {size: 'md', disabled: busy})),
      ),
      h(CommitDetail, {...detail, onSelect: setSelected, onClose: () => setSelected('')}))
  }

  function Topology({repo, data, onChanged, onNotify, onSelectCommit, selectedCommit}) {
    const [page, setPage] = useState(data.graph)
    const [editing, setEditing] = useState(null)
    const [form, setForm] = useState({agent: '', status: 'developing', note: ''})
    const [saving, setSaving] = useState(false)
    const [error, setError] = useState('')
    const [managing, setManaging] = useState(null)
    const [operation, setOperation] = useState('merge')
    const [target, setTarget] = useState('')
    const [deleteForce, setDeleteForce] = useState(false)
    const [actionBusy, setActionBusy] = useState(false)
    const [actionError, setActionError] = useState('')
    const [createOpen, setCreateOpen] = useState(false)
    const [createStart, setCreateStart] = useState('')
    const [createName, setCreateName] = useState('')
    const detail = useCommitDetail(repo, selectedCommit, 0)
    const localBranches = data.refs.filter(ref => ref.group === 'branch').map(ref => ref.name)

    function targetItems(source, mode) {
      return localBranches.filter(name => name !== source && (mode !== 'merge'
        || data.worktrees.some(wt => wt.branch === name && wt.dirty === 0
          && !wt.locked && !wt.bare))).map(name => ({value: name, label: name}))
    }

    function defaultTarget(source, mode) {
      const names = targetItems(source, mode).map(item => item.value)
      if (names.includes(data.main)) return data.main
      if (names.includes(data.head?.branch)) return data.head.branch
      return names[0] || ''
    }

    function openEditor(lane) {
      setEditing(lane)
      setForm({agent: lane.agent || '', status: lane.status || 'developing', note: lane.note || ''})
      setError('')
    }

    function openManager(lane, nextOperation) {
      setManaging(lane)
      setOperation(nextOperation)
      setDeleteForce(false)
      setActionError('')
      setTarget(nextOperation === 'delete' ? '' : defaultTarget(lane.branch, nextOperation))
    }

    function openCreate(start) {
      setCreateStart(start || '')
      setCreateName('')
      setActionError('')
      setCreateOpen(true)
    }

    async function createBranch(event) {
      event.preventDefault()
      const name = createName.trim()
      if (!name) {
        setActionError('请输入分支名。')
        return
      }
      setActionBusy(true)
      setActionError('')
      try {
        const result = await request('/git/branches', 'POST', {
          repo, name, start: createStart,
        })
        setCreateOpen(false)
        onNotify(`已从 ${createStart.slice(0, 7)} 创建分支 ${result.branch}`)
        onChanged()
      } catch (problem) {
        setActionError(problemText(problem))
      } finally {
        setActionBusy(false)
      }
    }

    async function runOperation(event) {
      event.preventDefault()
      if (!managing) return
      if (operation !== 'delete' && !target) {
        setActionError('请选择目标分支。')
        return
      }
      setActionBusy(true)
      setActionError('')
      try {
        if (operation === 'delete') {
          const result = await request('/git/branches/delete', 'POST', {
            repo, branch: managing.branch, force: deleteForce,
          })
          onNotify(`已删除分支 ${result.branch}`)
        } else {
          const result = await request('/git/operations', 'POST', {
            repo, action: operation, source: managing.branch, target,
          })
          onNotify(`${operation === 'merge' ? '合并' : 'Rebase'}完成：`
            + `${result.source} → ${result.target} · ${result.short}`)
        }
        setManaging(null)
        onChanged()
      } catch (problem) {
        setActionError(problemText(problem))
      } finally {
        setActionBusy(false)
      }
    }

    async function saveNote(event) {
      event.preventDefault()
      if (!editing) return
      setSaving(true)
      setError('')
      try {
        await request('/git/topology/notes', 'PUT', {repo, branch: editing.branch, ...form})
        setEditing(null)
        onChanged()
      } catch (problem) {
        setError(String(problem))
      } finally {
        setSaving(false)
      }
    }

    return h('div', {className: 'git-topology-view'},
      h(Graph, {repo, data, page, setPage, onSelect: onSelectCommit, onEdit: openEditor,
        onManage: openManager}),
      h(Modal, {className: 'fp-dialog gt-dialog', open: !!selectedCommit, title: '提交详情',
        onOpenChange: open => { if (!open) onSelectCommit('') }},
        h('div', {className: 'gt-context'},
          page.commits.some(c => c.parents.includes(selectedCommit)) && h('div', {className: 'gt-children'},
            '直接子提交', page.commits.filter(c => c.parents.includes(selectedCommit)).map(c =>
              h('button', {key: c.sha, className: 'git-parent', title: c.subject,
                onClick: () => onSelectCommit(c.sha)}, c.short))),
          data.worktrees.filter(w => w.head === selectedCommit).map(w =>
            h('div', {key: w.path}, w.label, ' · ', w.branch || '分离 HEAD', ' · ', w.path)),
          data.lanes.filter(l => l.fork === selectedCommit && !l.merged).map(l =>
            h('div', {key: l.branch}, l.branch, ' 与 ', data.main, ' 的共同祖先'))),
        h('div', {className: 'gt-detail-actions'},
          btn('从此提交新建分支', () => {
            const start = selectedCommit
            onSelectCommit('')
            openCreate(start)
          }, {size: 'sm', icon: icons.branch})),
        h(CommitDetail, {...detail, onSelect: onSelectCommit})),
      h(Modal, {className: 'fp-dialog git-action-dialog', open: !!managing,
        title: managing ? `管理 ${managing.branch}` : '', closeButton: false,
        onOpenChange: open => { if (!open) setManaging(null) },
        footer: h(React.Fragment, null,
          btn('取消', () => setManaging(null), {disabled: actionBusy}),
          h(Button, {type: 'submit', form: 'git-operation-form', variant: 'filled',
            loading: actionBusy}, operation === 'delete' ? '确认删除' : '确认执行'))},
      h('form', {id: 'git-operation-form', className: 'git-operation-form',
        onSubmit: runOperation},
        h('div', {className: 'git-op-summary'},
          h('code', null, managing?.branch || ''),
          operation !== 'delete' && h('span', null, '→'),
          operation !== 'delete' && h('code', null, target || '选择目标')),
        operation !== 'delete' && h('label', null, '目标分支',
          h(Choice, {items: targetItems(managing?.branch || '', operation), value: target,
            onValueChange: setTarget, 'aria-label': '操作目标分支'})),
        operation === 'delete' ? h(React.Fragment, null,
          h('p', {className: 'git-op-warning'},
            '只会删除本地分支，不会删除远端分支。'),
          h('label', {className: 'git-force'},
            h('input', {type: 'checkbox', checked: deleteForce,
              onChange: event => setDeleteForce(event.target.checked)}),
            '强制删除尚未完全合并的分支')) : h('p', {className: 'git-op-warning'},
          operation === 'merge'
            ? '目标分支必须有干净的已检出工作树。发生冲突时，操作会停在冲突状态。'
            : 'Rebase 会改写源分支的提交历史，源分支必须有干净的已检出工作树。'),
        actionError && h('p', {className: 'git-error', role: 'alert'}, actionError))),
      h(Modal, {className: 'fp-dialog git-action-dialog', open: createOpen,
        title: '从此提交新建分支', closeButton: false,
        onOpenChange: open => { if (!open) setCreateOpen(false) },
        footer: h(React.Fragment, null,
          btn('取消', () => setCreateOpen(false), {disabled: actionBusy}),
          h(Button, {type: 'submit', form: 'git-create-form', variant: 'filled',
            loading: actionBusy}, '创建分支'))},
      h('form', {id: 'git-create-form', className: 'git-create-form', onSubmit: createBranch},
        h('p', {className: 'git-create-start'},
          '起点 ', h('code', null, createStart.slice(0, 7))),
        h('label', null, '新分支名',
          h(Input, {value: createName, onValueChange: setCreateName,
            placeholder: '例如 feature/new-panel', autoFocus: true,
            'aria-label': '新分支名'})),
        actionError && h('p', {className: 'git-error', role: 'alert'}, actionError))),
      h(Modal, {className: 'fp-dialog git-note-dialog', open: !!editing,
        title: editing ? `编辑 ${editing.branch}` : '', closeButton: false,
        onOpenChange: open => { if (!open) setEditing(null) },
        footer: h(React.Fragment, null,
          btn('取消', () => setEditing(null), {disabled: saving}),
          h(Button, {type: 'submit', form: 'git-note-form', variant: 'filled', loading: saving}, '保存'))},
      h('form', {id: 'git-note-form', className: 'git-note-form', onSubmit: saveNote},
        h('label', null, '负责 Agent',
          h(Input, {value: form.agent, onValueChange: value => setForm({...form, agent: value}),
            placeholder: 'Codex、Claude Code、DeepSeek…', 'aria-label': '负责 Agent'})),
        h('label', null, '开发状态',
          h(Choice, {items: STATUS_ITEMS, value: form.status,
            onValueChange: value => setForm({...form, status: value}), 'aria-label': '开发状态'})),
        h('label', null, '备注',
          h('textarea', {className: 'git-note-text', value: form.note, maxLength: 1000,
            onChange: event => setForm({...form, note: event.target.value}),
            placeholder: '例如：等待接口联调，或需要先合并上游修复。'})),
        error && h('p', {className: 'git-error', role: 'alert'}, error))))
  }

  return function GitTree() {
    const [mode, setMode] = useState('topology')
    const [path, setPath] = useState('')
    const [chooser, setChooser] = useState(false)
    const [draft, setDraft] = useState('')
    const [recent, setRecent] = useState(readRecent)
    const [topo, setTopo] = useState(null)
    const [busy, setBusy] = useState(false)
    const [error, setError] = useState('')
    const [refresh, setRefresh] = useState(0)
    const [selectedCommit, setSelectedCommit] = useState('')
    const [notice, setNotice] = useState('')

    useEffect(() => {
      let live = true
      setBusy(true)
      setError('')
      setTopo(null)
      setSelectedCommit('')
      request('/git/topology' + withRepo(path)).then(graph => {
        if (live) { setTopo(graph); setChooser(false) }
      }).catch(problem => {
        if (live) setError(String(problem))
      }).finally(() => {
        if (live) setBusy(false)
      })
      return () => { live = false }
    }, [path, refresh])

    useEffect(() => {
      if (!notice) return
      const timer = window.setTimeout(() => setNotice(''), 5000)
      return () => window.clearTimeout(timer)
    }, [notice])

    function applyPath(value) {
      const next = String(value ?? draft).trim()
      setDraft(next)
      if (path === next) setRefresh(v => v + 1)
      setPath(next)
      setRecent(rememberRecent(next))
    }

    function resetPath() {
      setDraft('')
      setPath('')
      setRefresh(value => value + 1)
    }

    const head = topo?.head
    const recentItems = useMemo(() => recent.map(item => ({
      value: item,
      label: item.length > 58 ? `…${item.slice(-56)}` : item,
    })), [recent])
    return h('section', {className: 'git-view'},
      h('div', {className: 'git-view-head'},
        h('div', {className: 'git-repo-line'},
          btn(topo?.name ? topo.name + '  ▾' : (busy ? '正在读取仓库…' : '选择仓库'), () => setChooser(!chooser),
            {icon: icons.folder, title: topo?.path || '打开仓库', 'aria-expanded': chooser}),

          head && h('span', {className: 'git-head'},
            head.detached ? `detached · ${head.short}` : head.branch || '空仓库'),
          topo?.upstream && h('span', {className: 'git-upstream'},
            `上游 ${topo.upstream} · ↑${topo.ahead} ↓${topo.behind}`),
          topo && h('span', {className: 'git-dirty' + (topo.dirty ? ' on' : '')},
            topo.dirty ? `${topo.dirty} 个未提交文件` : '工作区干净'),
          topo?.worktrees?.length > 0 && h('span', {className: 'git-upstream'},
            `${topo.worktrees.length} 个工作树`)),
        h('div', {className: 'git-view-tools'},
          h(SegmentedControl, {className: 'git-view-switch', items: [
            {value: 'topology', label: '开发拓扑'},
            {value: 'history', label: '提交历史'},
          ], value: mode, onValueChange: setMode}),
          btn(null, () => setRefresh(value => value + 1), {size: 'sm', icon: icons.refresh,
            'aria-label': '刷新 Git 信息', title: '刷新 Git 信息'}))),
      (chooser || error) && h('form', {className: 'git-repo-form',
        onSubmit: event => { event.preventDefault(); applyPath() }},
      h('span', {className: 'git-repo-form-icon'}, icons.folder),
      h(Input, {className: 'git-repo-input', value: draft, onValueChange: setDraft,
        autoFocus: true, placeholder: topo?.path || '输入任意 Git 仓库或 worktree 文件夹路径',
        'aria-label': '仓库文件夹路径'}),
      recentItems.length > 0 && h(Choice, {className: 'git-recent-paths', items: recentItems,
        value: '', placeholder: '最近路径', onValueChange: value => applyPath(value),
        'aria-label': '最近打开的仓库'}),
      h(Button, {type: 'submit', variant: 'filled', size: 'md'}, '打开'),
      path && btn('当前项目', resetPath, {size: 'md'})),
      error && h('p', {className: 'git-error', role: 'alert'}, error),
      notice && h('p', {className: 'git-notice', role: 'status'}, notice),
      busy && !topo && h('p', {className: 'git-empty'}, '正在读取仓库拓扑…'),
      topo && mode === 'topology' && h(Topology, {key: `topo:${path}`, repo: path, data: topo,
        onChanged: () => setRefresh(value => value + 1), onNotify: setNotice,
        selectedCommit, onSelectCommit: setSelectedCommit}),
      mode === 'history' && topo && h(History, {key: `history:${path}`, repo: path, topo}))
  }
}
