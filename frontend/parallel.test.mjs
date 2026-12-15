import test from 'node:test'
import assert from 'node:assert'
import fs from 'node:fs/promises'
import path from 'node:path'
import { build } from 'esbuild'

test('Parallel component compiles, reuses Choice, has zero select tags, and covers all API endpoints', async () => {
  const parallelFile = path.resolve('frontend/workbench/parallel.jsx')
  const content = await fs.readFile(parallelFile, 'utf8')

  assert.ok(content.includes('export function Parallel'), 'Exports Parallel component')
  assert.ok(content.includes('Choice'), 'Reuses Choice component from controls.js')
  assert.ok(!content.includes('<select'), 'Zero native select tags used')
  assert.ok(content.includes('/parallel/plans'), 'Covers /parallel/plans')
  assert.ok(content.includes('/approve'), 'Covers approve endpoint')
  assert.ok(content.includes('/start'), 'Covers start endpoint')
  assert.ok(content.includes('/integrate'), 'Covers integrate endpoint')
  assert.ok(content.includes('/rework'), 'Covers rework endpoint')
  assert.ok(content.includes('/accept'), 'Covers accept endpoint')
  assert.ok(content.includes('/abandon'), 'Covers abandon endpoint')
  assert.ok(content.includes('/toggle'), 'Covers toggle endpoint')

  // Verify esbuild compilation
  const res = await build({
    entryPoints: [parallelFile],
    bundle: true,
    write: false,
    format: 'esm',
    platform: 'browser',
    external: ['/vendor/glisse.js', '/controls.js'],
    loader: { '.jsx': 'jsx' },
  })
  assert.ok(res.outputFiles.length > 0, 'Compiles successfully with esbuild')
})

test('workbench-s1.jsx and overview.jsx have correctly integrated Parallel and workstream', async () => {
  const s1File = path.resolve('frontend/workbench/workbench-s1.jsx')
  const s1Content = await fs.readFile(s1File, 'utf8')
  assert.ok(s1Content.includes('Parallel'), 'workbench-s1.jsx imports Parallel')
  assert.ok(s1Content.includes('parallel'), 'workbench-s1.jsx includes parallel mode')

  const overviewFile = path.resolve('frontend/workbench/overview.jsx')
  const overviewContent = await fs.readFile(overviewFile, 'utf8')
  assert.ok(overviewContent.includes('workstream:'), 'overview.jsx includes workstream label')
})
