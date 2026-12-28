let canvasSequence = 0

const NODE_WIDTH = 224
const NODE_HEIGHT = 104
const NODE_GAP_X = 30
const BRANCH_COLUMNS = 2
const BRANCH_GAP_X = 88
const BRANCH_PAD_X = 16
const BRANCH_MODULE_GAP_X = 28
const SUBROW_GAP_Y = 32
const STAGE_GAP_Y = 96
const MODULE_ROW_GAP_Y = 96
const GOAL_ROW_GAP_Y = 96
const STAGE_TOP_GAP_Y = 96
const STAGE_GUTTER_X = 232
const MIN_WORLD_WIDTH = 800
const TOP_PAD = 48
const WORLD_SIDE_PAD = 56
const ROUTE_RIGHT_PAD = 92
const HIERARCHY_SPINE_OFFSET = 26
const MIN_ZOOM = 0.2
const MAX_ZOOM = 2.4

const KIND_LABEL = {
  goal: '目标',
  module: '模块',
  requirement: '需求',
}

const KIND_MARK = {
  goal: '目',
  module: '模',
  requirement: '需',
}

const STATUS_LABEL = {
  pending: '待澄清',
  confirmed: '已确认',
  deferred: '暂缓',
  excluded: '已排除',
}

const PRIORITY_LABEL = {
  high: '高',
  medium: '中',
  low: '低',
}

function clamp(value, min, max) {
  return Math.min(max, Math.max(min, value))
}

function finiteNumber(value) {
  return typeof value === 'number' && Number.isFinite(value)
}

function positionKey(id) {
  return `${typeof id}:${String(id)}`
}

export function normalizeNodes(nodes) {
  const source = Array.isArray(nodes) ? nodes : []
  const seen = new Set()
  const result = []

  for (const node of source) {
    if (!node || node.id === undefined || node.id === null || node.id === '') continue
    const key = positionKey(node.id)
    if (seen.has(key)) continue
    seen.add(key)
    result.push({
      ...node,
      kind: KIND_LABEL[node.kind] ? node.kind : 'requirement',
      priority: PRIORITY_LABEL[node.priority] ? node.priority : 'medium',
      status: STATUS_LABEL[node.status] ? node.status : 'pending',
      dependsOn: Array.isArray(node.dependsOn) ? node.dependsOn : [],
    })
  }

  return result
}

function cleanPoints(points) {
  const deduped = []
  for (const point of points) {
    const last = deduped[deduped.length - 1]
    if (!last || Math.abs(last.x - point.x) > 0.05 || Math.abs(last.y - point.y) > 0.05) {
      deduped.push({ x: point.x, y: point.y })
    }
  }
  if (deduped.length <= 2) return deduped
  const compact = [deduped[0]]
  for (let index = 1; index < deduped.length - 1; index += 1) {
    const prev = compact[compact.length - 1]
    const current = deduped[index]
    const next = deduped[index + 1]
    const sameX = Math.abs(prev.x - current.x) < 0.05 && Math.abs(current.x - next.x) < 0.05
    const sameY = Math.abs(prev.y - current.y) < 0.05 && Math.abs(current.y - next.y) < 0.05
    if (sameX || sameY) continue
    compact.push(current)
  }
  compact.push(deduped[deduped.length - 1])
  return compact
}

export function roundedPath(points, radius = 9) {
  const pts = cleanPoints(points)
  if (pts.length < 2) return ''
  const fixed = value => Math.round(value * 10) / 10
  let path = `M ${fixed(pts[0].x)} ${fixed(pts[0].y)}`
  for (let index = 1; index < pts.length - 1; index += 1) {
    const prev = pts[index - 1]
    const current = pts[index]
    const next = pts[index + 1]
    const lengthPrev = Math.hypot(current.x - prev.x, current.y - prev.y)
    const lengthNext = Math.hypot(next.x - current.x, next.y - current.y)
    const corner = Math.min(radius, lengthPrev / 2, lengthNext / 2)
    if (corner < 0.5) {
      path += ` L ${fixed(current.x)} ${fixed(current.y)}`
      continue
    }
    const inX = current.x - ((current.x - prev.x) / lengthPrev) * corner
    const inY = current.y - ((current.y - prev.y) / lengthPrev) * corner
    const outX = current.x + ((next.x - current.x) / lengthNext) * corner
    const outY = current.y + ((next.y - current.y) / lengthNext) * corner
    path += ` L ${fixed(inX)} ${fixed(inY)} Q ${fixed(current.x)} ${fixed(current.y)} ${fixed(outX)} ${fixed(outY)}`
  }
  const last = pts[pts.length - 1]
  path += ` L ${fixed(last.x)} ${fixed(last.y)}`
  return path
}

function segmentHitsBox(a, b, box, margin = 0) {
  const left = box.x - margin
  const right = box.x + box.w + margin
  const top = box.y - margin
  const bottom = box.y + box.h + margin
  if (Math.abs(a.x - b.x) < 0.05) {
    if (!(a.x > left && a.x < right)) return false
    const y1 = Math.min(a.y, b.y)
    const y2 = Math.max(a.y, b.y)
    return y2 > top && y1 < bottom
  }
  if (Math.abs(a.y - b.y) < 0.05) {
    if (!(a.y > top && a.y < bottom)) return false
    const x1 = Math.min(a.x, b.x)
    const x2 = Math.max(a.x, b.x)
    return x2 > left && x1 < right
  }
  const segLeft = Math.min(a.x, b.x)
  const segRight = Math.max(a.x, b.x)
  const segTop = Math.min(a.y, b.y)
  const segBottom = Math.max(a.y, b.y)
  return segRight > left && segLeft < right && segBottom > top && segTop < bottom
}

export function polylineClear(points, boxes, margin = 0) {
  for (let index = 0; index < points.length - 1; index += 1) {
    const a = points[index]
    const b = points[index + 1]
    for (const box of boxes) {
      if (segmentHitsBox(a, b, box, margin)) return false
    }
  }
  return true
}

function toBox(value) {
  return {
    x: value.x,
    y: value.y,
    w: finiteNumber(value.w) ? value.w : NODE_WIDTH,
    h: finiteNumber(value.h) ? value.h : NODE_HEIGHT,
  }
}

const ROUTE_FRAMES = {
  down: {
    boxToLocal: box => ({ x: box.x, y: box.y, w: box.w, h: box.h }),
    pointToWorld: point => ({ x: point.x, y: point.y }),
  },
  up: {
    boxToLocal: box => ({ x: box.x, y: -box.y - box.h, w: box.w, h: box.h }),
    pointToWorld: point => ({ x: point.x, y: -point.y }),
  },
  right: {
    boxToLocal: box => ({ x: box.y, y: box.x, w: box.h, h: box.w }),
    pointToWorld: point => ({ x: point.y, y: point.x }),
  },
  left: {
    boxToLocal: box => ({ x: box.y, y: -box.x - box.w, w: box.h, h: box.w }),
    pointToWorld: point => ({ x: -point.y, y: point.x }),
  },
}

function routeDown(fromBox, toBoxValue, obstacles, margin) {
  const start = { x: fromBox.x + fromBox.w / 2, y: fromBox.y + fromBox.h }
  const end = { x: toBoxValue.x + toBoxValue.w / 2, y: toBoxValue.y }
  const aligned = Math.abs(start.x - end.x) < 0.5
  const gap = end.y - start.y

  if (gap > 12) {
    const laneCandidates = [
      start.y + gap / 2,
      start.y + Math.min(22, gap / 2),
      end.y - Math.min(22, gap / 2),
    ]
    for (const laneY of laneCandidates) {
      const points = aligned
        ? [{ ...start }, { ...end }]
        : [{ ...start }, { x: start.x, y: laneY }, { x: end.x, y: laneY }, { ...end }]
      if (polylineClear(points, obstacles, margin)) return cleanPoints(points)
    }
  }

  const baseRight = Math.max(fromBox.x + fromBox.w, toBoxValue.x + toBoxValue.w)
  const baseLeft = Math.min(fromBox.x, toBoxValue.x)
  const channels = []
  for (let step = 0; step < 8; step += 1) {
    channels.push(baseRight + 26 + step * 14)
    channels.push(baseLeft - 26 - step * 14)
  }

  const exitLimit = Math.min(end.y - 12, start.y + 212)
  const entryLimit = Math.max(start.y + 12, end.y - 212)
  for (const channelX of channels) {
    let exitY = null
    for (let y = start.y + 12; y <= exitLimit + 0.01; y += 8) {
      const stub = [{ ...start }, { x: start.x, y }]
      const horizontal = [{ x: start.x, y }, { x: channelX, y }]
      if (polylineClear(stub, obstacles, margin) && polylineClear(horizontal, obstacles, margin)) {
        exitY = y
        break
      }
    }
    if (exitY === null) continue

    let entryY = null
    const entryFloor = Math.max(exitY + 8, entryLimit)
    for (let y = end.y - 12; y >= entryFloor - 0.01; y -= 8) {
      const stub = [{ x: end.x, y }, { ...end }]
      const horizontal = [{ x: channelX, y }, { x: end.x, y }]
      if (polylineClear(stub, obstacles, margin) && polylineClear(horizontal, obstacles, margin)) {
        entryY = y
        break
      }
    }
    if (entryY === null || entryY <= exitY + 4) continue

    const vertical = [{ x: channelX, y: exitY }, { x: channelX, y: entryY }]
    if (!polylineClear(vertical, obstacles, margin)) continue
    return cleanPoints([
      { ...start },
      { x: start.x, y: exitY },
      { x: channelX, y: exitY },
      { x: channelX, y: entryY },
      { x: end.x, y: entryY },
      { ...end },
    ])
  }

  const fallbackY = start.y + Math.max(8, gap / 2)
  return cleanPoints(aligned
    ? [{ ...start }, { ...end }]
    : [{ ...start }, { x: start.x, y: fallbackY }, { x: end.x, y: fallbackY }, { ...end }])
}

