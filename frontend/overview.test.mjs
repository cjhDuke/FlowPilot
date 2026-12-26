import test from 'node:test'
import assert from 'node:assert'
import fs from 'node:fs/promises'
import path from 'node:path'
import { build } from 'esbuild'

test('Overview component compiles and calls required API endpoints', async () => {
  const overviewFile = path.resolve('frontend/workbench/overview.jsx')
  const content = await fs.readFile(overviewFile, 'utf8')

  assert.ok(content.includes('export function Overview'), 'Exports Overview component')
  assert.ok(!content.includes('<select'), 'Does not use native select')
  assert.ok(content.includes('/overview'), 'Calls /overview')
  assert.ok(content.includes('schedulerData.max_concurrency'), 'Reads scheduler config from overview data')
  assert.ok(content.includes('?? 5'), 'Defaults concurrency to 5 when overview data is unavailable')
  assert.ok(content.includes('全局并发上限'), 'Shows the scheduler concurrency status')
  assert.ok(content.includes('/cancel'), 'Calls cancel endpoint')
  assert.ok(content.includes('/resolve'), 'Calls resolve endpoint')
  assert.ok(content.includes('/handoff'), 'Calls handoff endpoint')
  assert.ok(content.includes('cancel_uncertain'), 'Handles cancel_uncertain risk notice')

  // Verify esbuild compilation
  const res = await build({
    entryPoints: [overviewFile],
    bundle: true,
    write: false,
    format: 'esm',
    platform: 'browser',
    external: ['/vendor/glisse.js', '/controls.js', '/sheet-motion.js'],
    loader: { '.jsx': 'jsx' },
  })
  assert.ok(res.outputFiles.length > 0, 'Compiles successfully with esbuild')
})
