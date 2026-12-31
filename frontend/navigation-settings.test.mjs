import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { join } from 'node:path'

const frontend = join(import.meta.dirname, 'dist')

test('左侧导航和页面逻辑不再包含首页、流程图与对话历史', async () => {
  const shell = await readFile(join(frontend, 'shell.js'), 'utf8')
  assert.doesNotMatch(shell, /label:\s*'首页'/)
  assert.doesNotMatch(shell, /label:\s*'流程图'/)
  assert.doesNotMatch(shell, /label:\s*'对话历史'/)
  assert.doesNotMatch(shell, /page\s*===\s*[013]\b/)
  assert.doesNotMatch(shell, /go\([01]\)/)
  assert.doesNotMatch(shell, /createHomeCode|HomeCodeThread|<Workspace|h\(Workspace/)
})

test('设置弹窗分为内置模型与密钥和高级设置', async () => {
  const settings = await readFile(join(frontend, 'app-settings.js'), 'utf8')
  assert.match(settings, /title:\s*'设置'/)
  assert.match(settings, /label:\s*'内置模型与密钥'/)
  assert.match(settings, /label:\s*'高级设置'/)
  assert.match(settings, /SegmentedControl/)
  assert.match(settings, /\/scheduler\/config/)
  assert.match(settings, /全局调度并发上限/)
  assert.doesNotMatch(settings, /\/main-agent-rules\/settings/)
  assert.doesNotMatch(settings, /子任务执行并发/)
  assert.doesNotMatch(settings, /未完成子任务上限/)
  assert.doesNotMatch(settings, /通用与专业模式|专业模式|首页文档处理模式|代码任务默认执行引擎/)
})

test('模型名称默认折叠为摘要，避免撑高设置弹窗', async () => {
  const modelSettings = await readFile(join(frontend, 'model-settings.js'), 'utf8')
  const css = await readFile(join(frontend, 'shell.css'), 'utf8')
  assert.match(modelSettings, /useState\(false\)/)
  assert.match(modelSettings, /model-multi-summary/)
  assert.match(modelSettings, /'aria-expanded':modelListOpen/)
  assert.match(modelSettings, /modelListOpen && h\('div',\{className:'model-multi-body'/)
  assert.match(css, /\.model-multi-summary\s*\{[^}]*text-overflow:\s*ellipsis/)
})

test('GitHub 登录入口交换状态灯与钥匙顺序，并在移动端保留钥匙图标', async () => {
  const shell = await readFile(join(frontend, 'shell.js'), 'utf8')
  const css = await readFile(join(frontend, 'shell.css'), 'utf8')
  assert.match(shell, /const accountLabel = mobile \? null : h\('span',\{className:'fp-key-label fp-account-label'\},[\s\S]*?accountDot,[\s\S]*?className:'fp-account-key'[\s\S]*?icon\('key'\)[\s\S]*?className:'fp-account-text'/)
  assert.match(shell, /\.\.\.\(mobile \? \{icon:icon\('key'\)\} : \{\}\)/)
  assert.match(css, /\.main-nav \.fp-account-key\{[^}]*display:inline-flex/)
  assert.doesNotMatch(css, /\.main-nav \.fp-account\.connected svg/)
  assert.doesNotMatch(css, /\.main-nav \.fp-account\.is-online svg/)
})

test('设置弹窗统一为单一滚动容器并避免模型列表截断滚轮', async () => {
  const css = await readFile(join(frontend, 'shell.css'), 'utf8')
  assert.match(css, /\.unified-settings-dialog \.lg-modal-body\s*\{[^}]*padding-inline:\s*24px/)
  const listRule = css.match(/\.model-multi-list\s*\{[^}]*\}/)?.[0] || ''
  assert.doesNotMatch(listRule, /max-height|overflow-y|overscroll-behavior/)
  assert.match(css, /\.model-settings-footer-actions\s*\{[^}]*margin:12px -24px 0/)
})
