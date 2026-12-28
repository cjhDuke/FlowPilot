import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'

import {
  agentWorktreeLabel,
  branchSyncItems,
  createGitViewStore,
  defaultSyncBranch,
  deleteNoticeRevealScope,
  gitTreeErrorDetail,
  ignoreCandidateFiles,
  loadTopology,
  extendGraphPage,
  filterFocusRefs,
  focusSelectionAction,
  panelFocusModel,
  panelWorktrees,
  parseWorktreeDeleteConfirmation,
  pinMainBranch,
  preloadTopology,
  preferredRepoPath,
  removeRecentPath,
  switchableBranches,
  topologyBranch,
  watchUpstreamMain,
  worktreeBatchConfirmationTokens,
  worktreeBatchDeleteConfirmations,
} from './dist/git-tree.js'

test('项目预加载与页面使用同一 Git 树模块，共享在途请求', () => {
  const moduleUrl = file => readFileSync(new URL('./dist/' + file, import.meta.url), 'utf8')
    .match(/from ['"](\.\/git-tree\.js[^'"]*)['"]/)[1]
  assert.equal(moduleUrl('project-settings.js'), moduleUrl('shell.js'))
})

test('拓扑刷新后丢弃迟到的旧页并停止继续翻页', async () => {
  let current = true, finish
  const page = {commits: [{sha: 'first'}], truncated: true}
  const pending = extendGraphPage(page, 'target', skip => {
    assert.equal(skip, 1)
    return new Promise(resolve => { finish = resolve })
  }, () => current)
  current = false
  finish({commits: [{sha: 'old'}], truncated: true})
  assert.equal(await pending, null)
  const result = await extendGraphPage(page, 'target', async skip =>
    ({commits: [{sha: skip === 1 ? 'second' : 'target'}], truncated: true}), () => true)
  assert.deepEqual(result.commits.map(c => c.sha), ['first', 'second', 'target'])
})

test('Git 树视图 store 通知最新快照并忽略无变化更新', () => {
  const store = createGitViewStore()
  const seen = []
  const unsubscribe = store.subscribe(value => seen.push(value))
  store.set(current => ({...current, open: true}))
  assert.equal(seen.length, 1)
  assert.equal(seen[0].open, true)
  store.set(current => ({...current, open: true}))
  assert.equal(seen.length, 1)
  unsubscribe()
  store.set(current => ({...current, open: false}))
  assert.equal(seen.length, 1)
})

test('branch sync options include remote-only branches with a clear label', () => {
  const items = branchSyncItems(
    ['main', 'feat/a'],
    ['feat/a', 'feat/remote-only'],
    'feat/remote-only',
  )

  assert.deepEqual(items, [
    {value: 'main', label: 'main'},
    {value: 'feat/remote-only', label: 'feat/remote-only（仅远端）'},
    {value: 'feat/a', label: 'feat/a'},
  ])

  assert.deepEqual(
    branchSyncItems(['feat/a'], ['feat/remote-only'], 'feat/remote-only'),
    [
      {value: 'feat/remote-only', label: 'feat/remote-only（仅远端）'},
      {value: 'feat/a', label: 'feat/a'},
    ],
  )
})

test('main branch is pinned to the top without changing other branch order', () => {
  assert.deepEqual(
    pinMainBranch(['feat/a', 'main', 'feat/b']),
    ['main', 'feat/a', 'feat/b'],
  )
  assert.deepEqual(
    pinMainBranch(['feat/a', 'feat/b']),
    ['feat/a', 'feat/b'],
  )
  assert.deepEqual(
    pinMainBranch([
      {value: 'feat/a', label: 'feat/a'},
      {value: 'main', label: 'main'},
      {value: 'feat/b', label: 'feat/b'},
    ]).map(item => item.value),
    ['main', 'feat/a', 'feat/b'],
  )
  assert.deepEqual(
    pinMainBranch([
      {value: 'refs/heads/feat/a'},
      {value: 'refs/heads/main'},
    ]).map(item => item.value),
    ['refs/heads/main', 'refs/heads/feat/a'],
  )
  assert.deepEqual(
    pinMainBranch([
      {group: 'branch', name: 'feat/a'},
      {group: 'branch', name: 'main'},
    ]).map(item => item.name),
    ['main', 'feat/a'],
  )
})

test('agent task worktree labels stay textual for API objects', () => {
  assert.equal(
    agentWorktreeLabel({label: '主工作树', branch: 'main', path: 'D:/repo'}),
    '主工作树',
  )
  assert.equal(agentWorktreeLabel({branch: 'feat/a'}), 'feat/a')
  assert.equal(agentWorktreeLabel('WT1'), 'WT1')
  assert.equal(agentWorktreeLabel(null), '')
})

test('sync defaults to main when the local main branch exists', () => {
  assert.equal(defaultSyncBranch(['feat/a', 'main'], 'feat/a'), 'main')
  assert.equal(defaultSyncBranch(['feat/a'], 'feat/a'), 'feat/a')
})

test('branch actions resolve branches retained outside filtered lanes', () => {
  const hidden = {branch: 'feat/filtered', sha: 'a'.repeat(40)}
  const visible = {branch: 'feat/visible', sha: 'b'.repeat(40)}
  const primary = {branch: 'main', sha: 'c'.repeat(40)}

  assert.equal(topologyBranch({all_lanes: [hidden], lanes: [], primary}, 'feat/filtered'), hidden)
  assert.equal(topologyBranch({all_lanes: [], lanes: [visible], primary}, 'feat/visible'), visible)
  assert.equal(topologyBranch({all_lanes: [], lanes: [], primary}, 'main'), primary)
  assert.equal(topologyBranch({all_lanes: [], lanes: [], primary}, 'missing'), null)
})

