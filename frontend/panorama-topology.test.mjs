import assert from 'node:assert/strict'
import test from 'node:test'
import {
  buildTopologyLinks,
  computeCanvasExtent,
  createAutoLayout,
  createPanoramaCanvas,
  normalizeNodes,
  polylineClear,
  resolveNodePositions,
  routeOrthogonalLink,
} from './dist/panorama-canvas.js'

const NODE_WIDTH = 224
const NODE_HEIGHT = 104

const keyOf = id => `${typeof id}:${String(id)}`

function nodeBox(position) {
  return { x: position.x, y: position.y, w: NODE_WIDTH, h: NODE_HEIGHT }
}

function boxesOverlap(left, right) {
  return left.x < right.x + right.w
    && left.x + left.w > right.x
    && left.y < right.y + right.h
    && left.y + left.h > right.y
}

function assertNoNodeOverlap(layout) {
  const entries = [...layout.autoPositions.entries()]
  for (let leftIndex = 0; leftIndex < entries.length; leftIndex += 1) {
    for (let rightIndex = leftIndex + 1; rightIndex < entries.length; rightIndex += 1) {
      const [leftKey, leftPosition] = entries[leftIndex]
      const [rightKey, rightPosition] = entries[rightIndex]
      assert.equal(
        boxesOverlap(nodeBox(leftPosition), nodeBox(rightPosition)),
        false,
        `${leftKey} overlaps ${rightKey}`,
      )
    }
  }
}

function assertOrthogonal(points, label) {
  assert.ok(points.length >= 2, `${label} needs at least two points`)
  for (const point of points) {
    assert.ok(Number.isFinite(point.x) && Number.isFinite(point.y), `${label} has non-finite point`)
  }
  for (let index = 0; index < points.length - 1; index += 1) {
    const start = points[index]
    const end = points[index + 1]
    assert.ok(
      Math.abs(start.x - end.x) < 0.05 || Math.abs(start.y - end.y) < 0.05,
      `${label} segment ${index} is not orthogonal`,
    )
  }
}

function assertLinkRoutesClear(positionedNodes, links, label) {
  const boxes = positionedNodes.map(node => ({
    key: keyOf(node.id),
    ...nodeBox(node),
  }))
  for (const link of links) {
    const sourceId = link.source ? link.source.id : link.parent.id
    const targetId = link.target ? link.target.id : link.child.id
    const excluded = new Set([keyOf(sourceId), keyOf(targetId)])
    const obstacles = boxes.filter(box => !excluded.has(box.key))
    assertOrthogonal(link.points, `${label} ${String(sourceId)}->${String(targetId)}`)
    assert.ok(
      polylineClear(link.points, obstacles, 0.5),
      `${label} ${String(sourceId)}->${String(targetId)} crosses an obstacle`,
    )
  }
}

function moduleFixture() {
  return [
    { id: 'g1', kind: 'goal', title: '图书馆系统' },
    { id: 'm1', kind: 'module', parentId: 'g1', title: '借阅' },
    { id: 'm1a', kind: 'module', parentId: 'm1', title: '预约借阅' },
    { id: 'm2', kind: 'module', parentId: 'g1', title: '库存' },
    { id: 'r1', kind: 'requirement', parentId: 'm1', title: '查书', dependsOn: [] },
    { id: 'r2', kind: 'requirement', parentId: 'm1a', title: '预约', dependsOn: ['r1'] },
    { id: 'r3', kind: 'requirement', parentId: 'm2', title: '盘点', dependsOn: ['r2'] },
    { id: 'r4', kind: 'requirement', parentId: 'g1', title: '登录' },
    { id: 'r5', kind: 'requirement', title: '未归类需求' },
  ]
}

