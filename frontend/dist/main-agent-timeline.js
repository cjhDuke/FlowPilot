function mergeRows(current = [], incoming, edits) {
  if (!incoming?.length && !edits?.length) return current
  const rows = new Map(current.map(row => [row.id, row]))
  for (const row of incoming || []) rows.set(row.id, row)
  for (const row of edits || []) if (rows.has(row.id)) rows.set(row.id, row)
  return [...rows.values()].sort((a, b) => a.rowid - b.rowid)
}

export function mergeTimeline(previous = {}, delta) {
  const {messages, events, edits, tasks, context_packet, more, ...status} = delta
  const packet = context_packet ? {...previous.context_packet, ...context_packet} : previous.context_packet || {}
  return {
    ...previous, ...status,
    context_packet: tasks ? {...packet, tasks} : packet,
    messages: mergeRows(previous.messages, messages, edits),
    events: mergeRows(previous.events, events),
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
