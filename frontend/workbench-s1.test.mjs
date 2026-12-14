import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFile, readdir } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'

const app = fileURLToPath(new URL('./workbench/app.jsx', import.meta.url))
const feature = fileURLToPath(new URL('./workbench/workbench-s1.jsx', import.meta.url))

test('S1 组件可编译，API 仅由独立工作台组件持有', async () => {
  const result = await build({
    entryPoints: [app],
    bundle: true,
    write: false,
    format: 'esm',
    external: ['/vendor/glisse.js', '/sky.js', '/press.js', '/motion.css', '/controls.js'],
    logLevel: 'silent',
  })
  assert.ok(result.outputFiles[0].text.length > 1000)
  const home = await readFile(app, 'utf8'),
    s1 = (await readFile(feature, 'utf8')).replace(/\s/g, '')
  assert.match(home, /location\.hash = 'local'/)
  assert.match(home, /hash === '#local'/)
  assert.doesNotMatch(home, /fetch\(|\/api\/workbench/)
  for (const route of ['/session', '/repositories', '/tools/codex', '/tools/aliyun', '/tasks/preview', '/attempts'])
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

test('工作台展示完整确认正文、工具能力字段，并阻止未 ready 外发', async () => {
  const s1 = (await readFile(feature, 'utf8')).replace(/\s/g, '')
  for (const field of ['version', 'launch', 'auth', 'isolation', 'ready', 'reason'])
    assert.match(s1, new RegExp(`tool\\.${field}`))
  assert.match(s1, /{preview\.prompt}/)
  assert.match(s1, /disabled=\{!confirmed\|\|!preview\.ready\|\|busy\}/)
  assert.match(s1, /!acceptance\.trim\(\)/)
  assert.match(s1, /tool:selectedTool/)
  assert.match(s1, /ranges:Object\.fromEntries/)
  assert.match(s1, /aria-label=\{'行号'\+f\}/)
  assert.match(s1, /preview\.ready/)
  assert.match(s1, /preview\.reason/)
  assert.match(s1, /preview\.tool!=='codex'/)
  assert.match(s1, /codex_aliyun/)
  assert.match(s1, /a\.usage\?/)
  assert.match(s1, /task_id:taskId/)
  assert.match(s1, /JSON\.stringify\(request\)===JSON\.stringify\(retrySnapshot\)/)
  assert.match(s1, /if\(!ownNavigation\)\{setPreview\(null\)setConfirmed\(false\)\}/)
  assert.match(s1, /setRetrySnapshot\(null\)/)
  assert.match(s1, /setTimeout\(fetchTask,2000\)/)
})

test('S0 演示交互与文档工作流入口原样保留，S1 可通过 hash 重开', async () => {
  const home = await readFile(app, 'utf8'),
    html = await readFile(new URL('./workbench/index.html', import.meta.url), 'utf8')
  for (const phrase of ['按项目记住运行历史的筛选条件', '修复窄屏下报告标题溢出', '模拟接受变更', '退回修正'])
    assert.ok(home.includes(phrase), `演示内容缺失：${phrase}`)
  assert.match(home, /hash\.startsWith\('#wt:'\)/)
  assert.match(html, /href="\/" class="report-link"/)
  assert.match(html, /connect-src 'self'/)
})