function denseFixture() {
  return [
    { id: 'g1', kind: 'goal', title: '图书馆系统' },
    { id: 'm1', kind: 'module', parentId: 'g1', title: '借阅' },
    { id: 'm1a', kind: 'module', parentId: 'm1', title: '预约借阅' },
    { id: 'm2', kind: 'module', parentId: 'g1', title: '库存' },
    { id: 'r1', kind: 'requirement', parentId: 'm1', title: '查书' },
    { id: 'r2', kind: 'requirement', parentId: 'm1', title: '续借' },
    { id: 'r3', kind: 'requirement', parentId: 'm1a', title: '预约' },
    { id: 'r4', kind: 'requirement', parentId: 'm1a', title: '取消预约' },
    { id: 'r5', kind: 'requirement', parentId: 'm2', title: '库存同步', dependsOn: ['r1'] },
    { id: 'r6', kind: 'requirement', parentId: 'm1', title: '借阅统计', dependsOn: ['r5', 'r1'] },
    { id: 'r7', kind: 'requirement', parentId: 'm1a', title: '到书提醒', dependsOn: ['r2'] },
    { id: 'r8', kind: 'requirement', parentId: 'g1', title: '统一登录', dependsOn: ['r3'] },
    { id: 'r9', kind: 'requirement', parentId: 'm2', title: '盘点报表', dependsOn: ['r5', 'r3'] },
    { id: 'r10', kind: 'requirement', title: '审计日志', dependsOn: ['r8'] },
  ]
}

test('拓扑布局按目标、模块、子模块和最接近的主模块分组', () => {
  const layout = createAutoLayout(moduleFixture())
  const meta = id => layout.nodeMeta.get(keyOf(id))

  assert.equal(meta('r1').branch.module.id, 'm1')
  assert.equal(meta('r2').branch.module.id, 'm1')
  assert.equal(meta('r2').ownerModule.id, 'm1a')
  assert.equal(meta('r3').branch.module.id, 'm2')
  assert.equal(meta('r4').branch.type, 'direct')
  assert.equal(meta('r5').branch.type, 'unassigned')
  assert.equal(layout.nodeMeta.get(keyOf('m1a')).moduleMeta.branch.module.id, 'm1')

  const headingPositions = layout.rows.filter(row => row.type === 'goal' || row.type === 'module')
  assert.equal(headingPositions.length, 3)
  assert.ok(meta('m1').auto.y > meta('g1').auto.y)
  assert.ok(meta('m1a').auto.y > meta('m1').auto.y)

  assert.equal(layout.columns.length, 4)
  assert.ok(layout.headers.some(header => header.kind === 'direct'))
  assert.ok(layout.headers.some(header => header.kind === 'unassigned'))
  assert.ok(layout.hierarchyRoutes.has(keyOf('m1')))
  assert.ok(layout.hierarchyRoutes.has(keyOf('m1a')))
  assert.ok(layout.hierarchyRoutes.has(keyOf('r2')))

  for (let leftIndex = 0; leftIndex < layout.columns.length; leftIndex += 1) {
    for (let rightIndex = leftIndex + 1; rightIndex < layout.columns.length; rightIndex += 1) {
      const left = layout.columns[leftIndex]
      const right = layout.columns[rightIndex]
      assert.ok(
        left.bandX + left.bandWidth <= right.bandX || right.bandX + right.bandWidth <= left.bandX,
        `${left.key} overlaps ${right.key}`,
      )
    }
  }
  assertNoNodeOverlap(layout)
})

