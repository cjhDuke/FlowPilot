// Pure commit-graph layout. Kept separate so it can be tested with Node.
export const LANE_COLORS = [
  '#4176e6', '#4f8f6b', '#b07b45', '#8a6fb0',
  '#4e8fa8', '#a35d6b', '#66833f', '#6d6aa8',
]

export function colorFor(sha = '') {
  let hash = 0
  for (let index = 0; index < sha.length; index += 1) {
    hash = (hash * 31 + sha.charCodeAt(index)) >>> 0
  }
  return LANE_COLORS[hash % LANE_COLORS.length]
}

// Lanes keep one colour for their whole life, so a branch reads as one line.
export function laneColor(lane = 0) {
  return LANE_COLORS[Math.abs(lane) % LANE_COLORS.length]
}

export function layoutGraph(commits) {
  const lanes = []
  const rows = []
  let width = 1
  for (const commit of commits) {
    let lane = lanes.indexOf(commit.sha)
    if (lane < 0) {
      lane = lanes.indexOf(null)
      if (lane < 0) {
        lane = lanes.length
        lanes.push(null)
      }
    }
    const before = lanes.slice()
    const parents = (commit.parents || []).filter(Boolean)
    const parentLanes = []
    if (!parents.length) {
      lanes[lane] = null
    } else {
      const first = parents[0]
      const existing = lanes.indexOf(first)
      if (existing >= 0 && existing !== lane) {
        lanes[lane] = null
        parentLanes.push({ sha: first, lane: existing })
      } else {
        lanes[lane] = first
        parentLanes.push({ sha: first, lane })
      }
      for (const parent of parents.slice(1)) {
        const found = lanes.indexOf(parent)
        if (found >= 0) {
          parentLanes.push({ sha: parent, lane: found })
          continue
        }
        let free = lanes.indexOf(null)
        if (free < 0) {
          free = lanes.length
          lanes.push(null)
        }
        lanes[free] = parent
        parentLanes.push({ sha: parent, lane: free })
      }
    }
    while (lanes.length > 1 && lanes[lanes.length - 1] === null) lanes.pop()
    const after = lanes.slice()
    width = Math.max(width, lane + 1, before.length, after.length)
    rows.push({ ...commit, lane, before, after, parentLanes, color: laneColor(lane) })
  }
  return { rows, width }
}

export function graphGeometry(row, gap = 13, height = 54) {
  const count = Math.max(row.lane + 1, row.before.length, row.after.length, 1)
  const width = count * gap + 18
  const middle = height / 2
  const segments = []
  const longest = Math.max(row.before.length, row.after.length)
  for (let index = 0; index < longest; index += 1) {
    if (index === row.lane) {
      if (row.before[index]) segments.push({x: index * gap + 9, color: laneColor(index), from: 0, to: middle})
      continue
    }
    const x = index * gap + 9
    const color = laneColor(index)
    if (row.before[index]) segments.push({ x, color, from: 0, to: middle })
    if (row.after[index]) segments.push({ x, color, from: middle, to: height })
  }
  const links = row.parentLanes.map(parent => ({
    from: row.lane * gap + 9,
    to: parent.lane * gap + 9,
    color: laneColor(parent.lane),
  }))
  return {
    width,
    height,
    nodeX: row.lane * gap + 9,
    nodeY: middle,
    nodeColor: row.color || laneColor(row.lane),
    segments,
    links,
  }
}

function mergeMethod(value) {
  const text = String(value || '').trim().toLowerCase()
  return ['squash', 'merge', 'rebase'].includes(text) ? text : ''
}

function reachesCommit(nodes, ancestor, descendant) {
  const pending = [descendant]
  const seen = new Set()
  while (pending.length) {
    const sha = pending.pop()
    if (!sha || seen.has(sha)) continue
    if (sha === ancestor) return true
    seen.add(sha)
    for (const parent of nodes.get(sha)?.parents || []) pending.push(parent)
  }
  return false
}

