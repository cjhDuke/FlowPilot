import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'

const review = fileURLToPath(new URL('./workbench/review.jsx', import.meta.url))
const changes = fileURLToPath(new URL('./workbench/changes.jsx', import.meta.url))
const source = await readFile(review, 'utf8')
const changesSource = await readFile(changes, 'utf8')

test('S3 审阅界面可编译并调用检查、人工记录与退回接口', async () => {
  const result = await build({
    entryPoints: [changes],
    bundle: true,
    write: false,
    format: 'esm',
    external: ['/vendor/glisse.js', '/controls.js', '/sheet-motion.js'],
    logLevel: 'silent',
  })
  assert.ok(result.outputFiles[0].text.length > 1000)
  for (const route of ['/checks', '/preview', '/runs', '/manual', '/revise'])
    assert.ok(source.includes(route), `缺少接口 ${route}`)
  for (const status of ['passed', 'failed', 'skipped'])
    assert.ok(source.includes(`'${status}'`) || source.includes(`"${status}"`))
  assert.match(source, /crypto\.randomUUID\(\)/)
  assert.match(source, /confirmation: preview\.confirmation/)
  assert.match(source, /feedback: text/)
  assert.match(changesSource, /approval,/)
  assert.match(changesSource, /<Review task=/)
})

test('审阅显示需求、证据、基准差异、风险、脱敏与执行前确认', () => {
  for (const label of [
    '需求：',
    '证据历史',
    '风险：',
    '失败原因：',
    '基准版本：',
    '候选版本：',
    '程序绝对路径：',
    '参数（按顺序）：',
    '执行前预览确认',
    '确认并运行此检查',
    '跳过此项',
  ])
    assert.ok(source.includes(label), `缺少界面内容 ${label}`)
  assert.match(source, /redact\(/)
  assert.match(source, /eligible/)
  assert.match(source, /acceptConfirm\?\.approval === data\?\.approval/)
  assert.match(source, /approval: data\.approval/)
  assert.match(source, /item\.status === 'running'/)
  assert.match(source, /setTimeout\(poll, 1200\)/)
  assert.match(source, /if \(current\?\.running\)/)
  assert.match(changesSource, /reviewable=\{reviewable\}/)
  assert.match(changesSource, /!selected \|\| !reviewable/)
  assert.doesNotMatch(source, /需清单 eligible/)
  assert.doesNotMatch(source, /import ['"].*review\.css/)
})

test('接受操作绑定双击时的审批凭据，退回后重置新草稿授权', () => {
  assert.match(source, /if \(!acceptConfirm \|\| acceptConfirm\.approval !== data\.approval\)/)
  assert.match(source, /setAcceptConfirm\(null\)/)
  assert.match(changesSource, /setAgentConfirmed\(false\)/)
  assert.match(changesSource, /task\.feedback/)
  assert.match(changesSource, /确认并开始修改/)
  assert.match(changesSource, /核对候选快照/)
})
