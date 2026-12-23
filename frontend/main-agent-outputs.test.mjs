import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {
  appendOutputText,
  outputPageUrl,
  outputReference,
} from './dist/main-agents.js'


test('日志摘要从消息元数据或事件数据中识别原文引用', () => {
  const reference = {id: 'out-1', has_raw: true, chars: 4200}
  assert.equal(outputReference({metadata: {output: reference}}), reference)
  assert.equal(outputReference({data: {output: reference}}), reference)
  assert.equal(outputReference({output: reference}), reference)
  assert.equal(outputReference({metadata: {output: {id: 'off', has_raw: false}}}), null)
  assert.equal(outputReference({metadata: {}}), null)
})


test('原文分页地址编码会话与输出标识并保持偏移量', () => {
  assert.equal(
    outputPageUrl('agent/a', {id: 'out?1'}, 800, 12000),
    '/main-agents/agent%2Fa/outputs/out%3F1?offset=800&limit=12000',
  )
  assert.equal(outputPageUrl('a', {id: 'o'}, -2, 0), '/main-agents/a/outputs/o?offset=0&limit=20000')
})


test('原文分页按后端 next_offset 顺序拼接且不重复摘要', () => {
  const first = {text: '第一页\n', next_offset: 4, has_more: true}
  const second = {text: '第二页', next_offset: 7, has_more: false}
  assert.equal(appendOutputText('', first), '第一页\n')
  assert.equal(appendOutputText('第一页\n', second), '第一页\n第二页')
})


test('日志组件只在用户展开后请求原文，并在展开区域分页显示', () => {
  const source = readFileSync(new URL('./dist/main-agents.js', import.meta.url), 'utf8')
  const outputText = source.slice(
    source.indexOf('function OutputText('),
    source.indexOf('function TimelineEventLog('),
  )
  assert.match(outputText, /if \(next && !content && !busy\) load\(false\)/)
  assert.match(outputText, /onClick: toggle/)
  assert.match(outputText, /open && h\('div', \{className: 'ma-output-raw'\}/)
  assert.match(outputText, /onClick: \(\) => load\(true\)/)
  assert.match(outputText, /outputPageUrl\(selectedId, reference, offset, 20000\)/)
  assert.match(source, /function TimelineEventLog[\s\S]*h\(OutputText, \{item: event/)
  assert.match(source, /function ToolEventMessage[\s\S]*h\(OutputText, \{item: message/)
})
