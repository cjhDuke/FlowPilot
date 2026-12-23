export function createAgentReply(React) {
  const h = React.createElement
  // 只生成 React 文本和固定标签，不把模型回复作为 HTML 插入页面。
  function inline(text, bold = true) {
    const parts = bold ? text.split(/(\x60[^\x60]+\x60|\*\*.+?\*\*)/g) : text.split(/(\x60[^\x60]+\x60)/g)
    return parts.map((part, i) => {
      if (i % 2 === 0) return part
      if (part.startsWith('`')) return h('code', {key: i}, part.slice(1, -1))
      return h('strong', {key: i}, inline(part.slice(2, -2), false))
    })
  }

  function cells(line) {
    return line.trim().replace(/^\||(?<!\\)\|$/g, '').split(/(?<!\\)\|/)
      .map(cell => cell.trim().replace(/\\\|/g, '|'))
  }

  return function AgentReply({text}) {
    const lines = text.split(/\r?\n/)
    const blocks = []
    for (let i = 0; i < lines.length;) {
      const key = i
      const line = lines[i++].trim()
      if (!line) continue
      if (line.startsWith('```')) {
        const start = i
        while (i < lines.length && lines[i].trim() !== '```') i++
        blocks.push(h('pre', {key}, lines.slice(start, i).join('\n')))
        i++
        continue
      }
      if (line.includes('|') && lines[i]?.includes('|')) {
        const header = cells(line)
        const rule = cells(lines[i])
        if (header.length === rule.length && rule.every(value => /^:?-+:?$/.test(value))) {
          i++
          const rows = []
          while (i < lines.length && lines[i].includes('|')) {
            const row = cells(lines[i])
            if (row.length !== header.length) break
            rows.push(h('tr', {key: i++}, row.map((cell, j) => h('td', {key: j}, inline(cell)))))
          }
          blocks.push(h('div', {key, className: 'ma-table-scroll', tabIndex: 0},
            h('table', null,
              h('thead', null, h('tr', null, header.map((cell, j) => h('th', {key: j, scope: 'col'}, inline(cell))))),
              h('tbody', null, rows))))
          continue
        }
      }
      const heading = /^(#{1,6})\s+(.+)$/.exec(line)
      if (heading) {
        blocks.push(h('h' + Math.min(heading[1].length + 2, 6), {key}, inline(heading[2])))
      } else if (/^[-*+]\s+/.test(line)) {
        const items = [line]
        while (i < lines.length && /^[-*+]\s+/.test(lines[i].trim())) items.push(lines[i++].trim())
        blocks.push(h('ul', {key}, items.map((item, j) => h('li', {key: j}, inline(item.slice(2))))))
      } else {
        blocks.push(h('div', {key}, inline(line)))
      }
    }
    return h('div', {className: 'ma-message-body ma-report'}, blocks)
  }
}
