import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

import { preloadKanban, readKanbanCache } from './dist/kanban.js'
import { kanbanCacheKey } from './dist/kanban-model.js'

const source = name => readFileSync(new URL('./dist/' + name, import.meta.url), 'utf8')

test('按压动效避开 Glisse 与持久导航，并缩短为单次收敛', () => {
  const press = source('press.js')
  assert.match(press, /\.lg-button\.lg-glass/)
  assert.match(press, /\.main-nav \.lg-sidebar-menu-button/)
  assert.match(press, /\.mobile-nav \.lg-tab/)
  assert.match(press, /\.lg-tab-bar \.lg-tab/)
  assert.match(press, /duration: 140/)
  assert.match(press, /duration: 240/)
  assert.match(press, /duration: 200/)
  assert.doesNotMatch(press, /duration: (?:400|460|480)/)
  assert.doesNotMatch(press, /rect\.width > 220/)
  assert.match(press, /pagehide/)
  assert.match(press, /visibilitychange/)
})

test('全局与看板 hover 过渡缩短，导航图标不再多段甩动', () => {
  const motion = source('motion.css')
  const collaboration = source('collaboration.css')
  assert.match(motion, /--panel:320ms/)
  assert.doesNotMatch(motion, /1\.155/)
  assert.match(motion, /fp-icon-settle 180ms var\(--settle\)/)
  assert.match(motion, /transition:translate 160ms var\(--settle\)/)
  assert.match(motion, /translate:0 -1px/)
  assert.match(motion, /prefers-reduced-motion:reduce/)
  assert.match(collaboration, /transition:translate 140ms var\(--settle\)/)
  assert.match(collaboration, /\.kanban-card:hover\{[^}]*translate:0 -1px/s)
})

test('页内弹窗展开时保持背景模糊，避免落位瞬间整页闪动', () => {
  const motion = source('motion.css')
  assert.doesNotMatch(motion, /data-fp-revealing[^}]*backdrop-filter:\s*none/s)
  assert.match(motion, /\.fp-reveal-copy\{[^}]*backdrop-filter:none!important/s)
})

test('默认页内弹窗只走轻量 WAAPI，不再常驻 will-change 或克隆整窗', () => {
  const motion = source('motion.css')
  const sheet = source('sheet-motion.js')
  assert.doesNotMatch(motion, /\.lg-modal-card,\.fp-options\{will-change:transform,opacity\}/)
  assert.match(motion, /data-fp-funnel/)
  assert.match(sheet, /useFunnel = false/)
  assert.match(sheet, /mode === 'cloth' && useFunnel && canRunFunnel/)
  assert.doesNotMatch(sheet, /function buildOpenSpec[\s\S]*?perspective\(1200px\)/)
  assert.doesNotMatch(sheet, /function buildCloseSpec[\s\S]*?perspective\(1200px\)/)
  assert.match(sheet, /function hasBackdropFilter/)
  assert.match(sheet, /function prepareAnimationFrames/)
})

test('Git 树 hover 隔离到轻量预览，Squash 连线随图模型缓存', () => {
  const tree = source('git-tree.js')
  assert.match(tree, /function GraphHoverPreview/)
  assert.match(tree, /const squashEdges = useMemo/)
  assert.match(tree, /edges\.map\(edge\), squashEdges\)/)
  assert.match(tree, /className: 'gt-edge'/)
  assert.doesNotMatch(tree, /onMouseEnter:/)
})

test('导航预加载同时接入 Git 拓扑与需求看板', () => {
  const shell = source('shell.js')
  const kanban = source('kanban.js')
  assert.match(shell, /preloadTopology/)
  assert.match(shell, /preloadKanban/)
  assert.match(shell, /requestIdleCallback/)
  assert.match(shell, /onPointerOverCapture: warmMobileTab/)
  assert.match(kanban, /export function preloadKanban/)
  assert.match(kanban, /await loadKanbanCards\(request, boardRepo\)/)
})

test('看板预加载复用同一在途请求并写入新鲜缓存', async () => {
  const repo = 'motion-perf-kanban-preload'
  const project = { repo, source: 'local', github_remote: 'upstream' }
  const calls = []
  let resolveRequest
  const request = url => {
    calls.push(url)
    return new Promise(resolve => { resolveRequest = resolve })
  }

  const first = preloadKanban(request, project)
  const second = preloadKanban(request, project)
  assert.equal(calls.length, 1)
  assert.equal(calls[0], '/kanban?repo=' + encodeURIComponent(repo))

  resolveRequest([
    { id: 'b', status: 'backlog', position: 2 },
    { id: 'a', status: 'backlog', position: 1 },
  ])
  await Promise.all([first, second])

  const cache = readKanbanCache(kanbanCacheKey(repo, 'local', 'upstream'))
  assert.deepEqual(cache.cards.map(card => card.id), ['a', 'b'])
  await preloadKanban(request, project)
  assert.equal(calls.length, 1)
})