test('viewing a deleted merged branch expands the unmerged-only scope', () => {
  const data = {
    all_lanes: [
      {branch: 'feat/merged', merged: true},
      {branch: 'feat/open', merged: false},
    ],
    lanes: [],
    primary: null,
  }
  assert.equal(deleteNoticeRevealScope(data, 'unmerged', 'feat/merged'), 'all')
  assert.equal(deleteNoticeRevealScope(data, 'unmerged', 'feat/open'), 'unmerged')
  assert.equal(deleteNoticeRevealScope(data, 'all', 'feat/merged'), 'all')
  assert.equal(deleteNoticeRevealScope(null, 'unmerged', 'feat/merged'), 'unmerged')
})

test('面板分支区只取关注分支，并保留工作树分支与远端关注项', () => {
  const primary = {branch: 'main', sha: 'm', short: 'm'}
  const lanes = [
    {branch: 'feat/current', sha: 'c', short: 'c'},
    {branch: 'feat/worktree', sha: 'w', short: 'w'},
    {branch: 'feat/other', sha: 'o', short: 'o'},
  ]
  const data = {
    main: 'main', main_sha: 'm', path: 'D:/repo',
    head: {sha: 'c', branch: 'feat/current'},
    primary, lanes, all_lanes: lanes,
    refs: [
      {name: 'main', group: 'branch', sha: 'm'},
      {name: 'feat/current', group: 'branch', sha: 'c'},
      {name: 'feat/worktree', group: 'branch', sha: 'w'},
      {name: 'feat/other', group: 'branch', sha: 'o'},
      {name: 'origin/main', group: 'remote', sha: 'm'},
      {name: 'origin/feat/other', group: 'remote', sha: 'o'},
    ],
    worktrees: [
      {path: 'D:/repo', branch: 'main', label: '主工作树', head: 'm', bare: false},
      {path: 'D:/wt', branch: 'feat/worktree', label: 'worktree', head: 'w', bare: false},
    ],
  }

  const custom = panelFocusModel(
    data,
    ['main', 'feat/worktree', 'origin/main', 'origin/feat/other'],
    'custom',
  )
  assert.deepEqual(custom.branches.map(item => item.branch), ['main', 'feat/worktree'])
  assert.deepEqual(custom.remotes.map(item => item.name), ['origin/main', 'origin/feat/other'])

  const empty = panelFocusModel(data, [], 'custom')
  assert.deepEqual(empty.branches, [])
  assert.deepEqual(empty.remotes, [])

  const ordered = panelFocusModel(
    data,
    ['feat/worktree', 'main', 'origin/feat/other', 'origin/main'],
    'custom',
  )
  assert.deepEqual(ordered.branches.map(item => item.branch), ['feat/worktree', 'main'])
  assert.deepEqual(ordered.remotes.map(item => item.name), [
    'origin/feat/other', 'origin/main',
  ])
})

test('关注分支支持关键词筛选与可取消的全选当前结果', () => {
  const refs = [
    {name: 'main'},
    {name: 'codex/demo-api'},
    {name: 'codex/demo-ui'},
    {name: 'feature/beta'},
  ]
  assert.deepEqual(filterFocusRefs(refs, 'CODEX').map(ref => ref.name), [
    'codex/demo-api', 'codex/demo-ui',
  ])
  assert.deepEqual(filterFocusRefs(refs, ''), refs)

  const visible = refs.slice(1, 3)
  assert.deepEqual(focusSelectionAction(visible, ['main'], 64), {
    allSelected: false,
    overflow: false,
    branches: ['main', 'codex/demo-api', 'codex/demo-ui'],
  })
  assert.deepEqual(focusSelectionAction(visible, ['main', 'codex/demo-api'], 64), {
    allSelected: false,
    overflow: false,
    branches: ['main', 'codex/demo-api', 'codex/demo-ui'],
  })
  assert.deepEqual(focusSelectionAction(
    visible,
    ['main', 'codex/demo-api', 'codex/demo-ui'],
    64,
  ), {
    allSelected: true,
    overflow: false,
    branches: ['main'],
  })
  assert.deepEqual(focusSelectionAction(refs, ['main', 'codex/demo-api'], 2), {
    allSelected: false,
    overflow: true,
    branches: ['main', 'codex/demo-api'],
  })
})

test('工作树板块列出非 bare 工作树且保留分离 HEAD', () => {
  const trees = panelWorktrees({
    worktrees: [
      {path: 'D:/repo', branch: 'main', bare: false},
      {path: 'D:/detached', branch: '', detached: true, bare: false},
      {path: 'D:/bare.git', branch: '', bare: true},
    ],
  })
  assert.deepEqual(trees.map(item => item.path), ['D:/repo', 'D:/detached'])
})

