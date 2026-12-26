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

  assert.ok(!content.includes('/parallel/enabled'), 'Must not request nonexistent /parallel/enabled endpoint')

  const choiceTags = content.match(/<Choice\b[\s\S]*?\/>/g) || []
  assert.ok(choiceTags.length > 0, 'Uses Choice component with props')
  for (const tag of choiceTags) {
    assert.ok(!/\boptions\s*=/.test(tag), 'Choice must not receive options prop: ' + tag)
    assert.ok(!/\bonChange\s*=/.test(tag), 'Choice must not receive onChange prop: ' + tag)
    assert.ok(/\bitems\s*=/.test(tag), 'Choice must receive items prop: ' + tag)
    assert.ok(/\bonValueChange\s*=/.test(tag), 'Choice must receive onValueChange prop: ' + tag)
  }

  for (const field of ['planner_tool', 'workstream_id', 'approval_digest', 'request_id', 'confirmed', 'included']) {
    assert.ok(content.includes(field), `Missing backend contract field ${field}`)
  }

  // Verify esbuild compilation
  const res = await build({
    entryPoints: [parallelFile],
    bundle: true,
    write: false,
    format: 'esm',
    platform: 'browser',
    external: ['/vendor/glisse.js', '/controls.js', '/sheet-motion.js'],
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

test('review.css has valid parallel styles placed at the end without truncated rules', async () => {
  const cssFile = path.resolve('frontend/workbench/review.css')
  const css = await fs.readFile(cssFile, 'utf8')

  assert.match(
    css,
    /\.fp-review-item details,\s*\.fp-review-history\s*\{\s*margin-top:\s*10px;\s*\}/,
    'Restores complete .fp-review-item details and .fp-review-history rule',
  )
  assert.doesNotMatch(css, /\}\s*margin-top:\s*8px;\s*\}/, 'No truncated orphan declaration from bad merge')

  let depth = 0
  for (const char of css) {
    if (char === '{') depth += 1
    else if (char === '}') depth -= 1
    assert.ok(depth >= 0, 'review.css has an unmatched closing brace')
  }
  assert.equal(depth, 0, 'review.css braces are balanced')

  const parallelIndex = css.indexOf('.fp-parallel')
  assert.ok(parallelIndex > css.indexOf('.fp-review-item details'), 'Parallel styles are moved to the end of review.css')
  for (const selector of ['.fp-pl-', '.fp-ws-grid', '.fp-ws-card', '.fp-conflict-box', '.fp-limit-banner']) {
    assert.ok(css.includes(selector), `Missing parallel selector ${selector}`)
  }
  assert.ok(css.includes('@media (max-width: 640px)'), 'Includes narrow-screen media query')
  assert.doesNotMatch(css, /rgba\(255,\s*255,\s*255,\s*0\.0\d*\)|rgba\(0,\s*0,\s*0,\s*0\.\d+\)/, 'No dark-mode inline colors')
})
