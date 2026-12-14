import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'

const component = fileURLToPath(new URL('./workbench/changes.jsx', import.meta.url))
const source = await readFile(component, 'utf8')

test('S2 changes 页面可编译并使用约定 props 与本地 API', async () => {
  const result = await build({entryPoints:[component],bundle:true,write:false,format:'esm',external:['/vendor/glisse.js','/controls.js'],logLevel:'silent'})
  assert.ok(result.outputFiles[0].text.length > 1000)
  for (const prop of ['token','repoId','call']) assert.match(source,new RegExp(`export function Changes\\(\\{[^}]*${prop}`))
  for (const route of ['/changes','/changes/preview','/diff']) assert.ok(source.includes(route),`缺少路由 ${route}`)
  for (const action of ['attempts','accept','keep','discard','cancel']) assert.ok(source.includes(`'${action}'`),`缺少操作 ${action}`)
  assert.match(source,/repository_id: repoId/)
  assert.match(source,/request_id: crypto\.randomUUID\(\)/)
  assert.match(source,/confirmed: true/)
})

test('精简审阅页保留二次确认、技术详情折叠与状态流转', () => {
  for (const kind of ['add','modify','delete','rename']) assert.ok(source.includes(kind))
  assert.match(source,/confirm !== action/)
  assert.match(source,/task\.status === 'produced'/)
  assert.match(source,/task\.status === 'draft'/)
  assert.match(source,/task\.root/)
  assert.match(source,/task\.branch/)
  assert.match(source,/task\.candidate/)
  assert.match(source,/task\.delivered/)
  assert.match(source,/不会带入任务/)
  assert.match(source,/差异未能读取/)
  assert.match(source,/clearTimeout\(pollTimer\.current\)/)
})

test('代码修改默认支持文件选择、单次受限行区间与外发确认', () => {
  assert.match(source,/data\.agent/)
  assert.match(source,/allow_external: true/)
  assert.match(source,/agentConfirmed/)
  assert.match(source,/task\.agent\?\.messages/)
  assert.match(source,/task\.usage/)
  assert.match(source,/只替换选中行/)
})
