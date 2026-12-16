// 记忆冲突检测：同一类别内，两条记忆命中同一「方面」的不同取值，视为互相冲突。
// 例如「报告用 Markdown」与「报告用 Word」同属 preference 且命中报告格式的两个值。

const ASPECTS = [
  ["中文", "英文", "英语"],          // 语言
  ["markdown", "word", "docx", "pdf"], // 报告/文档格式
  ["本地", "在线"],                 // 执行方式
  ["不做风险", "做风险"],            // 是否做风险评审
  ["不做验收", "做验收"],            // 是否做验收设计
]

export function conflictingIds(memories) {
  const ids = new Set()
  const byCategory = {}
  for (const m of memories) {
    ;(byCategory[m.category] ||= []).push(m)
  }
  for (const group of Object.values(byCategory)) {
    if (group.length < 2) continue
    for (const aspect of ASPECTS) {
      const byValue = new Map()
      for (const m of group) {
        const value = aspect.find(v => m.content.toLowerCase().includes(v.toLowerCase()))
        if (value) {
          if (!byValue.has(value)) byValue.set(value, [])
          byValue.get(value).push(m)
        }
      }
      if (byValue.size >= 2) {
        for (const list of byValue.values()) {
          for (const m of list) ids.add(m.id)
        }
      }
    }
  }
  return ids
}