test('Git 树右下角面板分区展示关注分支与工作树及双向关联', () => {
  const source = readFileSync(new URL('./dist/git-tree.js', import.meta.url), 'utf8')
  const css = readFileSync(new URL('./dist/collaboration.css', import.meta.url), 'utf8')

  assert.match(source, /const panelScope = panelFocusModel\(data, focusedBranches, focusMode\)/)
  assert.match(source, /className: 'gt-cards-scroll'/)
  assert.match(source, /'aria-label': '关注分支'/)
  assert.match(source, /'aria-label': '工作树'/)
  assert.match(source, /className: 'gt-card-assoc'/)
  assert.match(source, /className: 'gt-assoc-label'\}, '工作树'\)/)
  assert.match(source, /className: 'gt-assoc-label'\}, '分支'\)/)
  assert.doesNotMatch(source, /panelScope\.remotes\.filter\(r => !foldedNames\.has\(r\.name\)\)/)
  assert.doesNotMatch(source, /const branches = \[data\.primary/)
  assert.match(css, /\.gt-cards\{[^}]*width:min\(410px,calc\(100vw - 24px\)\)/)
  assert.match(css, /\.gt-cards-scroll\{[^}]*overflow-x:hidden/)
  assert.match(css, /\.gt-card-actions\{[^}]*display:grid/)
  assert.match(css, /\.gt-card-more-actions\{[^}]*repeat\(2,minmax\(0,1fr\)\)/)
  assert.match(css, /\.gt-card-actions>button:last-child:nth-child\(odd\)/)
  assert.match(css, /\.gt-worktree-fact\{[^}]*overflow-wrap:anywhere/)
  assert.match(css, /\.gt-card \.gt-name\{[^}]*justify-content:flex-start/)
  assert.match(css, /\.gt-card \.gt-name>span\{[^}]*text-overflow:ellipsis/)
  assert.match(css, /\.gt-card \.gt-hash\{[^}]*flex:none/)
})

test('last selected repository wins and recent history is the fallback', () => {
  assert.equal(preferredRepoPath('D:/repo/current', ['D:/repo/old']), 'D:/repo/current')
  assert.equal(preferredRepoPath('', ['D:/repo/old', 'D:/repo/older']), 'D:/repo/old')
  assert.equal(preferredRepoPath('   ', []), '')
})

test('worktree branch switching excludes branches checked out elsewhere', () => {
  const trees = [
    {path: 'D:/repo', branch: 'main'},
    {path: 'D:/repo-wt', branch: 'feat/a'},
  ]
  assert.deepEqual(
    switchableBranches(trees[1], trees, ['main', 'feat/a', 'feat/b', 'feat/b']),
    ['feat/b'],
  )
  assert.deepEqual(
    switchableBranches({path: 'D:/detached', branch: ''}, trees, ['main', 'feat/a', 'feat/b']),
    ['feat/b'],
  )
  const freeTrees = [
    {path: 'D:/repo', branch: 'feat/a'},
    {path: 'D:/repo-wt', branch: 'feat/c'},
  ]
  assert.deepEqual(
    switchableBranches(freeTrees[1], freeTrees, ['feat/b', 'main', 'feat/c']),
    ['main', 'feat/b'],
  )
})

