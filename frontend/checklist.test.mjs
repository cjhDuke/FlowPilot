import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'

const component = fileURLToPath(new URL('./workbench/checklist.jsx', import.meta.url))
const css = fileURLToPath(new URL('./workbench/checklist.css', import.meta.url))

test('项目清单组件可编译并复用 Glisse Choice', async () => {
  const result = await build({ entryPoints: [component], bundle: true, write: false, format: 'esm', external: ['/vendor/glisse.js', '/controls.js', '/sheet-motion.js'], logLevel: 'silent' })
  assert.ok(result.outputFiles[0].text.includes('Checklist'))
  const source = await readFile(component, 'utf8')
  assert.match(source, /export function Checklist\(\{ repoId, token, call, onSaved \}\)/)
  assert.match(source, /createGlisse/)
  assert.match(source, /createControls/)
  assert.match(source, /<Choice/)
  assert.doesNotMatch(source, /<select\b|checklist\.css/)
})

test('清单遵守保存接口、字段限制及切换和冲突处理', async () => {
  const source = await readFile(component, 'utf8')
  assert.match(source, /\/repositories\/[' ]?\s*\+ encodeURIComponent\(repoId\) \+ [' ]\/checks/)
  assert.match(source, /method: 'PUT', body: JSON\.stringify\(\{ revision, items \}\)/)
  assert.match(source, /409\|冲突/)
  assert.match(source, /epoch\.current/)
  assert.match(source, /items\.length <= 20/)
  assert.match(source, /timeout >= 1 &&\s+x\.timeout <= 600/)
  assert.match(source, /保存仅更新检查配置，不会执行检查/)
  const styles = await readFile(css, 'utf8')
  assert.match(styles, /\.fp-checklist/)
})