test('依赖只在同模块内分层，多子行不会迫使其他模块等待', () => {
  const nodes = [
    { id: 'g1', kind: 'goal', title: '目标' },
    { id: 'm1', kind: 'module', parentId: 'g1', title: '模块一' },
    { id: 'm2', kind: 'module', parentId: 'g1', title: '模块二' },
    ...['r1', 'r2', 'r3', 'r4', 'r5'].map(id => (
      { id, kind: 'requirement', parentId: 'm1', title: id }
    )),
    { id: 'r6', kind: 'requirement', parentId: 'm1', title: '同模块后续一', dependsOn: ['r1'] },
    { id: 'r7', kind: 'requirement', parentId: 'm1', title: '同模块后续二', dependsOn: ['r6'] },
    { id: 'r8', kind: 'requirement', parentId: 'm2', title: '第二模块独立需求' },
    { id: 'r9', kind: 'requirement', parentId: 'm2', title: '第二模块后续', dependsOn: ['r8'] },
    { id: 'r10', kind: 'requirement', parentId: 'm2', title: '跨模块依赖', dependsOn: ['r1'] },
  ]
  const normalized = normalizeNodes(nodes)
  const layout = createAutoLayout(normalized)

  assert.deepEqual(layout.stages, [1, 2, 3])
  assert.equal(layout.rows.some(row => row.type === 'requirement'), false)
  const position = id => layout.nodeMeta.get(keyOf(id)).auto

  for (const id of ['r1', 'r2', 'r3', 'r4', 'r5']) {
    const meta = layout.nodeMeta.get(keyOf(id))
    assert.equal(meta.subrowCount, 3)
    assert.equal(meta.stage, 1)
    assert.ok(meta.auto.y >= position('r1').y)
  }
  assert.equal(layout.nodeMeta.get(keyOf('r5')).subrow, 2)
  assert.equal(layout.nodeMeta.get(keyOf('r6')).stage, 2)
  assert.equal(layout.nodeMeta.get(keyOf('r7')).stage, 3)
  assert.equal(layout.nodeMeta.get(keyOf('r10')).stage, 1)
  assert.equal(position('r10').y, position('r8').y)
  assert.equal(position('r9').y, position('r8').y + NODE_HEIGHT + 96)
  assert.ok(position('r9').y < position('r6').y)
  assert.ok(position('r6').y >= position('r1').y + 3 * NODE_HEIGHT + 2 * 32 + 96)
  assert.ok(position('r7').y >= position('r6').y + NODE_HEIGHT + 96)

  assert.equal(layout.nodeMeta.get(keyOf('r1')).dependencyLabel, '无前置')
  assert.equal(layout.nodeMeta.get(keyOf('r6')).dependencyLabel, '1 项前置')
  assert.equal(layout.nodeMeta.get(keyOf('r5')).dependencyLabel, '独立')

  const positioned = resolveNodePositions(normalized, layout)
  const extent = computeCanvasExtent(positioned, layout)
  assert.ok(extent.height >= position('r7').y + NODE_HEIGHT + 48)
  assert.ok(extent.width >= layout.width)
  assertNoNodeOverlap(layout)

  assert.ok(layout.dependencyRoutes.has(`${keyOf('r1')}=>${keyOf('r6')}`))
  assert.ok(layout.dependencyRoutes.has(`${keyOf('r6')}=>${keyOf('r7')}`))
  assert.ok(layout.dependencyRoutes.has(`${keyOf('r1')}=>${keyOf('r10')}`))
  assert.equal(layout.dependencyRoutes.get(`${keyOf('r6')}=>${keyOf('r7')}`).mode, 'orthogonal')
})

test('层级与依赖连线完成键映射，正交路径不穿越节点障碍', () => {
  const normalized = normalizeNodes(denseFixture())
  const layout = createAutoLayout(normalized)
  const positioned = resolveNodePositions(normalized, layout)
  const { hierarchyLinks, dependencyLinks } = buildTopologyLinks(positioned, layout)

  assert.ok(hierarchyLinks.length >= 8)
  assert.equal(dependencyLinks.length, 8)
  assertLinkRoutesClear(positioned, hierarchyLinks, 'hierarchy')
  assertLinkRoutesClear(positioned, dependencyLinks, 'dependency')

  const route = routeOrthogonalLink(
    { x: 0, y: 0, w: NODE_WIDTH, h: NODE_HEIGHT },
    { x: 300, y: 360, w: NODE_WIDTH, h: NODE_HEIGHT },
    [{ x: 0, y: 180, w: NODE_WIDTH, h: NODE_HEIGHT }],
    { margin: 6 },
  )
  assertOrthogonal(route.points, 'manual route')
  assert.ok(polylineClear(route.points, [{ x: 0, y: 180, w: NODE_WIDTH, h: NODE_HEIGHT }], 0.5))
})