test('Git 树选择器统一复用 main 置顶排序', () => {
  const source = readFileSync(new URL('./dist/git-tree.js', import.meta.url), 'utf8')
  assert.match(source, /const localBranches = pinMainBranch\(/)
  assert.match(source, /const localFocusRefs = pinMainBranch\(/)
  assert.match(source, /return \[\.\.\.items, \.\.\.pinMainBranch\(refOptions\)\]/)
  assert.match(source, /\.\.\.pinMainBranch\(\(topo\?\.refs \|\| \[\]\)/)
})

test('manual gitignore selection lists only untracked files except gitignore itself', () => {
  const files = [
    {path: 'build.log', untracked: true, conflict: false},
    {path: 'src/app.js', untracked: false, conflict: false},
    {path: '.gitignore', untracked: true, conflict: false},
    {path: 'conflict.tmp', untracked: true, conflict: true},
  ]
  assert.deepEqual(ignoreCandidateFiles(files), [
    {path: 'build.log', untracked: true, conflict: false},
  ])
})

test('worktree deletion extracts one-time cleanup confirmation without treating stale errors as prompts', () => {
  const confirmation = {
    token: 'snapshot-a',
    scope: {untracked: [], ignored: ['.trash/']},
    message: '将清理 .trash/',
  }
  assert.deepEqual(
    parseWorktreeDeleteConfirmation({
      code: 'worktree_delete_confirmation_required',
      confirmation,
    }),
    confirmation,
  )
  assert.equal(parseWorktreeDeleteConfirmation({code: 'other', confirmation}), null)
  assert.equal(parseWorktreeDeleteConfirmation(null), null)
  const serialized = {
    code: 'worktree_delete_confirmation_required',
    confirmation,
    message: '请确认',
  }
  const problem = Object.assign(new Error(JSON.stringify(serialized)), {detail: undefined})
  assert.deepEqual(gitTreeErrorDetail(problem), serialized)
  assert.deepEqual(parseWorktreeDeleteConfirmation(problem), confirmation)
  assert.equal(gitTreeErrorDetail(new Error('plain failure')), null)
})

test('batch worktree confirmation tokens stay bound to each selected path', () => {
  const detail = {
    code: 'worktree_delete_confirmation_required',
    items: [
      {path: 'D:/repo-a', confirmation: {token: 'token-a'}},
      {path: 'D:/repo-b', error: '已锁定'},
      {path: 'D:/repo-c', confirmation: {token: 'token-c'}},
    ],
  }
  const items = worktreeBatchDeleteConfirmations(detail)
  assert.deepEqual(items.map(item => item.path), ['D:/repo-a', 'D:/repo-c'])
  assert.deepEqual(worktreeBatchConfirmationTokens(items), {
    'D:/repo-a': 'token-a',
    'D:/repo-c': 'token-c',
  })
  const source = readFileSync(new URL('./dist/git-tree.js', import.meta.url), 'utf8')
  assert.doesNotMatch(source, /强制删除有未提交改动的工作树/)
  assert.match(source, /worktree_delete_confirmation_required/)
  assert.match(source, /confirmation_token:/)
  assert.match(source, /parseWorktreeDeleteConfirmation\(problem\)/)
  assert.match(source, /worktreeBatchDeleteConfirmations\(problem\)/)
})

test('Git 树保持 PR187 前的画布功能条与右上模式/PR/刷新', () => {
  const source = readFileSync(new URL('./dist/git-tree.js', import.meta.url), 'utf8')
  const css = readFileSync(new URL('./dist/collaboration.css', import.meta.url), 'utf8')
  const topo = source.indexOf('function Topology(')
  const topoView = source.indexOf("className: 'git-topology-view'", topo)
  const actionbar = source.indexOf("className: 'gt-actionbar'", topo)
  const graph = source.indexOf('h(Graph', actionbar)
  assert.ok(topo >= 0 && topoView > topo && actionbar > topoView && graph > actionbar)
  assert.match(source.slice(topoView, actionbar), /active && h\(React\.Fragment/)

  const gitTree = source.indexOf('return function GitTree(')
  const head = source.indexOf("className: 'git-view-head'", gitTree)
  const tools = source.indexOf("className: 'git-view-tools'", head)
  const pr = source.indexOf("className: 'gt-pr-trigger'", tools)
  const refresh = source.indexOf("className: 'git-refresh-btn'", tools)
  const topologyMount = source.indexOf('h(Topology', tools)
  assert.ok(head > gitTree && tools > head)
  assert.ok(pr > tools && refresh > pr && topologyMount > refresh)
  const header = source.slice(head, topologyMount)
  assert.doesNotMatch(header, /git-more-btn|git-more-menu|git-primary-btn|更多 Git 操作/)
  assert.doesNotMatch(header, /btn\('提交'/)
  assert.doesNotMatch(source, /git-more-btn|git-more-menu/)
  assert.doesNotMatch(source, /git-view-head-top/)

  const bar = source.slice(actionbar, graph)
  for (const action of [
    'openCommit', 'openFetch', 'openPush', 'openBranchSync', 'onOpenForkSync',
    'syncMainFromUpstream', 'openWorktrees', 'openConflicts', 'openBatch',
    'openLogs', 'copyHandoff', 'openViewMenu',
  ]) {
    assert.ok(bar.includes(action), `missing ${action}`)
  }

  assert.match(css, /\.git-view-head\{[^}]*display:flex[^}]*flex-wrap:wrap/)
  assert.doesNotMatch(css, /\.git-view-head\{[^}]*flex-direction:column/)
  assert.match(css, /\.git-view-tools\{[^}]*display:flex[^}]*flex:none/)
  assert.match(css, /\.gt-actionbar\{[^}]*position:absolute[^}]*top:10px/)
  assert.match(css, /\.gt-actionbar\{[^}]*overflow-x:auto/)
})

test('Git 树视图用筛选与可取消全选替代全部分支预设', () => {
  const source = readFileSync(new URL('./dist/git-tree.js', import.meta.url), 'utf8')
  const css = readFileSync(new URL('./dist/collaboration.css', import.meta.url), 'utf8')

  assert.match(source, /title: '集成主线、当前分支、所有非 bare 工作树分支及对应远端分支'/)
  assert.match(source, /title: '单人开发集合，加所有尚未合并的远端分支'/)
  assert.match(source, /保留集成主线、当前分支、所有非 bare 工作树分支，以及它们对应的跟踪或同名远端分支/)
  assert.match(source, /在单人开发集合上加入所有尚未合并的远端分支/)
  assert.doesNotMatch(source, /btn\('全部分支', \(\) => applyFocusPreset\('all'\)/)
  assert.doesNotMatch(source, /focusMode === 'all'/)
  assert.match(source, /className: 'gt-focus-filter'/)
  assert.match(source, /focusSelectionAction\(visibleFocusRefs, focus, FOCUS_LIMIT\)/)
  assert.match(source, /focusToggle\.allSelected \? '取消全选'/)
  assert.match(source, /全选筛选结果/)
  assert.match(css, /\.gt-focus-select-all\{[^}]*border-radius:999px/)
  assert.doesNotMatch(source, /集成主线、HEAD、工作树、远端主线和跟踪分支/)
  assert.doesNotMatch(source, /在单人开发基础上显示全部远端分支/)
})

test('Git 树功能栏与右下角按钮使用浓天蓝色交互状态', () => {
  const css = readFileSync(new URL('./dist/collaboration.css', import.meta.url), 'utf8')
  const button = css.match(/\.gt-actionbar \.lg-button,\s*\.gt-browser \.lg-button\{([^}]*)\}/)
  const hover = css.match(/\.gt-actionbar \.lg-button:hover:not\(:disabled\),\s*\.gt-browser \.lg-button:hover:not\(:disabled\)\{([^}]*)\}/)
  const active = css.match(/\.gt-actionbar \.lg-button:active:not\(:disabled\),\.gt-actionbar \.lg-button\[data-pressed\],\s*\.gt-browser \.lg-button:active:not\(:disabled\),\.gt-browser \.lg-button\[data-pressed\]\{([^}]*)\}/)
  const expanded = css.match(/\.gt-actionbar \.lg-button\[aria-expanded="true"\],\s*\.gt-browser \.lg-button\[aria-expanded="true"\]\{([^}]*)\}/)
  const expandedHover = css.match(/\.gt-actionbar \.lg-button\[aria-expanded="true"\]:hover:not\(:disabled\):not\(\.gt-alert\),\s*\.gt-browser \.lg-button\[aria-expanded="true"\]:hover:not\(:disabled\)\{([^}]*)\}/)
  const expandedActive = css.match(/\.gt-actionbar \.lg-button\[aria-expanded="true"\]:active:not\(:disabled\):not\(\.gt-alert\),[\s\S]*?\.gt-browser \.lg-button\[aria-expanded="true"\]\[data-pressed\]\{([^}]*)\}/)
  const filter = css.match(/\.gt-actionbar \.gt-filter-on:not\(\[aria-expanded="true"\]\)\{([^}]*)\}/)
  const filterHover = css.match(/\.gt-actionbar \.gt-filter-on:not\(\[aria-expanded="true"\]\):hover:not\(:disabled\):not\(\.gt-alert\)\{([^}]*)\}/)
  const focus = css.match(/\.gt-actionbar \.lg-button:focus-visible,\s*\.gt-browser \.lg-button:focus-visible\{([^}]*)\}/)
  const disabled = css.match(/\.gt-actionbar \.lg-button:disabled,\s*\.gt-browser \.lg-button:disabled\{([^}]*)\}/)
  const alert = css.match(/\.gt-actionbar \.lg-button\.gt-alert,[\s\S]*?\{([^}]*)\}/)

  assert.ok(button && hover && active && expanded && expandedHover && expandedActive
    && filter && filterHover && focus && disabled && alert)
  assert.match(button[1], /color:#062c59!important/)
  assert.match(button[1], /background-color:#74c2fff2!important/)
  assert.doesNotMatch(button[1], /background-image:none/)
  assert.match(button[1], /inset 0 0 0 1px #1f75c4/)
  assert.match(hover[1], /color:#04234a!important/)
  assert.match(hover[1], /background-color:#62b6fbf5!important/)
  assert.match(active[1], /color:#031d3d!important/)
  assert.match(active[1], /background-color:#4fa8f0f7!important/)
  assert.match(expanded[1], /color:#fff!important/)
  assert.match(expanded[1], /background-color:#0c6fca!important/)
  assert.match(expandedHover[1], /background-color:#0962b6!important/)
  assert.match(expandedActive[1], /background-color:#0754a0!important/)
  assert.match(filter[1], /background-color:#4ba8f8f5!important/)
  assert.match(filter[1], /color:#042c5e!important/)
  assert.match(filter[1], /inset 0 -2px 0 #105596/)
  assert.match(filterHover[1], /background-color:#3d9ceff7!important/)
  assert.match(focus[1], /outline:2px solid #0b5cab/)
  assert.match(disabled[1], /opacity:\.52!important/)
  assert.match(disabled[1], /cursor:not-allowed/)
  assert.match(css, /\.gt-actionbar \.lg-button\.gt-alert:active:not\(:disabled\),/)
  assert.match(alert[1], /color:#a13e32!important/)
  assert.match(alert[1], /background-color:#fdecea!important/)
  assert.notEqual(
    button[1].match(/background-color:(#[0-9a-f]+)/i)?.[1],
    hover[1].match(/background-color:(#[0-9a-f]+)/i)?.[1],
  )
})

test('Git 树卡片操作按钮默认状态加深并保留交互层级', () => {
  const css = readFileSync(new URL('./dist/collaboration.css', import.meta.url), 'utf8')
  const button = css.match(/\.gt-card-actions button,\.gt-card-actions \.lg-button\{([^}]*)\}/)
  const hover = css.match(/\.gt-card-actions button:hover:not\(:disabled\),\.gt-card-actions \.lg-button:hover:not\(:disabled\)\{([^}]*)\}/)
  const active = css.match(/\.gt-card-actions button:active:not\(:disabled\),[\s\S]*?\{([^}]*)\}/)
  const moreButton = css.match(/\.gt-card-more-actions button,\.gt-card-more-actions \.lg-button\{([^}]*)\}/)
  const moreHover = css.match(/\.gt-card-more-actions button:hover:not\(:disabled\),\.gt-card-more-actions \.lg-button:hover:not\(:disabled\)\{([^}]*)\}/)
  const moreActive = css.match(/\.gt-card-more-actions button:active:not\(:disabled\),[\s\S]*?\{([^}]*)\}/)

  assert.ok(button && hover && active && moreButton && moreHover && moreActive)
  assert.match(button[1], /color:#052c69/)
  assert.match(button[1], /background-color:#91b3e6e8/)
  assert.match(hover[1], /color:#032353/)
  assert.match(hover[1], /background-color:#7da3e0f2/)
  assert.match(active[1], /color:#011b46/)
  assert.match(active[1], /background-color:#6a92d6f7/)
  assert.match(moreButton[1], /color:#052c69/)
  assert.match(moreButton[1], /background-color:#8baee4e8/)
  assert.match(moreHover[1], /background-color:#789fdef2/)
  assert.match(moreActive[1], /background-color:#668fd4f7/)
})

test('Git 树视图弹层不触发拓扑整树重绘并避免高成本模糊', () => {
  const source = readFileSync(new URL('./dist/git-tree.js', import.meta.url), 'utf8')
  const css = readFileSync(new URL('./dist/collaboration.css', import.meta.url), 'utf8')

  assert.match(source, /function createGitViewStore\(\)/)
  assert.match(source, /function GitViewPanel\(\{store, renderContent\}\)[\s\S]*?useGitViewStore\(store\)/)
  assert.match(source, /h\(GitViewTrigger, \{[\s\S]*?store: viewStore/)
  assert.match(source, /h\(GitViewPanel, \{store: viewStore, renderContent: renderViewPanelContent\}\)/)
  assert.doesNotMatch(source, /const \[viewOpen, setViewOpen\] = useState/)
  assert.doesNotMatch(source, /viewPanelMotion/)
  assert.doesNotMatch(css, /\.gt-view-panel\{[^}]*backdrop-filter/)
  assert.match(css, /\.gt-focus-row\{[^}]*content-visibility:auto/)
})

test('removing one recent repository keeps every other history item', () => {
  assert.deepEqual(removeRecentPath(['D\\one', 'D\\two', 'D\\three'], 'D\\two'),
    ['D\\one', 'D\\three'])
  assert.deepEqual(removeRecentPath(null, 'D\\two'), [])
})

test('recent repositories are removed from a right-click confirmation without visible buttons', () => {
  const controls = readFileSync(new URL('./dist/controls.js', import.meta.url), 'utf8')
  const project = readFileSync(new URL('./dist/project-settings.js', import.meta.url), 'utf8')

  assert.match(controls, /onContextMenu:onItemRemove/)
  assert.doesNotMatch(controls, /fp-option-remove|'×'/)
  assert.doesNotMatch(project, /window\.confirm/)
  assert.match(project, /ConfirmDialog|createConfirmDialog/)
  assert.match(project, /只删除历史记录，不会删除磁盘目录/)
  assert.match(project, /danger:\s*true/)
})

function pollingBrowser() {
  const timers = new Map()
  const focus = new Set()
  let now = 0
  return {
    Date: {now: () => now},
    setTimeout: (callback, delay) => { timers.set(callback, now + delay); return callback },
    clearTimeout: callback => timers.delete(callback),
    addEventListener: (_, callback) => focus.add(callback),
    removeEventListener: (_, callback) => focus.delete(callback),
    focus: () => { for (const callback of focus) callback() },
    tick: (elapsed = 60_000) => {
      now += elapsed
      for (const [callback, due] of [...timers]) {
        if (due > now) continue
        timers.delete(callback)
        callback()
      }
    },
  }
}

const changedMain = {remote: 'upstream', sha: 'a'.repeat(40), remote_changed: true}
const flushPolling = () => new Promise(resolve => setImmediate(resolve))

test('a delayed first poll and a focus event do not skip the next minute', async () => {
  const browser = pollingBrowser()
  let requests = 0
  const stop = watchUpstreamMain(async () => {
    requests++
    return {remote_changed: false}
  }, 'repo', {isCurrent: () => true, onStatus: () => {}}, browser)
  await flushPolling()
  browser.tick(60_012)
  await flushPolling()
  browser.tick(59_988)
  browser.focus()
  assert.equal(requests, 2)
  browser.tick(12)
  assert.equal(requests, 3)
  stop()
  await flushPolling()
  browser.tick()
  assert.equal(requests, 3)
})

test('upstream main polls automatically and retries the same SHA without overlapping requests', async () => {
  const browser = pollingBrowser()
  const repo = 'D:/软件项目'
  const calls = []
  const events = []
  let rejectFetch
  const stop = watchUpstreamMain(async (path, method, body) => {
    calls.push({path, method, body})
    if (!method) {
      if (calls.length === 1) throw new Error('status unavailable')
      return {...changedMain, remote_changed: !events.includes('fetched')}
    }
    if (!rejectFetch) return new Promise((_, reject) => { rejectFetch = reject })
  }, repo, {
    isCurrent: () => true,
    onStatus: () => events.push('current'),
    onFetch: () => events.push('fetch'),
    onFetched: () => events.push('fetched'),
    onFetchError: (_, problem) => events.push(problem.message),
  }, browser)
  try {
    await flushPolling()
    browser.focus()
    assert.equal(calls.length, 1)
    browser.tick()
    await flushPolling()
    browser.tick()
    browser.focus()
    assert.equal(calls.length, 3)
    assert.equal(new URL(calls[1].path, 'http://localhost').searchParams.get('repo'), repo)
    assert.deepEqual(calls[2], {path: '/git/fetch', method: 'POST', body: {
      repo, remote: 'upstream', prune: false, expected_main_sha: changedMain.sha,
    }})

    rejectFetch(new Error('fetch failed'))
    await flushPolling()
    browser.tick()
    await flushPolling()
    browser.focus()
    assert.deepEqual(events, ['fetch', 'fetch failed', 'fetch', 'fetched'])
    assert.equal(calls.length, 5)
    browser.tick()
    await flushPolling()
    assert.equal(calls.length, 6)
    assert.equal(events.at(-1), 'current')
  } finally {
    stop()
  }
})

test('switching repositories ignores an old probe and old fetch completion', async () => {
  const browser = pollingBrowser()
  const events = []
  const posts = []
  let resolveProbe
  let resolveFetch
  let current = 'A'
  function watch(repo) {
    return watchUpstreamMain(async (path, method, body) => {
      if (!method) {
        if (repo === 'A') return new Promise(resolve => { resolveProbe = resolve })
        return changedMain
      }
      posts.push(body.repo)
      if (repo === 'B') return new Promise(resolve => { resolveFetch = resolve })
    }, repo, {
      isCurrent: () => current === repo,
      onStatus: () => events.push('status ' + repo),
      onFetch: () => events.push('fetch ' + repo),
      onFetched: () => events.push('fetched ' + repo),
      onFetchError: () => assert.fail('unexpected fetch error'),
    }, browser)
  }

  const stopA = watch('A')
  current = 'B'
  const stopB = watch('B')
  resolveProbe(changedMain)
  await flushPolling()
  stopA()
  current = 'C'
  stopB()
  const stopC = watch('C')
  resolveFetch()
  await flushPolling()
  stopC()
  browser.tick()
  browser.focus()
  assert.deepEqual(posts, ['B', 'C'])
  assert.deepEqual(events, ['fetch B', 'fetch C', 'fetched C'])
})

test('git tree exposes worktree branch switching and commit-time gitignore editing', () => {
  const tree = readFileSync(new URL('./dist/git-tree.js', import.meta.url), 'utf8')
  assert.match(tree, /切换工作分支/)
  assert.doesNotMatch(tree, /切换到此工作树/)
  assert.doesNotMatch(tree, /将工作树切换到此分支/)
  assert.match(tree, /选择忽略文件/)
  assert.match(tree, /高级：直接编辑 \.gitignore/)
  assert.match(tree, /\/git\/gitignore\/files/)
  assert.match(tree, /\/git\/gitignore/)
  assert.match(tree, /saveGitignore/)
})

test('git tree exposes one-click upstream main sync to fork and local main', () => {
  const tree = readFileSync(new URL('./dist/git-tree.js', import.meta.url), 'utf8')

  assert.match(tree, /一键同步 main/)
  assert.match(tree, /\/git\/fork\/sync-main/)
  assert.match(tree, /fork_remote: 'origin', upstream_remote: 'upstream'/)
  assert.match(tree, /不强推、不 reset/)
})

test('topology branch labels open branch actions without hijacking commit clicks', () => {
  const tree = readFileSync(new URL('./dist/git-tree.js', import.meta.url), 'utf8')
  const branchLabel = tree.slice(
    tree.indexOf('function openBranchMenu('),
    tree.indexOf('function node(n)'),
  )
  const node = tree.slice(
    tree.indexOf('function node(n)'),
    tree.indexOf('function card(lane)'),
  )

  assert.match(branchLabel, /event\.stopPropagation\(\)/)
  assert.match(branchLabel, /type: 'branch', branch, x, y/)
  assert.match(node, /className: 'gt-pin-ref'/)
  assert.match(node, /onClick: event => openBranchMenu\(name, event\)/)
  assert.match(node, /onContextMenu: event => openBranchMenu\(name, event\)/)
  assert.match(node, /onClick: \(\) => \{ setFocus\(n\.sha\); onSelect\(n\.sha\) \}/)
  assert.match(tree, /const lane = topologyBranch\(data, (?:activeM|m)enu\.branch\)/)
})

test('collaboration views retain their last repository and cached content', () => {
  const tree = readFileSync(new URL('./dist/git-tree.js', import.meta.url), 'utf8')
  const kanban = readFileSync(new URL('./dist/kanban.js', import.meta.url), 'utf8')
  assert.match(tree, /LAST_REPO_KEY/)
  assert.match(tree, /TOPOLOGY_CACHE/)
  assert.match(tree, /rememberTopologyCache/)
  const project = readFileSync(new URL('./dist/project-settings.js', import.meta.url), 'utf8')
  assert.match(project, /request\('\/kanban\/settings', 'PUT'/)
  assert.match(project, /request\('\/github\/status'/)
  for (const view of [kanban, tree]) {
    assert.doesNotMatch(view, /gh-account-chip|GitHub 登录状态|\/github\/status|kanban-repo-form|git-repo-form/)
  }
  assert.match(kanban, /KANBAN_CARDS_CACHE/)
  assert.match(kanban, /rememberKanbanCards/)
})

test('git-tree createGitTree hooks and topology refreshDeleteJobsRef', () => {
  const tree = readFileSync(new URL('./dist/git-tree.js', import.meta.url), 'utf8')
  const match = tree.match(/const\s+\{([^}]+)\}\s*=\s*React/)
  assert.ok(match, 'React destructuring found')
  const destructured = match[1]
  for (const hook of ['useCallback', 'useEffect', 'useMemo', 'useRef', 'useState']) {
    assert.match(destructured, new RegExp(`\\b${hook}\\b`))
  }
  assert.match(tree, /refreshDeleteJobsRef\.current\s*\(\s*\)/)
})

test('git tree worktree manager supports batch delete with selection', () => {
  const tree = readFileSync(new URL('./dist/git-tree.js', import.meta.url), 'utf8')
  const css = readFileSync(new URL('./dist/collaboration.css', import.meta.url), 'utf8')
  assert.match(tree, /\/git\/worktrees\/delete\/batch/)
  assert.match(tree, /批量删除工作树/)
  assert.match(tree, /选择全部可删除工作树/)
  assert.match(tree, /submitBatchDelete/)
  assert.match(tree, /'aria-controls': batchDeleteOpen \? 'gt-worktree-batch-confirm' : undefined/)
  const batchBar = tree.indexOf("className: 'gt-worktree-batchbar'")
  const batchConfirm = tree.indexOf('gt-worktree-batch-confirm')
  const worktreeList = tree.indexOf("className: 'gt-worktree-list'")
  assert.ok(batchBar >= 0 && batchConfirm > batchBar && batchConfirm < worktreeList,
    '批量删除确认区应紧邻顶部批量操作栏，并位于工作树列表之前')
  assert.match(css, /\.gt-worktree-batch-confirm\{[^}]*max-height/s)
  assert.match(css, /\.gt-worktree-batch-confirm-body\{[^}]*overflow-y:auto/s)
})

test('worktree deletion persists one global notice without changing the branch focus filter', () => {
  const tree = readFileSync(new URL('./dist/git-tree.js', import.meta.url), 'utf8')
  const shell = readFileSync(new URL('./dist/shell.js', import.meta.url), 'utf8')
  const css = readFileSync(new URL('./dist/main-agents.css', import.meta.url), 'utf8')
  const refreshStart = tree.indexOf('const refreshDeleteJobs = useCallback')
  const refreshEnd = tree.indexOf('const refreshDeleteJobsRef', refreshStart)
  assert.ok(refreshStart >= 0 && refreshEnd > refreshStart)
  const refresh = tree.slice(refreshStart, refreshEnd)
  assert.match(refresh, /rememberWorktreeDeleteNotices\(repo, newlySucceeded\)/)
  assert.doesNotMatch(refresh, /onFocus\(/)
  assert.doesNotMatch(refresh, /focusKeepingBranch\(/)
  assert.doesNotMatch(refresh, /已继续显示在 Git 树中/)

  const revealStart = tree.indexOf('if (!revealBranch?.branch) return')
  const revealEnd = tree.indexOf('const head = topo?.head', revealStart)
  assert.ok(revealStart >= 0 && revealEnd > revealStart)
  const reveal = tree.slice(revealStart, revealEnd)
  assert.match(reveal, /setMode\('topology'\)/)
  assert.match(reveal, /focusKeepingBranch\(\{mode: focusMode, branches: focus\}/)
  assert.match(reveal, /focusMode === 'custom' && focus\.includes\(revealBranch\.branch\)/)
  assert.match(reveal, /deleteNoticeRevealScope\(topo, scope, revealBranch\.branch\)/)
  assert.match(reveal, /setLocateBranch\(/)
  assert.match(reveal, /onRevealHandled/)
  assert.match(tree, /FOCUS_PREFIX \+ \(path \|\| '__current__'\)/)
  assert.match(tree, /addEventListener\('storage', onStorage\)/)
  assert.doesNotMatch(tree, /gt-worktree-deleted-dialog/)
  assert.doesNotMatch(tree, /resolveWorktreeDeleteNotices/)
  assert.match(shell, /subscribeWorktreeDeleteNotices/)
  assert.match(shell, /pendingWorktreeDeleteNotices/)
  assert.match(shell, /resolveWorktreeDeleteNotices/)
  assert.match(shell, /rememberWorktreeDeleteNotices/)
  assert.match(shell, /\/git\/worktrees\/delete\/jobs/)
  assert.match(shell, /window\.setTimeout\(pollDeleteJobs, 1200\)/)
  assert.match(shell, /查看分支/)
  assert.match(shell, /定位分支/)
  assert.match(shell, /go\(8\)/)
  assert.match(shell, /fp-worktree-delete-notice/)
  assert.match(shell, /worktreeDeleteNoticeSummary/)
  assert.match(shell, /fp-agent-notice success fp-worktree-delete-notice/)
  assert.doesNotMatch(shell, /gt-worktree-deleted-dialog/)
  assert.doesNotMatch(shell, /知道了/)
  assert.match(css, /\.fp-worktree-delete-copy\s*\{/)
  assert.match(css, /\.fp-worktree-delete-branch\s*\{/)
})

test('topology preloading shares requests and separates repositories and focus', async () => {
  const calls = []
  const request = async url => {
    calls.push(url)
    return {name: url}
  }
  preloadTopology(request, 'A')
  await loadTopology(request, 'A', '', [], 'all', false, 'solo')
  preloadTopology(request, 'A')
  assert.equal(calls.length, 1)
  await Promise.all([
    loadTopology(request, 'B', '', [], 'all'),
    loadTopology(request, 'A', '', ['main'], 'all'),
  ])
  assert.equal(calls.length, 3)
})

test('a superseded topology request cannot evict a newer pending refresh', async () => {
  const jobs = []
  const request = () => new Promise(resolve => jobs.push(resolve))
  const load = force => loadTopology(request, 'C', '', [], 'all', force)
  const first = load(false)
  const refresh = load(true)
  jobs[0]({name: 'stale'})
  await first
  assert.equal(load(false), refresh)
  jobs[1]({name: 'fresh'})
  assert.deepEqual(await refresh, {name: 'fresh'})
})

test('automatic solo topology uses one server-filtered initial request', async () => {
  const calls = []
  const request = async url => {
    calls.push(url)
    return {name: url}
  }
  await loadTopology(request, 'D', '', [], 'all', false, 'solo')
  assert.match(calls[0], /default_focus=1/)
  await loadTopology(request, 'D', '', [], 'all')
  assert.equal(calls.length, 2)
  assert.doesNotMatch(calls[1], /default_focus=/)
})

test('explicit empty focus asks the server for an empty graph instead of all branches', async () => {
  const calls = []
  const request = async url => {
    calls.push(url)
    return {name: url}
  }
  await loadTopology(request, 'E', '', [], 'all', false, 'custom')
  assert.match(calls[0], /empty_focus=1/)
  assert.doesNotMatch(calls[0], /default_focus=/)
})