export function routeOrthogonalLink(source, target, obstacles = [], options = {}) {
  const sourceBox = toBox(source)
  const targetBox = toBox(target)
  const obstacleBoxes = obstacles.map(toBox)
  const radius = finiteNumber(options.radius) ? options.radius : 10
  const margin = finiteNumber(options.margin) ? options.margin : 6

  const verticalDown = targetBox.y - (sourceBox.y + sourceBox.h)
  const verticalUp = sourceBox.y - (targetBox.y + targetBox.h)
  let direction
  if (verticalDown >= -1) direction = 'down'
  else if (verticalUp >= -1) direction = 'up'
  else if (targetBox.x >= sourceBox.x + sourceBox.w - 1) direction = 'right'
  else if (sourceBox.x >= targetBox.x + targetBox.w - 1) direction = 'left'
  else direction = (targetBox.y + targetBox.h / 2) >= (sourceBox.y + sourceBox.h / 2) ? 'down' : 'up'

  const frame = ROUTE_FRAMES[direction]
  const localRoute = routeDown(
    frame.boxToLocal(sourceBox),
    frame.boxToLocal(targetBox),
    obstacleBoxes.map(frame.boxToLocal),
    margin,
  )
  const points = cleanPoints(localRoute.map(frame.pointToWorld))
  return { points, path: roundedPath(points, radius), direction }
}

function computeRequirementStages(nodes, byId, branchByKey) {
  const memo = new Map()
  const visiting = new Set()

  function stageOf(node) {
    if (memo.has(node.id)) return memo.get(node.id)
    if (visiting.has(node.id)) return 1
    visiting.add(node.id)
    let stage = 1
    for (const depId of node.dependsOn) {
      if (depId === node.id) continue
      const dep = byId.get(depId)
      if (!dep || dep.kind !== 'requirement') continue
      if (branchByKey.get(positionKey(dep.id)) !== branchByKey.get(positionKey(node.id))) continue
      stage = Math.max(stage, stageOf(dep) + 1)
    }
    visiting.delete(node.id)
    memo.set(node.id, stage)
    return stage
  }

  for (const node of nodes) {
    if (node.kind === 'requirement') stageOf(node)
  }
  return memo
}

function nearestModuleAncestor(node, byId) {
  const seen = new Set([node.id])
  let current = node
  while (current && current.parentId !== '' && current.parentId !== undefined && current.parentId !== null) {
    if (seen.has(current.parentId)) break
    seen.add(current.parentId)
    const parent = byId.get(current.parentId)
    if (!parent) return { module: null, goal: null }
    if (parent.kind === 'module') return { module: parent, goal: null }
    if (parent.kind === 'goal') return { module: null, goal: parent }
    current = parent
  }
  return { module: null, goal: null }
}

function collectModuleTree(root, moduleChildren, assigned) {
  const modules = []
  const queue = [{ node: root, level: 0 }]
  while (queue.length) {
    const { node, level } = queue.shift()
    if (assigned.has(node.id)) continue
    assigned.add(node.id)
    modules.push({ node, level })
    for (const child of moduleChildren.get(node.id) || []) {
      if (!assigned.has(child.id)) queue.push({ node: child, level: level + 1 })
    }
  }
  return modules
}

function buildHierarchyRoutes(nodes, byId, nodeMeta) {
  const routes = new Map()
  for (const child of nodes) {
    if (child.kind === 'goal') continue
    if (child.parentId === '' || child.parentId === undefined || child.parentId === null) continue
    if (child.parentId === child.id) continue
    const parent = byId.get(child.parentId)
    if (!parent || parent.kind === 'requirement') continue
    const childKey = positionKey(child.id)
    const parentKey = positionKey(parent.id)
    const childMeta = nodeMeta.get(childKey)
    const parentMeta = nodeMeta.get(parentKey)
    if (!childMeta || !parentMeta || !childMeta.auto || !parentMeta.auto) continue
    const parentBottom = parentMeta.auto.y + NODE_HEIGHT
    const parentCenterX = parentMeta.auto.x + NODE_WIDTH / 2
    const childCenterX = childMeta.auto.x + NODE_WIDTH / 2

    if (child.kind === 'module') {
      const childTop = childMeta.auto.y
      if (childTop <= parentBottom + 6) continue
      const busY = parentBottom + (childTop - parentBottom) / 2
      const points = cleanPoints([
        { x: parentCenterX, y: parentBottom },
        { x: parentCenterX, y: busY },
        { x: childCenterX, y: busY },
        { x: childCenterX, y: childTop },
      ])
      routes.set(childKey, { points, path: roundedPath(points, 9), mode: 'bus' })
      continue
    }

    if (child.kind === 'requirement' && childMeta.branch) {
      const branch = childMeta.branch
      const spineX = branch.x + branch.width + HIERARCHY_SPINE_OFFSET
      const busY = parentBottom + 34
      const childBranchY = childMeta.auto.y - 14
      if (childBranchY <= busY + 8) continue
      const points = cleanPoints([
        { x: parentCenterX, y: parentBottom },
        { x: parentCenterX, y: busY },
        { x: spineX, y: busY },
        { x: spineX, y: childBranchY },
        { x: childCenterX, y: childBranchY },
        { x: childCenterX, y: childMeta.auto.y },
      ])
      routes.set(childKey, { points, path: roundedPath(points, 9), mode: 'spine' })
    }
  }
  return routes
}

function buildDependencyRoutes(nodes, byId, nodeMeta) {
  const routes = new Map()
  const seen = new Set()
  const boxes = []
  for (const [key, meta] of nodeMeta) {
    if (!meta.auto) continue
    boxes.push({ key, x: meta.auto.x, y: meta.auto.y, w: NODE_WIDTH, h: NODE_HEIGHT })
  }

  for (const target of nodes) {
    if (target.kind !== 'requirement') continue
    for (const depId of target.dependsOn) {
      if (depId === target.id) continue
      const source = byId.get(depId)
      if (!source || source.kind !== 'requirement') continue
      const sourceKey = positionKey(source.id)
      const targetKey = positionKey(target.id)
      const pairKey = `${sourceKey}=>${targetKey}`
      if (seen.has(pairKey)) continue
      seen.add(pairKey)
      const sourceMeta = nodeMeta.get(sourceKey)
      const targetMeta = nodeMeta.get(targetKey)
      if (!sourceMeta?.auto || !targetMeta?.auto) continue
      const obstacles = boxes.filter(box => box.key !== sourceKey && box.key !== targetKey)
      const route = routeOrthogonalLink(
        sourceMeta.auto,
        targetMeta.auto,
        obstacles,
        { radius: 10, margin: 6 },
      )
      routes.set(pairKey, { ...route, mode: 'orthogonal' })
    }
  }

  return routes
}

