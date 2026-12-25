let canvasSequence = 0

const NODE_WIDTH = 224
const NODE_HEIGHT = 104
const NODE_GAP_X = 34
const STAGE_GAP_Y = 176
const STAGE_CHIP_X = 26
const STAGE_CHIP_WIDTH = 102
const STAGE_CHIP_PARALLEL_WIDTH = 158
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

function normalizeNodes(nodes) {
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

function createAutoLayout(nodes) {
  const byId = new Map(nodes.map(node => [node.id, node]))
  const depthMemo = new Map()
  const visiting = new Set()

  function depthOf(node) {
    if (depthMemo.has(node.id)) return depthMemo.get(node.id)
    if (visiting.has(node.id)) return 0
    visiting.add(node.id)
    let depth = 0
    if (node.parentId !== '' && node.parentId !== undefined && node.parentId !== null) {
      const parent = byId.get(node.parentId)
      if (parent && parent.id !== node.id) depth = depthOf(parent) + 1
    }
    visiting.delete(node.id)
    depthMemo.set(node.id, depth)
    return depth
  }

  const enriched = nodes.map(node => {
    const stageNumber = Number(node.stage)
    return {
      node,
      stage: node.kind !== 'requirement' ? depthOf(node) - nodes.length
        : Number.isFinite(stageNumber) && stageNumber > 0
        ? Math.round(stageNumber)
        : depthOf(node) + 1,
    }
  })

  const stages = [...new Set(enriched.map(item => item.stage))].sort((left, right) => left - right)
  const stageIndex = new Map(stages.map((stage, index) => [stage, index]))
  const groups = new Map(stages.map(stage => [stage, []]))

  for (const item of enriched) groups.get(item.stage).push(item.node)

  const maxCount = Math.max(1, ...stages.map(stage => groups.get(stage).length))
  const width = Math.max(780, maxCount * NODE_WIDTH + Math.max(0, maxCount - 1) * NODE_GAP_X)
  const autoPositions = new Map()
  const rows = []

  stages.forEach((stage, rowIndex) => {
    const group = groups.get(stage)
    const rowWidth = group.length * NODE_WIDTH + Math.max(0, group.length - 1) * NODE_GAP_X
    const offsetX = (width - rowWidth) / 2
    group.forEach((node, index) => {
      autoPositions.set(positionKey(node.id), {
        x: offsetX + index * (NODE_WIDTH + NODE_GAP_X),
        y: rowIndex * STAGE_GAP_Y,
      })
    })
    const count = group.filter(n => n.kind === 'requirement' && !['excluded','deferred'].includes(n.status)).length
    rows.push({
      stage,
      label: stage > 0 ? `阶段 ${stage}` : group[0].kind === 'goal' ? '项目目标' : '功能模块',
      y: rowIndex * STAGE_GAP_Y,
      count,
      parallel: count > 1,
      ids: group.map(node => node.id),
    })
  })

  return { autoPositions, rows, width, stages, stageIndex }
}

function pointOnBox(from, to, width, height) {
  const fromX = from.x + width / 2
  const fromY = from.y + height / 2
  const toX = to.x + width / 2
  const toY = to.y + height / 2
  const dx = toX - fromX
  const dy = toY - fromY

  if (Math.abs(dx) > Math.abs(dy) * 1.15) {
    const direction = dx >= 0 ? 1 : -1
    return {
      x: from.x + (direction > 0 ? width : 0),
      y: fromY,
      side: direction > 0 ? 'right' : 'left',
    }
  }

  const direction = dy >= 0 ? 1 : -1
  return {
    x: fromX,
    y: from.y + (direction > 0 ? height : 0),
    side: direction > 0 ? 'bottom' : 'top',
  }
}

function dependencyPath(source, target) {
  const start = pointOnBox(source, target, NODE_WIDTH, NODE_HEIGHT)
  const end = pointOnBox(target, source, NODE_WIDTH, NODE_HEIGHT)
  const horizontal = start.side === 'left' || start.side === 'right'
  const distanceX = Math.abs(end.x - start.x)
  const distanceY = Math.abs(end.y - start.y)

  if (horizontal) {
    const bend = Math.max(44, distanceX * 0.45)
    const direction = start.side === 'right' ? 1 : -1
    return `M ${start.x} ${start.y} C ${start.x + bend * direction} ${start.y}, ${end.x - bend * direction} ${end.y}, ${end.x} ${end.y}`
  }

  const bend = Math.max(40, distanceY * 0.45)
  const direction = start.side === 'bottom' ? 1 : -1
  return `M ${start.x} ${start.y} C ${start.x} ${start.y + bend * direction}, ${end.x} ${end.y - bend * direction}, ${end.x} ${end.y}`
}

function hierarchyPath(parent, child) {
  const startX = parent.x + NODE_WIDTH / 2
  const startY = parent.y + NODE_HEIGHT
  const endX = child.x + NODE_WIDTH / 2
  const endY = child.y
  const verticalDistance = endY - startY
  const bend = clamp(Math.abs(verticalDistance) * 0.48, 26, 86)
  return `M ${startX} ${startY} C ${startX} ${startY + bend}, ${endX} ${endY - bend}, ${endX} ${endY}`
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
    const nodeMap = useMemo(
      () => new Map(normalizedNodes.map(node => [node.id, node])),
      [normalizedNodes],
    )

    const positionedNodes = useMemo(() => normalizedNodes.map(node => {
      const key = positionKey(node.id)
      const local = localPositions[key]
      const hasNodePosition = finiteNumber(node.x) && finiteNumber(node.y)
      const configured = hasNodePosition ? { x: node.x, y: node.y } : layout.autoPositions.get(key)
      return {
        ...node,
        ...(local ? { x: local.x, y: local.y } : configured),
      }
    }), [layout, localPositions, normalizedNodes])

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
          const changedExternally = node.x !== local.baseX || node.y !== local.baseY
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

    const hierarchyLinks = useMemo(() => {
      const links = []
      for (const node of positionedNodes) {
        if (node.parentId === '' || node.parentId === undefined || node.parentId === null) continue
        if (node.parentId === node.id) continue
        const parent = positionedMap.get(node.parentId)
        if (parent) links.push({ parent, child: node, path: hierarchyPath(parent, node) })
      }
      return links
    }, [positionedMap, positionedNodes])

    const dependencyLinks = useMemo(() => {
      const links = []
      const seen = new Set()
      for (const node of positionedNodes) {
        for (const dependencyId of node.dependsOn) {
          if (dependencyId === node.id) continue
          const source = positionedMap.get(dependencyId)
          const target = positionedMap.get(node.id)
          if (!source || !target) continue
          const key = `${positionKey(source.id)}=>${positionKey(target.id)}`
          if (seen.has(key)) continue
          seen.add(key)
          links.push({
            source,
            target,
            path: dependencyPath(source, target),
          })
        }
      }
      return links
    }, [positionedMap, positionedNodes])

    const bounds = useMemo(() => {
      if (!positionedNodes.length) {
        return { minX: 0, minY: 0, maxX: layout.width, maxY: 420, width: layout.width, height: 420 }
      }
      let minX = Infinity
      let minY = Infinity
      let maxX = -Infinity
      let maxY = -Infinity
      for (const node of positionedNodes) {
        minX = Math.min(minX, node.x)
        minY = Math.min(minY, node.y)
        maxX = Math.max(maxX, node.x + NODE_WIDTH)
        maxY = Math.max(maxY, node.y + NODE_HEIGHT)
      }
      minX -= 72
      minY -= 78
      maxX += 72
      maxY += 62
      return { minX, minY, maxX, maxY, width: maxX - minX, height: maxY - minY }
    }, [layout.width, positionedNodes])

    const fitView = useCallback(() => {
      if (!viewport.width || !viewport.height) return
      const horizontalPadding = viewport.width < 640 ? 28 : 64
      const verticalPadding = viewport.height < 480 ? 28 : 58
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
        onMove(drag.id, Math.round(drag.latestX), Math.round(drag.latestY))
      } else {
        onSelect(drag.id)
      }
    }

    const cancelNodeDrag = event => {
      const drag = dragRef.current
      if (!drag || drag.pointerId !== event.pointerId) return
      dragRef.current = null
      setDraggingId('')
      const key = positionKey(drag.id)
      setLocalPositions(current => {
        const next = { ...current }
        if (drag.previousLocal) next[key] = drag.previousLocal
        else delete next[key]
        return next
      })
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
    // Anchor each stage chip to the left edge of its row. Rows are centered in
    // the stage band, so a fixed world x=26 leaves the chip stranded far left of
    // the nodes and clipped by the initial viewport fit on sparse canvases.
    const stageRows = useMemo(() => layout.rows.map(row => {
      let rowLeft = Infinity
      for (const id of row.ids) {
        const node = positionedMap.get(id)
        if (node) rowLeft = Math.min(rowLeft, node.x)
      }
      const chipX = Number.isFinite(rowLeft) ? Math.max(STAGE_CHIP_X, rowLeft) : STAGE_CHIP_X
      return { ...row, chipX }
    }), [layout.rows, positionedMap])
    const stageWidth = Math.max(
      layout.width,
      ...positionedNodes.map(node => node.x + NODE_WIDTH),
      1,
    )
    const stageHeight = Math.max(
      440,
      ...layout.rows.map(row => row.y + NODE_HEIGHT + 68),
    )

    return h('section', {
      className: `pnc-root${panning ? ' is-panning' : ''}${busy ? ' is-busy' : ''}`,
      ref: rootRef,
      'aria-label': '需求全景图画布',
      'aria-busy': busy ? 'true' : 'false',
    },
      h('div', {
        className: 'pnc-viewport',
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
            stageRows.map(row => h('g', { key: `stage-${row.stage}`, className: 'pnc-stage-band' },
              h('rect', {
                x: 0,
                y: row.y - 48,
                width: stageWidth,
                height: NODE_HEIGHT + 88,
                rx: 22,
                className: row.parallel ? 'pnc-stage-bg is-parallel' : 'pnc-stage-bg',
              }),
              h('line', {
                x1: 0,
                x2: stageWidth,
                y1: row.y + NODE_HEIGHT + 29,
                y2: row.y + NODE_HEIGHT + 29,
                className: 'pnc-stage-rule',
              }),
              h('g', { transform: `translate(${row.chipX} ${row.y - 29})` },
                h('rect', {
                  width: row.parallel ? STAGE_CHIP_PARALLEL_WIDTH : STAGE_CHIP_WIDTH,
                  height: 26,
                  rx: 13,
                  className: row.parallel ? 'pnc-stage-chip is-parallel' : 'pnc-stage-chip',
                }),
                h('circle', {
                  cx: 14,
                  cy: 13,
                  r: 4,
                  className: 'pnc-stage-dot',
                }),
                h('text', { x: 25, y: 17.5, className: 'pnc-stage-text' },
                  row.parallel
                    ? `阶段 ${row.stage} · ${row.count} 项可并行`
                    : row.label,
                ),
              ),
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
              h('marker', {
                id: markerId,
                markerWidth: 10,
                markerHeight: 10,
                refX: 8,
                refY: 5,
                orient: 'auto',
                markerUnits: 'userSpaceOnUse',
              }, h('path', { d: 'M 1 1 L 9 5 L 1 9 Z', className: 'pnc-arrow-head' })),
              h('marker', {
                id: markerActiveId,
                markerWidth: 10,
                markerHeight: 10,
                refX: 8,
                refY: 5,
                orient: 'auto',
                markerUnits: 'userSpaceOnUse',
              }, h('path', { d: 'M 1 1 L 9 5 L 1 9 Z', className: 'pnc-arrow-head is-active' })),
              h('marker', {
                id: markerChangedId,
                markerWidth: 10,
                markerHeight: 10,
                refX: 8,
                refY: 5,
                orient: 'auto',
                markerUnits: 'userSpaceOnUse',
              }, h('path', { d: 'M 1 1 L 9 5 L 1 9 Z', className: 'pnc-arrow-head is-changed' })),
            ),
            hierarchyLinks.map((link, index) => {
              const selected = link.child.id === selectedId || link.parent.id === selectedId
              return h('path', {
                key: `tree-${index}`,
                d: link.path,
                className: `pnc-tree-link${selected ? ' is-related' : ''}`,
              })
            }),
            dependencyLinks.map((link, index) => {
              const active = link.source.id === selectedId || link.target.id === selectedId
              const isChanged = changedSet.has(link.source.id) || changedSet.has(link.target.id)
              const marker = isChanged ? markerChangedId : active ? markerActiveId : markerId
              return h('path', {
                key: `dep-${index}`,
                d: link.path,
                markerEnd: `url(#${marker})`,
                className: `pnc-dependency-link${active ? ' is-related' : ''}${isChanged ? ' is-changed' : ''}`,
              })
            }),
          ),
          positionedNodes.map(node => {
            const isSelected = node.id === selectedId
            const isChanged = changedSet.has(node.id)
            const isDragging = node.id === draggingId
            const status = STATUS_LABEL[node.status] ? node.status : 'pending'
            const kind = KIND_LABEL[node.kind] ? node.kind : 'requirement'
            const priority = PRIORITY_LABEL[node.priority] ? node.priority : 'medium'
            return h('article', {
              key: positionKey(node.id),
              className: `pnc-node${isSelected ? ' is-selected' : ''}${isChanged ? ' is-changed' : ''}${isDragging ? ' is-dragging' : ''}${busy ? ' is-locked' : ''}`,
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
              'aria-label': `${KIND_LABEL[kind]}：${node.title || '未命名'}，${STATUS_LABEL[status]}，${PRIORITY_LABEL[priority]}优先级`,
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
                  h('span', { className: 'pnc-kind-label' }, KIND_LABEL[kind]),
                  isChanged ? h('span', { className: 'pnc-change-flag' },
                    h('i', { 'aria-hidden': 'true' }),
                    '已变更',
                  ) : null,
                ),
                h('strong', { className: 'pnc-node-title' }, node.title || '未命名需求'),
                kind === 'requirement' && h('span', { className: 'pnc-node-meta' },
                  h('span', { className: `pnc-status is-${status}` }, STATUS_LABEL[status]),
                  h('span', { className: 'pnc-stage-label' }, `阶段 ${node.stage || 1}`),
                  h('span', { className: `pnc-priority is-${priority}` },
                    `${PRIORITY_LABEL[priority]}优先`,
                  ),
                ),
              ),
            )
          }),
        ),
      ),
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
        h('span', { className: 'pnc-legend-item' },
          h('i', { className: 'pnc-legend-line is-tree', 'aria-hidden': 'true' }),
          '层级',
        ),
        h('span', { className: 'pnc-legend-item' },
          h('i', { className: 'pnc-legend-line is-dependency', 'aria-hidden': 'true' }),
          '依赖',
        ),
        h('span', { className: 'pnc-legend-separator', 'aria-hidden': 'true' }),
        h('span', { className: 'pnc-legend-item' },
          h('i', { className: 'pnc-legend-dot is-confirmed', 'aria-hidden': 'true' }),
          '已确认',
        ),
        h('span', { className: 'pnc-legend-item' },
          h('i', { className: 'pnc-legend-dot is-pending', 'aria-hidden': 'true' }),
          '待澄清',
        ),
        h('span', { className: 'pnc-legend-item' },
          h('i', { className: 'pnc-legend-dot is-deferred', 'aria-hidden': 'true' }),
          '暂缓',
        ),
      ),
      h('div', { className: 'pnc-canvas-tip', 'aria-hidden': 'true' },
        '拖动节点排布 · 拖动空白平移 · 滚轮缩放',
      ),
      busy ? h('div', { className: 'pnc-busy-pill', role: 'status' },
        h('i', { 'aria-hidden': 'true' }),
        '正在更新需求图…',
      ) : null,
    )
  }
}
