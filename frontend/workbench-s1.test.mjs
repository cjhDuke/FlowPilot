import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFile, readdir } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'

const app = fileURLToPath(new URL('./workbench/app.jsx', import.meta.url))
const feature = fileURLToPath(new URL('./workbench/workbench-s1.jsx', import.meta.url))

test('工作台组件可编译，API 仅由独立工作台组件持有', async () => {
  const result = await build({
    entryPoints: [app],
    bundle: true,
    write: false,
    format: 'esm',
    external: ['/vendor/glisse.js', '/sky.js', '/press.js', '/motion.css', '/controls.js', '/kanban.js', '/model-profiles.js', '/sheet-motion.js'],
    logLevel: 'silent',
  })
  assert.ok(result.outputFiles[0].text.length > 1000)
  const home = await readFile(app, 'utf8'),
    s1 = (await readFile(feature, 'utf8')).replace(/\s/g, '')
  assert.doesNotMatch(home, /fetch\(|\/api\/workbench/)
  for (const route of ['/session', '/repositories', '/repositories/pick', '/tools/codex', '/tools/aliyun', '/tasks/preview', '/attempts'])
    assert.ok(s1.includes(route), `缺少接口 ${route}`)
  assert.match(s1, /X-Workbench-Token/)
  assert.match(s1, /request_id:crypto\.randomUUID\(\)/)
  assert.match(s1, /confirmed:true,allow_external:true/)
  assert.match(s1, /import\{createControls\}from'\/controls\.js'/)
  for (const label of ['当前仓库', '执行工具']) assert.ok(s1.includes(`<Choicearia-label="${label}"`))
  assert.match(s1, /items=\{repos\.map/)
  assert.match(s1, /onValueChange=\{\(value\)/)
})

test('工作台所有页面复用 Choice，禁止回退到原生选择框', async () => {
  const dir = new URL('./workbench/', import.meta.url)
  for (const name of await readdir(dir, {recursive:true})) {
    if (!/\.(?:html|[jt]sx?|mjs)$/.test(name)) continue
    const source = await readFile(new URL(name.replaceAll('\\','/'), dir), 'utf8')
    assert.doesNotMatch(source, /<select\b|(?:createElement|\bh)\(\s*['"]select['"]/i, name)
  }
})

test('工作台展示完整确认正文、工具能力与未 ready 保护，并打通 S1 到 S2', async () => {
  const s1 = (await readFile(feature, 'utf8')).replace(/\s/g, '')
  assert.match(s1, /{preview\.prompt}/)
  assert.match(s1, /disabled=\{!confirmed\|\|!preview\.ready\|\|busy\}/)
  assert.match(s1, /tool:selectedTool/)
  assert.match(s1, /ranges:Object\.fromEntries/)
  assert.match(s1, /preview\.ready/)
  assert.match(s1, /codex_aliyun/)
  assert.match(s1, /task_id:taskId/)
  assert.match(s1, /JSON\.stringify\(request\)===JSON\.stringify\(retrySnapshot\)/)
  assert.match(s1, /setTimeout\(fetchTask,2000\)/)
  assert.match(s1, /按此分析去修改代码/)
})

test('默认进入真实工作台并保留文档工作流入口及 CSP', async () => {
  const home = await readFile(app, 'utf8'),
    html = await readFile(new URL('./workbench/index.html', import.meta.url), 'utf8')
  assert.match(home, /hash\.startsWith\('#wt:'\)/)
  assert.match(home, /#demo/)
  assert.match(html, /href="\/" class="report-link"/)
  assert.match(html, /connect-src 'self'/)
})