export function createAutoLayout(rawNodes) {
  const nodes = normalizeNodes(rawNodes)
  const byId = new Map(nodes.map(node => [node.id, node]))
  const inputIndex = new Map(nodes.map((node, index) => [positionKey(node.id), index]))
  const autoPositions = new Map()
  const nodeMeta = new Map()
  const makeRow = ({
    key, type, label, y, height = NODE_HEIGHT, moduleLevel = null,
  }) => ({
    key,
    type,
    label,
    moduleLevel,
    y,
    height,
    bandTop: y - 48,
    bandBottom: y + height + 40,
    labelY: y - 29,
    labelWidth: Math.max(72, 26 + label.length * 12),
  })

  const goalNodes = nodes.filter(node => node.kind === 'goal')
  const moduleNodes = nodes.filter(node => node.kind === 'module')
  const requirementNodes = nodes.filter(node => node.kind === 'requirement')

  const moduleChildren = new Map(moduleNodes.map(node => [node.id, []]))
  for (const node of moduleNodes) {
    const parent = byId.get(node.parentId)
    if (parent && parent.kind === 'module' && parent.id !== node.id) {
      moduleChildren.get(parent.id).push(node)
    }
  }

  const moduleRoots = moduleNodes.filter(node => {
    const parent = byId.get(node.parentId)
    return !parent || parent.kind !== 'module' || parent.id === node.id
  })
  const assignedModules = new Set()
  const moduleBranches = []
  for (const root of moduleRoots) {
    const tree = collectModuleTree(root, moduleChildren, assignedModules)
    if (tree.length) moduleBranches.push({ root, tree })
  }
  for (const node of moduleNodes) {
    if (assignedModules.has(node.id)) continue
    const tree = collectModuleTree(node, moduleChildren, assignedModules)
    if (tree.length) moduleBranches.push({ root: node, tree })
  }

  const moduleMeta = new Map()
  const branches = []
  for (const entry of moduleBranches) {
    const parent = byId.get(entry.root.parentId)
    const branch = {
      key: `module:${positionKey(entry.root.id)}`,
      type: 'module',
      label: entry.root.title || '功能模块',
      module: entry.root,
      goalId: parent && parent.kind === 'goal' ? parent.id : '',
      requirements: [],
      stages: new Map(),
      cols: 1,
      width: NODE_WIDTH,
      x: 0,
      modules: [],
    }
    entry.tree.forEach(({ node, level }, order) => {
      const meta = { node, branch, level, order }
      branch.modules.push(meta)
      moduleMeta.set(positionKey(node.id), meta)
    })
    branches.push(branch)
  }

  const directBranches = new Map()
  const unassignedBranch = {
    key: 'special:unassigned',
    type: 'unassigned',
    label: '未归类需求',
    module: null,
    goalId: '',
    requirements: [],
    stages: new Map(),
    cols: 1,
    width: NODE_WIDTH,
    x: 0,
    modules: [],
  }
  const requirementMeta = new Map()
  const requirementsByOwner = new Map()

  for (const node of requirementNodes) {
    const { module: ownerModule, goal } = nearestModuleAncestor(node, byId)
    let branch = null
    if (ownerModule) {
      const ownerInfo = moduleMeta.get(positionKey(ownerModule.id))
      branch = ownerInfo ? ownerInfo.branch : null
      if (!requirementsByOwner.has(positionKey(ownerModule.id))) {
        requirementsByOwner.set(positionKey(ownerModule.id), [])
      }
      requirementsByOwner.get(positionKey(ownerModule.id)).push(node)
    } else if (goal) {
      const goalKey = positionKey(goal.id)
      if (!directBranches.has(goalKey)) {
        directBranches.set(goalKey, {
          key: `direct:${goalKey}`,
          type: 'direct',
          label: '直接归属目标',
          module: null,
          goalId: goal.id,
          requirements: [],
          stages: new Map(),
          cols: 1,
          width: NODE_WIDTH,
          x: 0,
          modules: [],
        })
      }
      branch = directBranches.get(goalKey)
    }
    if (!branch) branch = unassignedBranch
    branch.requirements.push(node)
    requirementMeta.set(positionKey(node.id), { ownerModule, branch })
  }

  const orderedBranches = []
  const usedBranches = new Set()
  for (const goal of goalNodes) {
    for (const branch of branches) {
      if (branch.goalId === goal.id && !usedBranches.has(branch)) {
        orderedBranches.push(branch)
        usedBranches.add(branch)
      }
    }
    const direct = directBranches.get(positionKey(goal.id))
    if (direct && direct.requirements.length && !usedBranches.has(direct)) {
      orderedBranches.push(direct)
      usedBranches.add(direct)
    }
  }
  for (const branch of branches) {
    if (!usedBranches.has(branch)) {
      orderedBranches.push(branch)
      usedBranches.add(branch)
    }
  }
  for (const branch of directBranches.values()) {
    if (!usedBranches.has(branch) && branch.requirements.length) {
      orderedBranches.push(branch)
      usedBranches.add(branch)
    }
  }
  if (unassignedBranch.requirements.length) orderedBranches.push(unassignedBranch)

  const branchByKey = new Map()
  for (const branch of orderedBranches) {
    for (const node of branch.requirements) branchByKey.set(positionKey(node.id), branch.key)
  }
  const stageByKey = computeRequirementStages(requirementNodes, byId, branchByKey)
  const requirementStages = [...new Set(
    requirementNodes.map(node => stageByKey.get(node.id) || 1),
  )].sort((left, right) => left - right)
  const stageIndex = new Map(requirementStages.map((stage, index) => [stage, index]))
  const hasRequirements = requirementStages.length > 0

  for (const branch of orderedBranches) {
    let maxStageCount = 0
    for (const node of branch.requirements) {
      const stage = stageByKey.get(node.id) || 1
      if (!branch.stages.has(stage)) branch.stages.set(stage, [])
      branch.stages.get(stage).push(node)
      maxStageCount = Math.max(maxStageCount, branch.stages.get(stage).length)
    }
    branch.cols = maxStageCount > 0 ? clamp(maxStageCount, 1, BRANCH_COLUMNS) : 1
    branch.bottom = 0
    const requirementWidth = branch.cols * NODE_WIDTH + (branch.cols - 1) * NODE_GAP_X
    const moduleLevelCounts = new Map()
    for (const meta of branch.modules) {
      moduleLevelCounts.set(meta.level, (moduleLevelCounts.get(meta.level) || 0) + 1)
    }
    const maxModuleLevelCount = Math.max(0, ...moduleLevelCounts.values())
    const moduleWidth = maxModuleLevelCount > 0
      ? maxModuleLevelCount * NODE_WIDTH + (maxModuleLevelCount - 1) * BRANCH_MODULE_GAP_X
      : 0
    branch.width = Math.max(NODE_WIDTH, requirementWidth, moduleWidth)
  }

  const totalBranchWidth = orderedBranches.reduce((sum, branch) => sum + branch.width, 0)
    + Math.max(0, orderedBranches.length - 1) * BRANCH_GAP_X
  let initialWidth
  let startX
  if (hasRequirements) {
    initialWidth = Math.max(MIN_WORLD_WIDTH, STAGE_GUTTER_X + totalBranchWidth + ROUTE_RIGHT_PAD)
    const available = initialWidth - STAGE_GUTTER_X - ROUTE_RIGHT_PAD
    startX = STAGE_GUTTER_X + Math.max(0, (available - totalBranchWidth) / 2)
  } else {
    initialWidth = Math.max(MIN_WORLD_WIDTH, totalBranchWidth + WORLD_SIDE_PAD * 2)
    startX = Math.max(WORLD_SIDE_PAD, (initialWidth - totalBranchWidth) / 2)
  }
  let cursorX = startX
  for (const branch of orderedBranches) {
    branch.x = cursorX
    cursorX += branch.width + BRANCH_GAP_X
  }

  for (const node of nodes) {
    const key = positionKey(node.id)
    const requirementEntry = requirementMeta.get(key)
    nodeMeta.set(key, {
      node,
      stage: requirementEntry ? (stageByKey.get(node.id) || 1) : null,
      stageIndex: requirementEntry ? stageIndex.get(stageByKey.get(node.id) || 1) : null,
      branch: requirementEntry ? requirementEntry.branch : null,
      ownerModule: requirementEntry ? requirementEntry.ownerModule : null,
      moduleMeta: moduleMeta.get(key) || null,
      subrow: 0,
      subrowCount: 1,
      isFirstSubrow: true,
      isLastSubrow: true,
      auto: null,
      isolated: false,
    })
  }

  const rows = []
  const moduleRowYs = new Map()
  let goalRowY = null
  let cursorY = TOP_PAD

  if (goalNodes.length) {
    goalRowY = cursorY
    rows.push(makeRow({ key: 'goal', type: 'goal', label: '项目目标', y: goalRowY }))
    cursorY = goalRowY + NODE_HEIGHT + (moduleNodes.length ? GOAL_ROW_GAP_Y : hasRequirements ? STAGE_TOP_GAP_Y : 0)
  }

  const moduleLevels = [...new Set([...moduleMeta.values()].map(meta => meta.level))].sort((left, right) => left - right)
  moduleLevels.forEach((level, index) => {
    const y = cursorY
    moduleRowYs.set(level, y)
    rows.push(makeRow({
      key: `module-${level}`,
      type: 'module',
      label: level === 0 ? '功能模块' : '子模块',
      y,
      moduleLevel: level,
    }))
    const lastLevel = index === moduleLevels.length - 1
    cursorY = y + NODE_HEIGHT + (lastLevel ? (hasRequirements ? STAGE_TOP_GAP_Y : 0) : MODULE_ROW_GAP_Y)
  })
  const requirementStartY = cursorY
  let requirementsBottom = requirementStartY

  const ownerRank = node => {
    const entry = requirementMeta.get(positionKey(node.id))
    if (!entry || !entry.ownerModule) return -1
    const info = moduleMeta.get(positionKey(entry.ownerModule.id))
    return info ? info.order : -1
  }
  const barycenter = node => {
    let total = 0
    let count = 0
    for (const depId of node.dependsOn) {
      if (depId === node.id) continue
      const dep = byId.get(depId)
      if (!dep || dep.kind !== 'requirement') continue
      const position = autoPositions.get(positionKey(dep.id))
      if (!position) continue
      total += position.x + NODE_WIDTH / 2
      count += 1
    }
    return count ? total / count : null
  }

  for (const branch of orderedBranches) {
    let branchCursorY = requirementStartY
    const branchStages = [...branch.stages.keys()].sort((left, right) => left - right)
    for (const stage of branchStages) {
      const group = branch.stages.get(stage)
      if (!group.length) continue
      const sorted = [...group].sort((left, right) => {
        const ownerDiff = ownerRank(left) - ownerRank(right)
        if (ownerDiff) return ownerDiff
        const leftBary = barycenter(left)
        const rightBary = barycenter(right)
        if (leftBary !== null && rightBary !== null) {
          if (Math.abs(leftBary - rightBary) > 1) return leftBary - rightBary
        } else if (leftBary !== null) return -1
        else if (rightBary !== null) return 1
        return (inputIndex.get(positionKey(left.id)) || 0) - (inputIndex.get(positionKey(right.id)) || 0)
      })
      const chunks = []
      for (let index = 0; index < sorted.length; index += branch.cols) {
        chunks.push(sorted.slice(index, index + branch.cols))
      }
      const stageHeight = chunks.length * NODE_HEIGHT + Math.max(0, chunks.length - 1) * SUBROW_GAP_Y
      chunks.forEach((chunk, subrow) => {
        const rowWidth = chunk.length * NODE_WIDTH + Math.max(0, chunk.length - 1) * NODE_GAP_X
        const offsetX = branch.x + (branch.width - rowWidth) / 2
        chunk.forEach((node, columnIndex) => {
          const key = positionKey(node.id)
          const position = {
            x: offsetX + columnIndex * (NODE_WIDTH + NODE_GAP_X),
            y: branchCursorY + subrow * (NODE_HEIGHT + SUBROW_GAP_Y),
          }
          autoPositions.set(key, position)
          const meta = nodeMeta.get(key)
          meta.auto = position
          meta.stage = stage
          meta.stageIndex = stageIndex.get(stage)
          meta.subrow = subrow
          meta.subrowCount = chunks.length
          meta.isFirstSubrow = subrow === 0
          meta.isLastSubrow = subrow === chunks.length - 1
        })
      })
      branch.bottom = Math.max(branch.bottom, branchCursorY + stageHeight)
      requirementsBottom = Math.max(requirementsBottom, branch.bottom)
      branchCursorY += stageHeight + STAGE_GAP_Y
    }
  }

  const moduleSpanMemo = new Map()
  const moduleSpanVisiting = new Set()
  function spanOfModule(module) {
    const moduleKey = positionKey(module.id)
    if (moduleSpanMemo.has(moduleKey)) return moduleSpanMemo.get(moduleKey)
    if (moduleSpanVisiting.has(moduleKey)) return null
    moduleSpanVisiting.add(moduleKey)
    let minX = Infinity
    let maxX = -Infinity
    for (const node of requirementsByOwner.get(moduleKey) || []) {
      const position = autoPositions.get(positionKey(node.id))
      if (!position) continue
      minX = Math.min(minX, position.x)
      maxX = Math.max(maxX, position.x + NODE_WIDTH)
    }
    for (const child of moduleChildren.get(module.id) || []) {
      const span = spanOfModule(child)
      if (!span) continue
      minX = Math.min(minX, span.minX)
      maxX = Math.max(maxX, span.maxX)
    }
    moduleSpanVisiting.delete(moduleKey)
    const result = minX === Infinity ? null : { minX, maxX }
    moduleSpanMemo.set(moduleKey, result)
    return result
  }

  for (const branch of orderedBranches) {
    if (!branch.modules.length) continue
    const levels = new Map()
    for (const meta of branch.modules) {
      if (!levels.has(meta.level)) levels.set(meta.level, [])
      levels.get(meta.level).push(meta)
    }
    for (const [level, list] of levels) {
      const withCenter = list.map(meta => {
        const span = spanOfModule(meta.node)
        const center = span ? (span.minX + span.maxX) / 2 : branch.x + branch.width / 2
        return { meta, center }
      })
      withCenter.sort((left, right) => (
        (left.center - right.center)
        || ((inputIndex.get(positionKey(left.meta.node.id)) || 0) - (inputIndex.get(positionKey(right.meta.node.id)) || 0))
      ))
      const count = withCenter.length
      const totalWidth = count * NODE_WIDTH + (count - 1) * BRANCH_MODULE_GAP_X
      const averageCenter = withCenter.reduce((sum, item) => sum + item.center, 0) / count
      const baseX = clamp(
        averageCenter - totalWidth / 2,
        branch.x,
        branch.x + branch.width - totalWidth,
      )
      const rowY = moduleRowYs.get(level)
      withCenter.forEach((item, index) => {
        const position = {
          x: baseX + index * (NODE_WIDTH + BRANCH_MODULE_GAP_X),
          y: rowY,
        }
        autoPositions.set(positionKey(item.meta.node.id), position)
        nodeMeta.get(positionKey(item.meta.node.id)).auto = position
      })
    }
  }

  const allMinX = orderedBranches.length
    ? Math.min(...orderedBranches.map(branch => branch.x))
    : (initialWidth - NODE_WIDTH) / 2
  const allMaxX = orderedBranches.length
    ? Math.max(...orderedBranches.map(branch => branch.x + branch.width))
    : (initialWidth + NODE_WIDTH) / 2
  const goalInfos = goalNodes.map(goal => {
    let minX = Infinity
    let maxX = -Infinity
    for (const branch of orderedBranches) {
      if (branch.goalId !== goal.id) continue
      minX = Math.min(minX, branch.x)
      maxX = Math.max(maxX, branch.x + branch.width)
    }
    const desiredX = Number.isFinite(minX)
      ? (minX + maxX) / 2 - NODE_WIDTH / 2
      : (allMinX + allMaxX) / 2 - NODE_WIDTH / 2
    return { goal, desiredX }
  }).sort((left, right) => (
    (left.desiredX - right.desiredX)
    || ((inputIndex.get(positionKey(left.goal.id)) || 0) - (inputIndex.get(positionKey(right.goal.id)) || 0))
  ))
  let goalCursorX = -Infinity
  for (const info of goalInfos) {
    let x = Math.max(WORLD_SIDE_PAD, info.desiredX)
    if (x < goalCursorX + BRANCH_MODULE_GAP_X) x = goalCursorX + BRANCH_MODULE_GAP_X
    goalCursorX = x + NODE_WIDTH
    const position = { x, y: goalRowY }
    autoPositions.set(positionKey(info.goal.id), position)
    nodeMeta.get(positionKey(info.goal.id)).auto = position
  }

  const dependentCounts = new Map()
  for (const node of requirementNodes) {
    for (const depId of node.dependsOn) {
      if (depId === node.id) continue
      const dep = byId.get(depId)
      if (!dep || dep.kind !== 'requirement') continue
      const depKey = positionKey(dep.id)
      dependentCounts.set(depKey, (dependentCounts.get(depKey) || 0) + 1)
    }
  }
  for (const node of requirementNodes) {
    const validDeps = node.dependsOn.filter(depId => {
      if (depId === node.id) return false
      const dep = byId.get(depId)
      return dep && dep.kind === 'requirement'
    })
    const key = positionKey(node.id)
    const meta = nodeMeta.get(key)
    const hasDependents = dependentCounts.has(key)
    meta.isolated = validDeps.length === 0 && !hasDependents
    meta.dependencyLabel = validDeps.length
      ? `${validDeps.length} 项前置`
      : hasDependents ? '无前置' : '独立'
  }

  const columns = []
  orderedBranches.forEach((branch, index) => {
    if (!branch.requirements.length) return
    const bandX = branch.x - BRANCH_PAD_X
    const bandY = moduleRowYs.has(0) ? moduleRowYs.get(0) - 48 : requirementStartY - 48
    columns.push({
      key: branch.key,
      type: branch.type,
      label: branch.label,
      x: branch.x,
      width: branch.width,
      bandX,
      bandY,
      bandWidth: branch.width + BRANCH_PAD_X * 2,
      bandHeight: branch.bottom - bandY + 40,
      alt: index % 2 === 1,
    })
  })

  const headers = []
  for (const branch of orderedBranches) {
    if (!['direct', 'unassigned'].includes(branch.type) || !branch.requirements.length) continue
    const headerWidth = 118
    const headerHeight = 26
    const x = branch.x + branch.width / 2 - headerWidth / 2
    let y
    if (moduleRowYs.has(0)) {
      y = moduleRowYs.get(0) + (NODE_HEIGHT - headerHeight) / 2
    } else {
      const bandTop = requirementStartY - 48
      if (goalRowY !== null) {
        const gapTop = goalRowY + NODE_HEIGHT
        y = Math.min(gapTop + 6, bandTop - headerHeight - 4)
      } else {
        y = Math.max(8, bandTop - headerHeight - 6)
      }
    }
    headers.push({ key: branch.key, x, y, width: headerWidth, height: headerHeight, label: branch.label, kind: branch.type })
  }

  let maxRight = STAGE_GUTTER_X
  for (const position of autoPositions.values()) {
    maxRight = Math.max(maxRight, position.x + NODE_WIDTH)
  }
  for (const branch of orderedBranches) {
    maxRight = Math.max(
      maxRight,
      branch.x + branch.width + (branch.requirements.length ? ROUTE_RIGHT_PAD : BRANCH_PAD_X),
    )
  }
  const width = Math.max(initialWidth, maxRight + WORLD_SIDE_PAD)
  const lastBandBottom = Math.max(
    requirementsBottom + 48,
    ...rows.map(row => row.bandBottom),
    TOP_PAD + NODE_HEIGHT,
  )
  const height = Math.max(420, lastBandBottom + 40)

  const hierarchyRoutes = buildHierarchyRoutes(nodes, byId, nodeMeta)
  const dependencyRoutes = buildDependencyRoutes(nodes, byId, nodeMeta)

  return {
    autoPositions,
    rows,
    columns,
    headers,
    width,
    height,
    stages: requirementStages,
    stageIndex,
    nodeMeta,
    hierarchyRoutes,
    dependencyRoutes,
    branches: orderedBranches,
  }
}