function collectPullMerges(pulls = [], records = []) {
  const pullByNumber = new Map()
  for (const pull of pulls || []) {
    const number = Number(pull?.number)
    if (!number || !(pull?.merged || pull?.merged_at)) continue
    const sourceSha = String(pull?.head?.sha || pull?.head_sha || '')
    const targetSha = String(pull?.merge_commit_sha || '')
    if (sourceSha && targetSha) pullByNumber.set(number, {sourceSha, targetSha})
  }
  const recordByNumber = new Map()
  const explicitByNumber = new Map()
  for (const entry of records || []) {
    if (entry?.action && entry.action !== 'github-pr-merge') continue
    if (entry?.status && entry.status !== 'success') continue
    const message = String(entry?.message || '')
    const number = Number(entry?.number || entry?.pull_number
      || message.match(/PR\s*#(\d+)/i)?.[1])
    if (!number) continue
    const sourceSha = String(entry?.source_sha || entry?.before_sha || '')
    const targetSha = String(entry?.target_sha || entry?.after_sha || '')
    if (!sourceSha || !targetSha) continue
    const method = mergeMethod(entry?.method
      || message.match(/已合并\s*[（(·:：-]?\s*(Squash|Merge|Rebase)\b/i)?.[1])
    if (!recordByNumber.has(number)) recordByNumber.set(number, {sourceSha, targetSha, method})
    if (method) explicitByNumber.set(number, method)
  }
  return [...new Set([...pullByNumber.keys(), ...recordByNumber.keys()])].map(number => {
    const pull = pullByNumber.get(number)
    const record = recordByNumber.get(number)
    return {
      number,
      explicit: explicitByNumber.get(number) || '',
      sourceSha: record?.sourceSha || pull?.sourceSha || '',
      targetSha: record?.targetSha || pull?.targetSha || '',
    }
  })
}

// Build non-topological squash annotations from merged PRs and merge records.
// Neither the commits nor their real parents are changed: callers draw these
// links separately, so ancestry, leading/behind and normal Merge stay intact.
export function squashMergeLinks(commits, pulls = [], records = []) {
  const nodes = new Map((commits || []).filter(item => item?.sha).map(item => [item.sha, item]))
  const links = []
  const seen = new Set()
  for (const item of collectPullMerges(pulls, records)) {
    const {number, explicit, sourceSha, targetSha} = item
    if (explicit && explicit !== 'squash') continue
    if (!sourceSha || !targetSha || sourceSha === targetSha) continue
    const source = nodes.get(sourceSha)
    const target = nodes.get(targetSha)
    if (!target) continue
    if ((target.parents || []).length > 1) continue
    if (source && reachesCommit(nodes, sourceSha, targetSha)) continue
    if (!explicit) {
      const targetSubject = String(target.subject || '').trim()
      const tag = `(#${number})`.toLowerCase()
      const sourceSubject = String(source?.subject || '').trim()
      if (!source) {
        if (!targetSubject.toLowerCase().includes(tag)) continue
      } else if (sourceSubject === targetSubject
          && !targetSubject.toLowerCase().includes(tag)) continue
    }
    const key = `${number}:${sourceSha}:${targetSha}`
    if (seen.has(key)) continue
    seen.add(key)
    links.push({
      key,
      number,
      sourceSha,
      targetSha,
      source: source || null,
      target,
      label: `Squash · PR #${number}`,
    })
  }
  return links
}

// Walk first-parent chains from the integration tip first. A shared ancestor
// belongs to exactly one track, even when several refs point to it.
export function topologyLayout(commits, topo, expanded = new Set(), foldCommits = true) {
  const nodes = new Map(commits.map(c => [c.sha, {...c, children: [], labels: [], trees: []}]))
  for (const n of nodes.values()) {
    for (const p of n.parents) nodes.get(p)?.children.push(n.sha)
  }
  for (const r of topo.refs) nodes.get(r.sha)?.labels.push(r)
  for (const w of topo.worktrees) {
    const node = nodes.get(w.head)
    if (!node) continue
    node.trees.push(w)
    if (w.branch && !w.detached
        && !node.labels.some(ref => ref.group === 'branch' && ref.name === w.branch)) {
      node.labels.unshift({
        sha: w.head, name: w.branch, group: 'branch', short: String(w.head || '').slice(0, 7),
      })
    }
  }
  const tracks = []
  function trace(sha) {
    let n = nodes.get(sha)
    if (!n || n.track != null) return
    const track = tracks.length
    const chain = []
    tracks.push(chain)
    while (n && n.track == null) {
      chain.push(n)
      n.track = track
      n = nodes.get(n.parents[0])
    }
  }
  trace(topo.main_sha)
  trace(topo.head.sha)
  for (const n of nodes.values()) if (!n.children.length) trace(n.sha)
  for (const n of nodes.values()) trace(n.sha)

  // Collapse only linear interiors. Never hide a junction, a pointer,
  // or a worktree. Retain real parents/children for the detail view.
  const protectedIds = new Set([topo.head.sha, topo.main_sha, ...topo.lanes.map(l => l.fork)])
  const visible = new Map(nodes)
  for (const chain of tracks) {
    let run = []
    function flush() {
      if (foldCommits && run.length >= 7 && !expanded.has(run[1].sha)) {
        const group = run[1]
        group.folded = run.slice(1, -1)
        group.link = [run.at(-1).sha]
        for (const c of run.slice(2, -1)) visible.delete(c.sha)
      }
      run = []
    }
    for (const n of chain) {
      if (n.parents.length !== 1 || n.children.length !== 1 || n.labels.length ||
          n.trees.length || protectedIds.has(n.sha)) flush()
      else run.push(n)
    }
    flush()
  }

  let columns = 0
  const lastPin = new Map()
  for (const n of [...visible.values()].reverse()) {
    n.column = 0
    for (const sha of n.link || n.parents) {
      const p = visible.get(sha)
      if (p) n.column = Math.max(n.column, p.column + (p.track === n.track ? 1 : 3))
    }
    if (n.labels.length || n.trees.length) {
      n.column = Math.max(n.column, (lastPin.get(n.track) ?? -5) + 5)
      lastPin.set(n.track, n.column)
    }
    columns = Math.max(columns, n.column)
  }
  // Put older forks on the outside so newer branches fan out inside them.
  const starts = []
  for (const chain of tracks.sort((a,b) => a[0].track === 0 ? -1 : b[0].track === 0 ? 1 :
    b.at(-1).column - a.at(-1).column)) {
    const start = chain.at(-1).column
    let row = starts.findIndex((next, i) => i > 0 && chain[0].column + 6 < next)
    if (row < 0) row = starts.length
    starts[row] = start
    for (const n of chain) {
      n.row = Math.ceil(row / 2) * (row % 2 ? -1 : 1)
      n.color = row ? ['#196cff', '#00a67a', '#f0800d', '#8445ef', '#e43980', '#009bbf',
        '#e14b32', '#5762e7'][(row - 1) % 8] : '#516785'
    }
  }
  const edges = []
  for (const child of visible.values()) {
    child.row += Math.floor(starts.length / 2)
    ;(child.link || child.parents).forEach((sha, index) => {
      const parent = visible.get(sha)
      if (parent) edges.push({parent, child, merge: index > 0})
    })
  }
  return {nodes: visible, edges, columns, rows: starts.length}
}

// Drop merged side histories while retaining the integration line, the
// checked-out line, explicitly focused branches and every unmerged branch.
export function foldMergedTracks(commits, topo) {
  const nodes = new Map(commits.map(commit => [commit.sha, commit]))
  const keep = new Set()
  const mergedRemote = new Set(topo.merged_remote_refs || [])
  const focused = new Set(topo.filter?.branches || [])

  function firstParent(sha) {
    let current = sha
    const seen = new Set()
    while (nodes.has(current) && !seen.has(current)) {
      seen.add(current)
      keep.add(current)
      current = nodes.get(current).parents?.[0]
    }
  }

  firstParent(topo.main_sha)
  firstParent(topo.head?.sha)
  for (const lane of topo.lanes || []) {
    if (!lane.merged || focused.has(lane.branch)) firstParent(lane.sha)
  }
  for (const ref of topo.refs || []) {
    if (focused.size) {
      if (focused.has(ref.name)) firstParent(ref.sha)
      continue
    }
    if (ref.group === 'tag' || (ref.group === 'remote' && !mergedRemote.has(ref.name))) {
      firstParent(ref.sha)
    }
  }
  return commits.filter(commit => keep.has(commit.sha))
}

function remoteBranchName(name, remotes = []) {
  const value = String(name || '')
  const remote = [...(remotes || [])]
    .filter(Boolean)
    .sort((left, right) => String(right).length - String(left).length)
    .find(item => value.startsWith(`${item}/`))
  if (remote) return value.slice(String(remote).length + 1)
  const slash = value.indexOf('/')
  return slash >= 0 ? value.slice(slash + 1) : value
}

// Build the default solo-development focus from the *selected* integration
// branch instead of assuming that the repository uses "main".
export function soloFocus(topo) {
  const names = new Set()
  const add = name => { if (name) names.add(name) }
  const refs = (topo?.refs || []).filter(ref => ref?.name)
  const remotes = topo?.remotes || []
  const integration = topo?.main || ''
  const integrationRef = refs.find(ref => ref.name === integration)
  const integrationName = integrationRef?.group === 'branch'
    ? integration
    : remoteBranchName(integration, remotes)
  const headBranch = topo?.head?.branch || ''
  const worktreeBranches = new Set()
  add(integration)
  add(headBranch)
  for (const worktree of topo?.worktrees || []) {
    if (!worktree?.bare && worktree?.branch) {
      worktreeBranches.add(worktree.branch)
      add(worktree.branch)
    }
  }

  // Keep the local counterpart and every same-name remote mainline.
  for (const ref of refs) {
    if (ref.group !== 'branch' && ref.group !== 'remote') continue
    const branchName = ref.group === 'remote'
      ? remoteBranchName(ref.name, remotes)
      : ref.name
    if (integrationName && branchName === integrationName) add(ref.name)
  }

  const keptBranches = new Set([headBranch, ...worktreeBranches].filter(Boolean))
  if (headBranch) add(topo?.upstream)
  for (const lane of topo?.lanes || []) {
    if (lane?.upstream && keptBranches.has(lane.branch)) add(lane.upstream)
  }

  // Tracking may be unset or point at a differently named branch, so also
  // match remote refs by their branch name without requiring configuration.
  for (const ref of refs) {
    if (ref.group === 'remote' && keptBranches.has(remoteBranchName(ref.name, remotes))) {
      add(ref.name)
    }
  }
  return [...names].slice(0, 64)
}

export function focusKeepingBranch(state, branch) {
  const current = state || {mode: 'solo', branches: []}
  if (!branch || current.mode === 'all') return current
  return {
    mode: 'custom',
    branches: [branch, ...(current.branches || []).filter(item => item !== branch)].slice(0, 64),
  }
}

// Remote collaboration keeps the solo baseline and adds only unmerged remotes.
export function remoteFocus(topo) {
  const names = new Set(soloFocus(topo))
  const mergedRemote = new Set(topo?.merged_remote_refs || [])
  for (const ref of topo?.refs || []) {
    if (ref?.group === 'remote' && ref.name && !mergedRemote.has(ref.name)) {
      names.add(ref.name)
    }
  }
  return [...names].slice(0, 64)
}

// Several refs commonly land on one commit (local main, origin/main,
// upstream/main). Present them as one compact, stable summary.
export function summarizeRefs(refs, limit = 3) {
  const names = [...new Set((refs || []).map(ref => ref?.name).filter(Boolean))]
  const shown = names.slice(0, Math.max(1, limit))
  return {names: shown, extra: Math.max(0, names.length - shown.length), all: names}
}

function branchTipNote(lane, integration) {
  const target = integration || '主线'
  if (!lane) return '本地分支顶端'
  if (integration && lane.branch === integration) return '集成分支顶端'
  if (lane.merged) {
    return lane.ahead === 0 && lane.behind === 0
      ? `本地分支顶端 · 与 ${target} 同点`
      : `本地分支顶端 · 已合并进 ${target}`
  }
  const distance = (lane.ahead || lane.behind)
    ? ` · 领先 ${lane.ahead || 0}${lane.behind ? `、落后 ${lane.behind}` : ''}`
    : ''
  return `本地分支顶端 · 尚未合并进 ${target}${distance}`
}

// Explain how a commit relates to the integration branch, refs and worktrees.
export function commitBranchContext(topo, sha) {
  const data = topo || {}
  const integration = data.main || ''
  const target = integration || '主线'
  const refs = [...new Map((data.refs || [])
    .filter(ref => ref?.name && ref.sha === sha)
    .map(ref => [ref.name, ref])).values()]
  const worktrees = (data.worktrees || []).filter(item => item?.head === sha)
  const lanes = [data.primary, ...(data.lanes || [])].filter(Boolean)
  const laneByName = new Map(lanes.map(lane => [lane.branch, lane]))
  const rows = []
  const seen = new Set()
  const push = (kind, name, note, tone = '') => {
    if (!name) return
    const key = `${kind}\u0000${name}`
    if (seen.has(key)) return
    seen.add(key)
    rows.push({kind, name, note, tone})
  }

  if (data.head?.sha === sha) {
    const name = data.head.detached ? '分离 HEAD' : data.head.branch || 'HEAD'
    push('当前检出', name, data.head.detached
      ? '当前工作树处于分离 HEAD 状态'
      : 'HEAD 指向这个提交', 'current')
  }

  for (const ref of refs) {
    if (ref.group === 'branch') {
      const lane = laneByName.get(ref.name)
      push('本地分支', ref.name, branchTipNote(lane, integration), 'local')
    } else if (ref.group === 'remote') {
      const slash = ref.name.indexOf('/')
      const remoteBranch = slash >= 0 ? ref.name.slice(slash + 1) : ref.name
      const remoteMain = integration
        && (ref.name === integration || remoteBranch === integration)
      push('远端', ref.name, remoteMain
        ? `远端主线 · 对应 ${integration}`
        : '远端跟踪引用 · 指向这个提交', 'remote')
    } else if (ref.group === 'tag') {
      push('标签', ref.name, '标签指向这个提交', 'tag')
    }
  }

  for (const lane of data.lanes || []) {
    if (!lane?.branch || lane.sha === sha) continue
    if ((lane.commits || []).some(commit => commit.sha === sha)) {
      push('所属分支', lane.branch,
        `位于 ${lane.branch} 尚未合并进 ${target} 的提交链中`, 'chain')
    }
  }

  for (const lane of data.lanes || []) {
    if (!lane?.branch || lane.sha === sha || lane.fork !== sha) continue
    if ((lane.commits || []).some(commit => commit.sha === sha)) continue
    push('分叉点', lane.branch,
      `${lane.branch} 与 ${target} 的共同祖先${lane.merged ? ' · 该分支已合并' : ' · 该分支尚未合并'}`,
      'fork')
  }

  const integrationTipListed = rows.some(row =>
    row.kind === '本地分支' && row.name === integration)
  if (integration && !integrationTipListed
      && (data.mainline || []).some(commit => commit.sha === sha)) {
    push('主线历史', integration, `位于 ${integration} 的第一父提交历史中`, 'mainline')
  }

  for (const item of worktrees) {
    const branch = item.detached ? '分离 HEAD' : item.branch || '分离 HEAD'
    const state = item.dirty == null ? '工作区状态不可用'
      : item.dirty ? `${item.dirty} 个未提交文件` : '工作区干净'
    const details = [
      `检出 ${branch}`,
      state,
      item.locked ? '已锁定' : '',
      item.operation ? `正在 ${item.operation}` : '',
      item.path || '',
    ].filter(Boolean).join(' · ')
    push('工作树', item.label || item.path || '工作树', details, 'worktree')
  }

  return {
    sha,
    integration,
    rows,
    empty: rows.length === 0,
    summary: rows.length ? '' : '当前拓扑中没有分支、标签或工作树直接指向这个提交。',
  }
}