test('循环依赖与循环模块父级不会递归失控或丢失节点', () => {
  const nodes = [
    { id: 'g1', kind: 'goal', title: '目标' },
    { id: 'mA', kind: 'module', parentId: 'g1', title: '模块 A' },
    { id: 'mB', kind: 'module', parentId: 'mA', title: '模块 B' },
    { id: 'rA', kind: 'requirement', parentId: 'mB', title: '需求 A', dependsOn: ['rB'] },
    { id: 'rB', kind: 'requirement', parentId: 'mB', title: '需求 B', dependsOn: ['rA'] },
    { id: 'rSelf', kind: 'requirement', parentId: 'mA', title: '自依赖', dependsOn: ['rSelf'] },
    { id: 'rMissing', kind: 'requirement', parentId: 'mA', title: '缺失依赖', dependsOn: ['ghost'] },
  ]
  const normalized = normalizeNodes(nodes)
  const layout = createAutoLayout(normalized)
  const positioned = resolveNodePositions(normalized, layout)

  for (const node of positioned) {
    assert.ok(Number.isFinite(node.x) && Number.isFinite(node.y), `${node.id} should have finite position`)
    assert.ok(layout.nodeMeta.has(keyOf(node.id)))
  }
  const branchA = layout.nodeMeta.get(keyOf('rA')).branch
  const branchB = layout.nodeMeta.get(keyOf('rB')).branch
  assert.equal(branchA, branchB)
  assert.equal(branchA.type, 'module')
  assert.ok(branchA.modules.some(item => item.node.id === 'mA'))
  assert.ok(branchA.modules.some(item => item.node.id === 'mB'))
  assertNoNodeOverlap(layout)

  const links = buildTopologyLinks(positioned, layout)
  assert.equal(links.dependencyLinks.length, 2)
  assertLinkRoutesClear(positioned, links.dependencyLinks, 'cycle')
})

test('拖拽覆盖可清除并回退到已保存坐标或自动布局，画布范围随拖拽扩展', () => {
  const normalized = normalizeNodes([
    { id: 'g1', kind: 'goal' },
    { id: 'm1', kind: 'module', parentId: 'g1' },
    { id: 'r1', kind: 'requirement', parentId: 'm1' },
    { id: 'r2', kind: 'requirement', parentId: 'm1' },
  ])
  const layout = createAutoLayout(normalized)
  const autoPosition = layout.autoPositions.get(keyOf('r1'))
  const local = { [keyOf('r1')]: { x: autoPosition.x + 190, y: autoPosition.y + 270 } }

  const dragged = resolveNodePositions(normalized, layout, local)
  assert.deepEqual(
    { x: dragged.find(node => node.id === 'r1').x, y: dragged.find(node => node.id === 'r1').y },
    local[keyOf('r1')],
  )

  const cleared = resolveNodePositions(normalized, layout)
  assert.deepEqual(
    { x: cleared.find(node => node.id === 'r1').x, y: cleared.find(node => node.id === 'r1').y },
    autoPosition,
  )

  const persisted = normalizeNodes([
    { id: 'g1', kind: 'goal' },
    { id: 'm1', kind: 'module', parentId: 'g1' },
    { id: 'r1', kind: 'requirement', parentId: 'm1', x: 420, y: 510 },
    { id: 'r2', kind: 'requirement', parentId: 'm1' },
  ])
  const persistedLayout = createAutoLayout(persisted)
  const fallback = resolveNodePositions(persisted, persistedLayout)
  assert.deepEqual(
    { x: fallback.find(node => node.id === 'r1').x, y: fallback.find(node => node.id === 'r1').y },
    { x: 420, y: 510 },
  )
  const invalidLocal = resolveNodePositions(
    normalized,
    layout,
    { [keyOf('r1')]: { x: Number.NaN, y: 12 } },
  )
  assert.deepEqual(
    { x: invalidLocal.find(node => node.id === 'r1').x, y: invalidLocal.find(node => node.id === 'r1').y },
    autoPosition,
  )

  const farPosition = { x: layout.width + 320, y: layout.height + 210 }
  const farNodes = resolveNodePositions(normalized, layout, { [keyOf('r1')]: farPosition })
  const extent = computeCanvasExtent(farNodes, layout)
  assert.ok(extent.width >= farPosition.x + NODE_WIDTH)
  assert.ok(extent.height >= farPosition.y + NODE_HEIGHT)
})

function createFakeReact() {
  return {
    createElement(type, props, ...children) {
      return { type, props: { ...(props || {}), children } }
    },
    useState(initial) {
      return [typeof initial === 'function' ? initial() : initial, () => {}]
    },
    useMemo(factory) {
      return factory()
    },
    useCallback(callback) {
      return callback
    },
    useRef(initial) {
      return { current: initial }
    },
    useEffect() {},
  }
}

function collectElements(value, output = []) {
  if (Array.isArray(value)) {
    for (const child of value) collectElements(child, output)
    return output
  }
  if (!value || typeof value !== 'object') return output
  output.push(value)
  if (value.props && value.props.children !== undefined) {
    collectElements(value.props.children, output)
  }
  return output
}