export function resolveNodePositions(nodes, layout, localPositions = {}) {
  return (Array.isArray(nodes) ? nodes : []).map(node => {
    const key = positionKey(node.id)
    const local = localPositions[key]
    const hasLocalPosition = local && finiteNumber(local.x) && finiteNumber(local.y)
    const hasNodePosition = finiteNumber(node.x) && finiteNumber(node.y)
    const configured = hasNodePosition ? { x: node.x, y: node.y } : (layout.autoPositions.get(key) || { x: 0, y: 0 })
    return {
      ...node,
      ...(hasLocalPosition ? { x: local.x, y: local.y } : configured),
    }
  })
}

export function computeCanvasExtent(positionedNodes, layout) {
  const stageWidth = Math.max(
    layout.width,
    ...layout.columns.map(column => column.bandX + column.bandWidth + 28),
    ...layout.headers.map(header => header.x + header.width + 28),
    ...positionedNodes.map(node => node.x + NODE_WIDTH + ROUTE_RIGHT_PAD),
    1,
  )
  const stageHeight = Math.max(
    layout.height,
    ...layout.rows.map(row => row.bandBottom + 24),
    ...positionedNodes.map(node => node.y + NODE_HEIGHT + 72),
    420,
  )
  return { width: stageWidth, height: stageHeight }
}

