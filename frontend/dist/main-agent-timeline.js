function mergeRows(current = [], incoming, edits) {
  if (!incoming?.length && !edits?.length) return current
  const rows = new Map(current.map(row => [row.id, row]))
  for (const row of incoming || []) rows.set(row.id, row)
  for (const row of edits || []) if (rows.has(row.id)) rows.set(row.id, row)
  return [...rows.values()].sort((a, b) => a.rowid - b.rowid)
}

export function mergeTimeline(previous = {}, delta) {
  const {messages, events, edits, tasks, task_states, context_packet, more, ...status} = delta
  const packet = context_packet ? {...previous.context_packet, ...context_packet} : previous.context_packet || {}
  const nextPacket = (tasks || task_states || context_packet)
    ? {
        ...packet,
        ...(tasks ? {tasks} : {}),
        ...(task_states ? {task_states} : {}),
      }
    : previous.context_packet || packet
  return {
    ...previous, ...status,
    context_packet: nextPacket,
    messages: mergeRows(previous.messages, messages, edits),
    events: mergeRows(previous.events, events),
  }
}

export async function fetchTimelinePages(previous = {}, requestPage, onPage = () => {}) {
  let timeline = previous || {}
  let cursor = timeline.cursor || ''
  let canResetCursor = true
  let replaceOnSuccess = false

  while (true) {
    try {
      const data = await requestPage(cursor)
      if (!data) return timeline
      timeline = mergeTimeline(replaceOnSuccess ? {} : timeline, data)
      replaceOnSuccess = false
      onPage(timeline)
      if (!data.more) return timeline
      const nextCursor = timeline.cursor || ''
      if (!nextCursor || nextCursor === cursor) return timeline
      cursor = nextCursor
    } catch (problem) {
      if (!cursor || !canResetCursor) throw problem
      canResetCursor = false
      replaceOnSuccess = true
      cursor = ''
      timeline = {...timeline, cursor: ''}
      onPage(timeline)
    }
  }
}

// Keep measured space for offscreen replies, including variable-height markdown.
export function createVirtualRow(React) {
  const {createElement: h, useRef, useState, useLayoutEffect} = React
  return function VirtualRow({item, render}) {
    const node = useRef(null)
    const height = useRef(100)
    const [visible, setVisible] = useState(false)
    useLayoutEffect(() => {
      const el = node.current
      const observer = new IntersectionObserver(([entry]) => {
        if (!entry.isIntersecting && el.firstChild) height.current = el.offsetHeight
        setVisible(entry.isIntersecting)
      }, {root: el.closest('.ma-messages'), rootMargin:'800px 0px'})
      observer.observe(el)
      return () => observer.disconnect()
    }, [])
    return h('div', {ref:node, style:{flex:'none', minWidth:0,
      height:visible ? undefined : height.current}}, visible && render(item))
  }
}