function elementsByClass(tree, className) {
  return collectElements(tree).filter(element => {
    const value = element.props && element.props.className
    return typeof value === 'string' && value.split(/\s+/).includes(className)
  })
}

test('画布组件接入拓扑布局、模块列、分支标题并保留只读选择与高亮', () => {
  const nodes = [
    { id: 'g1', kind: 'goal', title: '目标' },
    { id: 'm1', kind: 'module', parentId: 'g1', title: '模块' },
    { id: 'r1', kind: 'requirement', parentId: 'm1', title: '需求 1' },
    { id: 'r2', kind: 'requirement', parentId: 'm1', title: '需求 2' },
    { id: 'r3', kind: 'requirement', parentId: 'm1', title: '需求 3' },
    { id: 'r4', kind: 'requirement', parentId: 'm1', title: '需求 4' },
    { id: 'r5', kind: 'requirement', parentId: 'm1', title: '需求 5', dependsOn: ['r1'] },
  ]
  const normalized = normalizeNodes(nodes)
  const layout = createAutoLayout(normalized)
  const positioned = resolveNodePositions(normalized, layout)
  const links = buildTopologyLinks(positioned, layout)
  const extent = computeCanvasExtent(positioned, layout)
  const Canvas = createPanoramaCanvas(createFakeReact())
  let selectedId = ''
  const tree = Canvas({
    nodes,
    selectedId: 'r1',
    changed: ['r1'],
    readOnly: true,
    onSelect: id => { selectedId = id },
  })

  const world = elementsByClass(tree, 'pnc-world')[0]
  assert.equal(world.props.style.width, extent.width)
  assert.equal(world.props.style.height, extent.height)
  assert.equal(elementsByClass(tree, 'pnc-column-band').length, layout.columns.length)
  assert.equal(elementsByClass(tree, 'pnc-branch-header').length, layout.headers.length)
  assert.equal(elementsByClass(tree, 'pnc-stage-band').length, layout.rows.length)
  assert.equal(elementsByClass(tree, 'pnc-tree-link').length, links.hierarchyLinks.length)
  assert.equal(elementsByClass(tree, 'pnc-dependency-link').length, links.dependencyLinks.length)

  for (const linkElement of [
    ...elementsByClass(tree, 'pnc-tree-link'),
    ...elementsByClass(tree, 'pnc-dependency-link'),
  ]) {
    assert.ok(typeof linkElement.props.d === 'string' && linkElement.props.d.length > 0)
  }

  const multiColumn = layout.columns.find(column => column.key.startsWith('module:'))
  assert.ok(multiColumn)
  const columnBand = elementsByClass(tree, 'pnc-column-band')
    .find(element => element.props.key === `column-${multiColumn.key}`)
  assert.ok(columnBand)
  assert.equal(columnBand.props.height, multiColumn.bandHeight)
  assert.ok(columnBand.props.height > 2 * (NODE_HEIGHT + 32))
  assert.equal(JSON.stringify(tree).includes('阶段'), false)

  const renderedNodes = elementsByClass(tree, 'pnc-node')
  assert.equal(renderedNodes.length, nodes.length)
  const selectedNode = renderedNodes.find(element => element.props['data-node-id'] === 'r1')
  const otherNode = renderedNodes.find(element => element.props['data-node-id'] === 'r2')
  assert.ok(String(selectedNode.props.className).includes('is-selected'))
  assert.ok(String(selectedNode.props.className).includes('is-changed'))
  assert.equal(String(otherNode.props.className).includes('is-selected'), false)
  assert.ok(JSON.stringify(selectedNode).includes('无前置'))
  assert.ok(JSON.stringify(otherNode).includes('独立'))
  const dependentNode = renderedNodes.find(element => element.props['data-node-id'] === 'r5')
  assert.ok(JSON.stringify(dependentNode).includes('1 项前置'))

  selectedNode.props.onPointerDown({ button: 0, stopPropagation() {} })
  assert.equal(selectedId, 'r1')
  selectedNode.props.onKeyDown({ key: 'Enter', preventDefault() {} })
  assert.equal(selectedId, 'r1')
})