export function buildTopologyLinks(positionedNodes, layout) {
  const positionedMap = new Map(positionedNodes.map(node => [positionKey(node.id), node]))
  const boxes = positionedNodes.map(node => ({
    key: positionKey(node.id),
    x: node.x,
    y: node.y,
    w: NODE_WIDTH,
    h: NODE_HEIGHT,
  }))
  const boxByKey = new Map(boxes.map(box => [box.key, box]))
  const atAuto = new Map(positionedNodes.map(node => {
    const key = positionKey(node.id)
    const auto = layout.autoPositions.get(key)
    return [key, !!auto && Math.abs(node.x - auto.x) < 0.5 && Math.abs(node.y - auto.y) < 0.5]
  }))
  const otherBoxes = excludeKeys => boxes.filter(box => !excludeKeys.has(box.key))

  const hierarchyLinks = []
  for (const child of positionedNodes) {
    if (child.kind === 'goal') continue
    if (child.parentId === '' || child.parentId === undefined || child.parentId === null) continue
    if (child.parentId === child.id) continue
    const parent = positionedMap.get(positionKey(child.parentId))
    if (!parent || parent.kind === 'requirement') continue
    const childKey = positionKey(child.id)
    const parentKey = positionKey(parent.id)
    const exclude = new Set([childKey, parentKey])
    const obstacles = otherBoxes(exclude)
    const autoRoute = layout.hierarchyRoutes.get(childKey)
    let route
    let automatic = false
    if (autoRoute && atAuto.get(childKey) && atAuto.get(parentKey)
      && polylineClear(autoRoute.points, obstacles, 1.5)) {
      route = autoRoute
      automatic = true
    } else {
      route = routeOrthogonalLink(
        boxByKey.get(parentKey),
        boxByKey.get(childKey),
        obstacles,
        { radius: 9, margin: 6 },
      )
    }
    hierarchyLinks.push({ parent, child, path: route.path, points: route.points, automatic })
  }

  const dependencyLinks = []
  const seen = new Set()
  for (const target of positionedNodes) {
    for (const depId of Array.isArray(target.dependsOn) ? target.dependsOn : []) {
      if (depId === target.id) continue
      const source = positionedMap.get(positionKey(depId))
      if (!source) continue
      const sourceKey = positionKey(source.id)
      const targetKey = positionKey(target.id)
      const pairKey = `${sourceKey}=>${targetKey}`
      if (seen.has(pairKey)) continue
      seen.add(pairKey)
      const exclude = new Set([sourceKey, targetKey])
      const obstacles = otherBoxes(exclude)
      const autoRoute = layout.dependencyRoutes.get(pairKey)
      let route
      let automatic = false
      if (autoRoute && atAuto.get(sourceKey) && atAuto.get(targetKey)
        && polylineClear(autoRoute.points, obstacles, 1.5)) {
        route = autoRoute
        automatic = true
      } else {
        route = routeOrthogonalLink(
          boxByKey.get(sourceKey),
          boxByKey.get(targetKey),
          obstacles,
          { radius: 10, margin: 6 },
        )
      }
      dependencyLinks.push({
        source,
        target,
        sourceKey,
        targetKey,
        path: route.path,
        points: route.points,
        automatic,
      })
    }
  }

  return { hierarchyLinks, dependencyLinks }
}

function collectReachableKeys(startKey, adjacency) {
  const reached = new Set()
  if (!startKey || !adjacency) return reached
  const queue = [startKey]
  const visited = new Set([startKey])
  let head = 0
  while (head < queue.length) {
    const current = queue[head]
    head += 1
    for (const next of adjacency.get(current) || []) {
      if (visited.has(next) || next === startKey) continue
      visited.add(next)
      reached.add(next)
      queue.push(next)
    }
  }
  return reached
}

function hierarchyRelationScope(positionedNodes, selectedKey, selectedNode) {
  const byKey = new Map(positionedNodes.map(node => [positionKey(node.id), node]))
  const ancestorKeys = new Set()
  const seenAncestors = new Set([selectedKey])
  let current = selectedNode
  while (current) {
    const parentId = current.parentId
    if (parentId === '' || parentId === undefined || parentId === null) break
    const parentKey = positionKey(parentId)
    if (seenAncestors.has(parentKey) || parentKey === positionKey(current.id)) break
    const parent = byKey.get(parentKey)
    if (!parent) break
    seenAncestors.add(parentKey)
    ancestorKeys.add(parentKey)
    current = parent
  }

  const childrenByParent = new Map()
  for (const node of positionedNodes) {
    const parentId = node.parentId
    if (parentId === '' || parentId === undefined || parentId === null) continue
    const key = positionKey(node.id)
    const parentKey = positionKey(parentId)
    if (parentKey === key || !byKey.has(parentKey)) continue
    if (!childrenByParent.has(parentKey)) childrenByParent.set(parentKey, [])
    childrenByParent.get(parentKey).push(key)
  }

  const descendantKeys = new Set()
  if (selectedKey && byKey.has(selectedKey)) {
    const queue = [selectedKey]
    const visited = new Set([selectedKey])
    let head = 0
    while (head < queue.length) {
      const key = queue[head]
      head += 1
      for (const childKey of childrenByParent.get(key) || []) {
        if (visited.has(childKey)) continue
        visited.add(childKey)
        descendantKeys.add(childKey)
        queue.push(childKey)
      }
    }
  }

  const lineageKeys = new Set([...ancestorKeys, ...descendantKeys])
  const focusKeys = new Set([selectedKey, ...lineageKeys].filter(Boolean))
  return { ancestorKeys, descendantKeys, lineageKeys, focusKeys }
}

export function computeTopologyFocus(positionedNodes, layout, dependencyLinks, hierarchyLinks, selectedId) {
  const nodes = Array.isArray(positionedNodes) ? positionedNodes : []
  const links = Array.isArray(dependencyLinks) ? dependencyLinks : []
  const treeLinks = Array.isArray(hierarchyLinks) ? hierarchyLinks : []
  const selectedKey = selectedId === '' || selectedId === null || selectedId === undefined
    ? ''
    : positionKey(selectedId)
  const selectedNode = selectedKey
    ? nodes.find(node => positionKey(node.id) === selectedKey) || null
    : null

  if (!selectedNode) {
    return {
      active: false,
      selectedKey: '',
      upstreamKeys: new Set(),
      downstreamKeys: new Set(),
      lineageKeys: new Set(),
      focusKeys: new Set(),
      activeColumnKeys: new Set(),
      hierarchyStates: treeLinks.map(() => ({ related: false, unrelated: false })),
      dependencyStates: links.map(() => ({ relation: '', related: false, unrelated: false })),
    }
  }

  const incoming = new Map()
  const outgoing = new Map()
  for (const link of links) {
    if (!link || !link.sourceKey || !link.targetKey) continue
    if (!incoming.has(link.targetKey)) incoming.set(link.targetKey, [])
    incoming.get(link.targetKey).push(link.sourceKey)
    if (!outgoing.has(link.sourceKey)) outgoing.set(link.sourceKey, [])
    outgoing.get(link.sourceKey).push(link.targetKey)
  }
  const upstreamKeys = collectReachableKeys(selectedKey, incoming)
  const downstreamKeys = collectReachableKeys(selectedKey, outgoing)
  const { ancestorKeys, descendantKeys, lineageKeys, focusKeys } = hierarchyRelationScope(
    nodes,
    selectedKey,
    selectedNode,
  )

  const activeColumnKeys = new Set()
  for (const key of focusKeys) {
    const meta = layout?.nodeMeta?.get(key)
    const branchKey = meta?.branch?.key || meta?.moduleMeta?.branch?.key || ''
    if (branchKey) activeColumnKeys.add(branchKey)
  }

  const upstreamScope = new Set([selectedKey, ...upstreamKeys])
  const downstreamScope = new Set([selectedKey, ...downstreamKeys])

  const dependencyStates = links.map(link => {
    let relation = ''
    if (upstreamScope.has(link.sourceKey) && upstreamScope.has(link.targetKey)) relation = 'upstream'
    else if (downstreamScope.has(link.sourceKey) && downstreamScope.has(link.targetKey)) relation = 'downstream'
    else if (
      (upstreamScope.has(link.sourceKey) && downstreamScope.has(link.targetKey))
      || (downstreamScope.has(link.sourceKey) && upstreamScope.has(link.targetKey))
    ) relation = 'related'
    const related = relation !== ''
    return { relation, related, unrelated: !related }
  })

  const hierarchyStates = treeLinks.map(link => {
    const parentKey = link.parent ? positionKey(link.parent.id) : ''
    const childKey = link.child ? positionKey(link.child.id) : ''
    const related = parentKey === selectedKey
      || childKey === selectedKey
      || ancestorKeys.has(childKey)
      || (descendantKeys.has(childKey) && (parentKey === selectedKey || descendantKeys.has(parentKey)))
    return { related, unrelated: !related }
  })

  return {
    active: true,
    selectedKey,
    upstreamKeys,
    downstreamKeys,
    lineageKeys,
    focusKeys,
    activeColumnKeys,
    hierarchyStates,
    dependencyStates,
  }
}

export function createPanoramaCanvas(React) {
  const {
    createElement: h,
    useCallback,
    useEffect,
    useMemo,
    useRef,
    useState,
  } = React

  return function PanoramaCanvas({
    nodes = [],
    selectedId = '',
    planning = {},
    onSelect = () => {},
    changed = [],
    onMove = () => {},
    busy = false,
    readOnly = false,
  }) {
    const [uid] = useState(() => {
      canvasSequence += 1
      return canvasSequence
    })
    const normalizedNodes = useMemo(() => normalizeNodes(nodes), [nodes])
    const layout = useMemo(() => createAutoLayout(normalizedNodes), [normalizedNodes])
    const [localPositions, setLocalPositions] = useState({})
    const [viewport, setViewport] = useState({ width: 0, height: 0 })
    const [view, setView] = useState({ x: 24, y: 24, scale: 1 })
    const [draggingId, setDraggingId] = useState('')
    const [panning, setPanning] = useState(false)
    const rootRef = useRef(null)
    const dragRef = useRef(null)
    const panRef = useRef(null)
    const userAdjustedView = useRef(false)

    const changedSet = useMemo(() => new Set(Array.isArray(changed) ? changed : []), [changed])
    const positionedNodes = useMemo(
      () => resolveNodePositions(normalizedNodes, layout, localPositions),
      [layout, localPositions, normalizedNodes],
    )
    const hasChangedNodes = useMemo(
      () => positionedNodes.some(node => changedSet.has(node.id)),
      [changedSet, positionedNodes],
    )

    const positionedMap = useMemo(
      () => new Map(positionedNodes.map(node => [node.id, node])),
      [positionedNodes],
    )

    useEffect(() => {
      if (!Object.keys(localPositions).length) return
      setLocalPositions(current => {
        let next = current
        for (const [key, local] of Object.entries(current)) {
          const node = normalizedNodes.find(item => positionKey(item.id) === key)
          if (!node) {
            if (next === current) next = { ...current }
            delete next[key]
            continue
          }
          const nodeX = finiteNumber(node.x) ? node.x : null
          const nodeY = finiteNumber(node.y) ? node.y : null
          const changedExternally = nodeX !== local.baseX || nodeY !== local.baseY
          if (changedExternally && !dragRef.current) {
            if (next === current) next = { ...current }
            delete next[key]
          }
        }
        return next
      })
    }, [localPositions, normalizedNodes])

    useEffect(() => {
      const element = rootRef.current
      if (!element || typeof ResizeObserver === 'undefined') return undefined
      const updateSize = () => {
        const rect = element.getBoundingClientRect()
        setViewport(current => {
          const width = Math.max(1, Math.round(rect.width))
          const height = Math.max(1, Math.round(rect.height))
          if (current.width === width && current.height === height) return current
          return { width, height }
        })
      }
      updateSize()
      const observer = new ResizeObserver(updateSize)
      observer.observe(element)
      return () => observer.disconnect()
    }, [])

    const { hierarchyLinks, dependencyLinks } = useMemo(
      () => buildTopologyLinks(positionedNodes, layout),
      [layout, positionedNodes],
    )
    const focus = useMemo(
      () => computeTopologyFocus(positionedNodes, layout, dependencyLinks, hierarchyLinks, selectedId),
      [dependencyLinks, hierarchyLinks, layout, positionedNodes, selectedId],
    )

    const simpleTree = layout.columns.length <= 1 && layout.rows.every(row=>row.type==='goal')
    const bounds = useMemo(() => {
      // 布局有最小画布宽度，适配视图只计算可见内容和绕行的连线。
      if (!positionedNodes.length) return {minX:0,minY:0,width:1,height:1}
      let minX = Infinity
      let minY = Infinity
      let maxX = -Infinity
      let maxY = -Infinity
      for (const link of [...hierarchyLinks,...dependencyLinks]) {
        for (const {x,y} of link.points) {
          minX = Math.min(minX,x)
          minY = Math.min(minY,y)
          maxX = Math.max(maxX,x)
          maxY = Math.max(maxY,y)
        }
      }
      for (const row of layout.rows) {
        minY = Math.min(minY, row.bandTop)
        maxY = Math.max(maxY, row.bandBottom)
      }
      for (const column of layout.columns) {
        minX = Math.min(minX, column.bandX)
        minY = Math.min(minY, column.bandY)
        maxX = Math.max(maxX, column.bandX + column.bandWidth)
        maxY = Math.max(maxY, column.bandY + column.bandHeight)
      }
      for (const header of layout.headers) {
        minX = Math.min(minX, header.x)
        minY = Math.min(minY, header.y)
        maxX = Math.max(maxX, header.x + header.width)
        maxY = Math.max(maxY, header.y + header.height)
      }
      for (const node of positionedNodes) {
        minX = Math.min(minX, node.x)
        minY = Math.min(minY, node.y)
        maxX = Math.max(maxX, node.x + NODE_WIDTH)
        maxY = Math.max(maxY, node.y + NODE_HEIGHT)
      }
      return { minX, minY, maxX, maxY, width: maxX - minX, height: maxY - minY }
    }, [layout, positionedNodes, simpleTree, hierarchyLinks, dependencyLinks])

    const fitView = useCallback(() => {
      if (!viewport.width || !viewport.height) return
      const horizontalPadding = viewport.width < 640 ? 16 : 28
      const verticalPadding = viewport.height < 480 ? 12 : 24
      const availableWidth = Math.max(120, viewport.width - horizontalPadding * 2)
      const availableHeight = Math.max(120, viewport.height - verticalPadding * 2)
      const scale = clamp(
        Math.min(availableWidth / bounds.width, availableHeight / bounds.height, 1.12),
        MIN_ZOOM,
        1.12,
      )
      setView({
        scale,
        x: (viewport.width - bounds.width * scale) / 2 - bounds.minX * scale,
        y: (viewport.height - bounds.height * scale) / 2 - bounds.minY * scale,
      })
    }, [bounds, viewport.height, viewport.width])

    const layoutSignature = useMemo(
      () => positionedNodes.map(node => `${positionKey(node.id)}:${Math.round(node.x)}:${Math.round(node.y)}`).join('|'),
      [positionedNodes],
    )

    useEffect(() => {
      if (!viewport.width || !viewport.height || !positionedNodes.length) return
      if (userAdjustedView.current) return
      fitView()
    }, [fitView, layoutSignature, positionedNodes.length, viewport.height, viewport.width])

    const zoomAt = useCallback((nextScale, anchorX, anchorY) => {
      userAdjustedView.current = true
      setView(current => {
        const scale = clamp(nextScale, MIN_ZOOM, MAX_ZOOM)
        const worldX = (anchorX - current.x) / current.scale
        const worldY = (anchorY - current.y) / current.scale
        return {
          scale,
          x: anchorX - worldX * scale,
          y: anchorY - worldY * scale,
        }
      })
    }, [])

    const handleWheel = event => {
      event.preventDefault()
      if (!viewport.width || !viewport.height) return
      const rect = rootRef.current.getBoundingClientRect()
      const anchorX = event.clientX - rect.left
      const anchorY = event.clientY - rect.top
      const factor = event.deltaY < 0 ? 1.1 : 0.9
      zoomAt(view.scale * factor, anchorX, anchorY)
    }

    const handleViewportPointerDown = event => {
      if (event.button !== 0 || event.target.closest('.pnc-node') || event.target.closest('.pnc-controls')) return
      event.currentTarget.setPointerCapture(event.pointerId)
      panRef.current = {
        pointerId: event.pointerId,
        startX: event.clientX,
        startY: event.clientY,
        viewX: view.x,
        viewY: view.y,
      }
      userAdjustedView.current = true
      setPanning(true)
    }

    const handleViewportPointerMove = event => {
      const pan = panRef.current
      if (!pan || pan.pointerId !== event.pointerId) return
      setView(current => ({
        ...current,
        x: pan.viewX + event.clientX - pan.startX,
        y: pan.viewY + event.clientY - pan.startY,
      }))
    }

    const endPan = event => {
      if (!panRef.current || panRef.current.pointerId !== event.pointerId) return
      panRef.current = null
      setPanning(false)
    }

    const restoreLocalPosition = useCallback(drag => {
      const key = positionKey(drag.id)
      setLocalPositions(current => {
        const next = { ...current }
        if (drag.previousLocal) next[key] = drag.previousLocal
        else delete next[key]
        return next
      })
    }, [])

    const handleNodePointerDown = (event, node) => {
      if (event.button !== 0 || busy) return
      event.stopPropagation()
      if (readOnly) {
        onSelect(node.id)
        return
      }
      const positioned = positionedMap.get(node.id) || node
      event.currentTarget.setPointerCapture(event.pointerId)
      dragRef.current = {
        id: node.id,
        pointerId: event.pointerId,
        startClientX: event.clientX,
        startClientY: event.clientY,
        startX: positioned.x,
        startY: positioned.y,
        latestX: positioned.x,
        latestY: positioned.y,
        baseX: finiteNumber(node.x) ? node.x : null,
        baseY: finiteNumber(node.y) ? node.y : null,
        previousLocal: localPositions[positionKey(node.id)] || null,
        moved: false,
      }
      setDraggingId(node.id)
    }

    const handleNodePointerMove = event => {
      const drag = dragRef.current
      if (!drag || drag.pointerId !== event.pointerId || String(drag.id) !== event.currentTarget.dataset.nodeId) return
      const deltaX = (event.clientX - drag.startClientX) / view.scale
      const deltaY = (event.clientY - drag.startClientY) / view.scale
      if (!drag.moved && Math.hypot(deltaX, deltaY) < 4 / view.scale) return
      drag.moved = true
      userAdjustedView.current = true
      drag.latestX = drag.startX + deltaX
      drag.latestY = drag.startY + deltaY
      const key = positionKey(drag.id)
      setLocalPositions(current => ({
        ...current,
        [key]: {
          x: drag.latestX,
          y: drag.latestY,
          baseX: drag.baseX,
          baseY: drag.baseY,
        },
      }))
    }

    const handleNodePointerUp = event => {
      const drag = dragRef.current
      if (!drag || drag.pointerId !== event.pointerId) return
      dragRef.current = null
      setDraggingId('')
      if (drag.moved) {
        const pending = onMove(drag.id, Math.round(drag.latestX), Math.round(drag.latestY))
        if (pending && typeof pending.then === 'function') {
          pending.then(ok => {
            if (ok === false) restoreLocalPosition(drag)
          }, () => restoreLocalPosition(drag))
        }
      } else {
        onSelect(drag.id)
      }
    }

    const cancelNodeDrag = event => {
      const drag = dragRef.current
      if (!drag || drag.pointerId !== event.pointerId) return
      dragRef.current = null
      setDraggingId('')
      restoreLocalPosition(drag)
    }

    const handleNodeKeyDown = (event, node) => {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault()
        onSelect(node.id)
      }
    }

    const markerId = `pnc-arrow-${uid}`
    const markerActiveId = `pnc-arrow-active-${uid}`
    const markerChangedId = `pnc-arrow-changed-${uid}`
    const markerUpstreamId = `pnc-arrow-upstream-${uid}`
    const markerDownstreamId = `pnc-arrow-downstream-${uid}`
    const treeMarkerId = `pnc-tree-arrow-${uid}`
    const treeActiveMarkerId = `pnc-tree-arrow-active-${uid}`
    const arrowMarker = (id, className, size = 10) => {
      const center = size / 2
      const inset = size * 0.1
      return h('marker', {
        id,
        markerWidth: size,
        markerHeight: size,
        refX: size * 0.8,
        refY: center,
        orient: 'auto',
        markerUnits: 'userSpaceOnUse',
      }, h('path', {
        d: `M ${inset} ${inset} L ${size - inset} ${center} L ${inset} ${size - inset} Z`,
        className,
      }))
    }
    const extent = computeCanvasExtent(positionedNodes, layout)
    const stageWidth = extent.width
    const stageHeight = extent.height
    const hierarchyOrder = hierarchyLinks
      .map((link, index) => ({ link, index }))
      .sort((left, right) => (
        Number(focus.hierarchyStates[left.index]?.related) - Number(focus.hierarchyStates[right.index]?.related)
      ))
    const dependencyScore = (link, index) => {
      const state = focus.dependencyStates[index]
      const isChanged = changedSet.has(link.source.id) || changedSet.has(link.target.id)
      return (isChanged ? 2 : 0) + (state?.related ? 1 : 0)
    }
    const dependencyOrder = dependencyLinks
      .map((link, index) => ({ link, index }))
      .sort((left, right) => (
        dependencyScore(left.link, left.index) - dependencyScore(right.link, right.index)
      ))

    return h('section', {
      className: `pnc-root${panning ? ' is-panning' : ''}${busy ? ' is-busy' : ''}`,
      'aria-label': '需求全景图画布',
      'aria-busy': busy ? 'true' : 'false',
    },
      h('div', {
        className: 'pnc-viewport',
        ref: rootRef,
        onPointerDown: handleViewportPointerDown,
        onPointerMove: handleViewportPointerMove,
        onPointerUp: endPan,
        onPointerCancel: endPan,
        onWheel: handleWheel,
      },
        h('div', {
          className: 'pnc-world',
          style: {
            width: stageWidth,
            height: stageHeight,
            transform: `translate(${view.x}px, ${view.y}px) scale(${view.scale})`,
          },
        },
          h('svg', {
            className: 'pnc-layer pnc-stage-layer',
            width: stageWidth,
            height: stageHeight,
            viewBox: `0 0 ${stageWidth} ${stageHeight}`,
            'aria-hidden': 'true',
          },
            layout.columns.map(column => h('rect', {
              key: `column-${column.key}`,
              x: column.bandX,
              y: column.bandY,
              width: column.bandWidth,
              height: column.bandHeight,
              rx: 24,
              className: `pnc-column-band is-${column.type}${column.alt ? ' is-alt' : ''}${focus.active && focus.activeColumnKeys.has(column.key) ? ' is-active' : ''}`,
            })),
            layout.rows.map(row => {
              const chipWidth = Math.min(160, Math.max(96, row.labelWidth))
              return h('g', { key: row.key, className: `pnc-stage-band is-${row.type}` },
                h('rect', {
                  x: 0,
                  y: row.bandTop,
                  width: stageWidth,
                  height: row.bandBottom - row.bandTop,
                  rx: 22,
                  className: 'pnc-stage-bg',
                }),
                h('line', {
                  x1: 0,
                  x2: stageWidth,
                  y1: row.bandBottom - 10,
                  y2: row.bandBottom - 10,
                  className: 'pnc-stage-rule',
                }),
                !simpleTree && h('g', { transform: `translate(${bounds.minX} ${row.labelY})` },
                  h('rect', {
                    width: chipWidth,
                    height: 26,
                    rx: 13,
                    className: 'pnc-stage-chip',
                  }),
                  h('circle', {
                    cx: 14,
                    cy: 13,
                    r: 4,
                    className: 'pnc-stage-dot',
                  }),
                  h('text', { x: 25, y: 17.5, className: 'pnc-stage-text' },
                    row.label,
                  ),
                ),
              )
            }),
            layout.headers.map(header => !(simpleTree && header.kind==='direct') && h('g', {
              key: `header-${header.key}`,
              className: `pnc-branch-header is-${header.kind}`,
              transform: `translate(${header.x} ${header.y})`,
            },
              h('rect', {
                width: header.width,
                height: header.height,
                rx: 13,
                className: 'pnc-branch-header-bg',
              }),
              h('text', {
                x: header.width / 2,
                y: 17.5,
                textAnchor: 'middle',
                className: 'pnc-branch-header-text',
              }, header.label),
            )),
          ),
          h('svg', {
            className: 'pnc-layer pnc-wire-layer',
            width: Math.max(1, stageWidth),
            height: Math.max(1, stageHeight),
            viewBox: `0 0 ${Math.max(1, stageWidth)} ${Math.max(1, stageHeight)}`,
            'aria-hidden': 'true',
          },
            h('defs', null,
              arrowMarker(markerId, 'pnc-arrow-head'),
              arrowMarker(markerActiveId, 'pnc-arrow-head is-active'),
              arrowMarker(markerChangedId, 'pnc-arrow-head is-changed'),
              arrowMarker(markerUpstreamId, 'pnc-arrow-head is-upstream'),
              arrowMarker(markerDownstreamId, 'pnc-arrow-head is-downstream'),
              arrowMarker(treeMarkerId, 'pnc-tree-arrow', 8),
              arrowMarker(treeActiveMarkerId, 'pnc-tree-arrow is-active', 8),
            ),
            hierarchyOrder.map(({ link, index }) => {
              const state = focus.hierarchyStates[index] || { related: false, unrelated: false }
              const kindClass = link.child.kind === 'requirement' ? 'is-ownership' : 'is-containment'
              const marker = state.related ? treeActiveMarkerId : treeMarkerId
              return h('path', {
                key: `tree-${index}`,
                d: link.path,
                markerEnd: `url(#${marker})`,
                className: `pnc-tree-link ${kindClass}${state.related ? ' is-related' : ''}${state.unrelated ? ' is-unrelated' : ''}`,
              })
            }),
            dependencyOrder.map(({ link, index }) => {
              const state = focus.dependencyStates[index] || { relation: '', related: false, unrelated: false }
              const isChanged = changedSet.has(link.source.id) || changedSet.has(link.target.id)
              let marker = markerId
              if (isChanged) marker = markerChangedId
              else if (state.relation === 'upstream') marker = markerUpstreamId
              else if (state.relation === 'downstream') marker = markerDownstreamId
              else if (state.related) marker = markerActiveId
              return h('path', {
                key: `dep-${index}`,
                d: link.path,
                markerEnd: `url(#${marker})`,
                className: `pnc-dependency-link${state.related ? ' is-related' : ''}${state.relation === 'upstream' ? ' is-upstream' : ''}${state.relation === 'downstream' ? ' is-downstream' : ''}${isChanged ? ' is-changed' : ''}${state.unrelated ? ' is-unrelated' : ''}`,
              })
            }),
          ),
          positionedNodes.map(node => {
            const nodeKey = positionKey(node.id)
            const isSelected = focus.active && nodeKey === focus.selectedKey
            const isUpstream = focus.active && !isSelected && focus.upstreamKeys.has(nodeKey)
            const isDownstream = focus.active && !isSelected && focus.downstreamKeys.has(nodeKey)
            const isLineage = focus.active && !isSelected && !isUpstream && !isDownstream
              && focus.lineageKeys.has(nodeKey)
            const isUnrelated = focus.active && !isSelected && !isUpstream && !isDownstream
              && !focus.lineageKeys.has(nodeKey)
            const relationKind = isUpstream && isDownstream
              ? 'related'
              : isUpstream ? 'upstream' : isDownstream ? 'downstream' : ''
            const relationLabel = relationKind === 'related'
              ? '相关'
              : relationKind === 'upstream' ? '上游' : relationKind === 'downstream' ? '下游' : ''
            const isChanged = changedSet.has(node.id)
            const isDragging = node.id === draggingId
            const status = STATUS_LABEL[node.status] ? node.status : 'pending'
            const kind = KIND_LABEL[node.kind] ? node.kind : 'requirement'
            const priority = PRIORITY_LABEL[node.priority] ? node.priority : 'medium'
            const dependencyLabel = layout.nodeMeta.get(nodeKey)?.dependencyLabel || '无前置'
            const plan = node.technical && planning[node.id]
            const risk = plan && (Object.keys(plan.conflicts).length || node.technical.risks.length)
            const batch = plan && (plan.wave ? '第'+plan.wave+'批' : '受阻')
            return h('article', {
              key: nodeKey,
              className: `pnc-node${isSelected ? ' is-selected' : ''}${isUpstream ? ' is-upstream' : ''}${isDownstream ? ' is-downstream' : ''}${isLineage ? ' is-lineage' : ''}${isUnrelated ? ' is-unrelated' : ''}${isChanged ? ' is-changed' : ''}${isDragging ? ' is-dragging' : ''}${busy ? ' is-locked' : ''}`,
              style: {
                left: node.x,
                top: node.y,
              },
              'data-node-id': String(node.id),
              'data-kind': kind,
              'data-status': status,
              'data-priority': priority,
              role: 'button',
              tabIndex: 0,
              'aria-pressed': isSelected ? 'true' : 'false',
              'aria-label': `${KIND_LABEL[kind]}：${node.title || '未命名'}，${STATUS_LABEL[status]}，${PRIORITY_LABEL[priority]}优先级${relationLabel ? `，${relationLabel}` : ''}`,
              title: busy ? '正在更新需求' : '拖动调整位置，点击查看详情',
              onPointerDown: event => handleNodePointerDown(event, node),
              onPointerMove: handleNodePointerMove,
              onPointerUp: handleNodePointerUp,
              onPointerCancel: cancelNodeDrag,
              onKeyDown: event => handleNodeKeyDown(event, node),
            },
              h('span', { className: 'pnc-priority-rail', 'aria-hidden': 'true' }),
              h('span', { className: `pnc-kind-mark is-${kind}`, 'aria-hidden': 'true' }, KIND_MARK[kind]),
              h('span', { className: 'pnc-node-main' },
                h('span', { className: 'pnc-node-heading' },
                  h('span', { className: 'pnc-kind-label' }, node.technical?.foundation?'公共前置':KIND_LABEL[kind]),
                  h('span', { className: 'pnc-node-flags' },
                    relationLabel ? h('span', { className: `pnc-relation-tag is-${relationKind}` }, relationLabel) : null,
                    isChanged ? h('span', { className: 'pnc-change-flag' },
                      h('i', { 'aria-hidden': 'true' }),
                      '已变更',
                    ) : null,
                  ),
                ),
                h('strong', { className: 'pnc-node-title' }, node.title || '未命名需求'),
                kind === 'requirement' && h('span', { className: 'pnc-node-meta' },
                  h('span', { className: `pnc-status is-${status}` }, STATUS_LABEL[status]),
                  h('span', { className: 'pnc-stage-label', title:dependencyLabel, 'data-risk':!!risk },
                    plan ? batch+(risk?' · 协调':plan.parallel.length?' · 并行':'') : dependencyLabel),
                  h('span', { className: `pnc-priority is-${priority}` },
                    `${PRIORITY_LABEL[priority]}优先`,
                  ),
                ),
              ),
            )
          }),
        ),
      ),
      h('div', { className: 'pnc-footer' },
      h('div', { className: 'pnc-controls', 'aria-label': '画布视图控制' },
        h('button', {
          type: 'button',
          className: 'pnc-icon-button',
          title: '缩小',
          'aria-label': '缩小画布',
          onClick: () => zoomAt(view.scale / 1.18, viewport.width / 2, viewport.height / 2),
        }, '−'),
        h('output', { className: 'pnc-zoom-value', 'aria-label': '当前缩放比例' },
          `${Math.round(view.scale * 100)}%`,
        ),
        h('button', {
          type: 'button',
          className: 'pnc-icon-button',
          title: '放大',
          'aria-label': '放大画布',
          onClick: () => zoomAt(view.scale * 1.18, viewport.width / 2, viewport.height / 2),
        }, '+'),
        h('span', { className: 'pnc-control-divider', 'aria-hidden': 'true' }),
        h('button', {
          type: 'button',
          className: 'pnc-fit-button',
          title: '显示全部节点',
          onClick: () => {
            userAdjustedView.current = false
            fitView()
          },
        },
          h('svg', { width: 15, height: 15, viewBox: '0 0 16 16', 'aria-hidden': 'true' },
            h('path', {
              d: 'M2 6V2h4M10 2h4v4M14 10v4h-4M6 14H2v-4',
              fill: 'none',
              stroke: 'currentColor',
              strokeWidth: 1.5,
              strokeLinecap: 'round',
              strokeLinejoin: 'round',
            }),
          ),
          '适应视图',
        ),
      ),
      h('div', { className: 'pnc-legend', 'aria-label': '画布图例' },
        h('span', { className: 'pnc-legend-item', title: '实线箭头由父级指向下级' },
          h('i', { className: 'pnc-legend-line is-tree', 'aria-hidden': 'true' }),
          '层级归属',
        ),
        h('span', { className: 'pnc-legend-item', title: '虚线箭头由前置需求指向后续需求' },
          h('i', { className: 'pnc-legend-line is-dependency', 'aria-hidden': 'true' }),
          '依赖 · 前置→后续',
        ),
        focus.active && focus.upstreamKeys.size ? h('span', { className: 'pnc-legend-item' },
          h('i', { className: 'pnc-legend-swatch is-upstream', 'aria-hidden': 'true' }),
          '上游',
        ) : null,
        focus.active && focus.downstreamKeys.size ? h('span', { className: 'pnc-legend-item' },
          h('i', { className: 'pnc-legend-swatch is-downstream', 'aria-hidden': 'true' }),
          '下游',
        ) : null,
        hasChangedNodes ? h('span', { className: 'pnc-legend-item' },
          h('i', { className: 'pnc-legend-swatch is-changed', 'aria-hidden': 'true' }),
          '已变更',
        ) : null,
      ),
      h('div', { className: 'pnc-canvas-tip', 'aria-hidden': 'true' },
        '拖动空白平移 · 滚轮缩放',
      )),
      busy ? h('div', { className: 'pnc-busy-pill', role: 'status' },
        h('i', { 'aria-hidden': 'true' }),
        '正在更新需求图…',
      ) : null,
    )
  }
}
