import test from 'node:test'
import assert from 'node:assert'
import fs from 'node:fs/promises'
import path from 'node:path'
import { build } from 'esbuild'

test('PeerReview component compiles, reuses Choice, and calls required API endpoints', async () => {
  const peerReviewFile = path.resolve('frontend/workbench/peer-review.jsx')
  const content = await fs.readFile(peerReviewFile, 'utf8')

  assert.ok(content.includes('export function PeerReview'), 'Exports PeerReview component')
  assert.ok(content.includes('Choice'), 'Reuses Choice component')
  assert.ok(!content.includes('<select'), 'Does not use native select')
  assert.ok(content.includes('/tools/reviewers'), 'Calls /tools/reviewers')
  assert.ok(content.includes('/peer-reviews'), 'Calls peer-reviews endpoints')
  assert.ok(content.includes('/preview'), 'Calls preview endpoint')
  assert.ok(content.includes('/start'), 'Calls start endpoint')
  assert.ok(content.includes('/redeliver'), 'Calls redeliver endpoint')
  assert.ok(content.includes('/handoff-revise'), 'Calls handoff-revise endpoint')
  assert.ok(content.includes('stale'), 'Handles stale snapshot badge')

  // Verify esbuild compilation
  const res = await build({
    entryPoints: [peerReviewFile],
    bundle: true,
    write: false,
    format: 'esm',
    platform: 'browser',
    external: ['/vendor/glisse.js', '/controls.js'],
    loader: { '.jsx': 'jsx' },
  })
  assert.ok(res.outputFiles.length > 0, 'Compiles successfully with esbuild')
})

test('Changes and Overview integrate PeerReview and peer_review label correctly', async () => {
  const changesFile = path.resolve('frontend/workbench/changes.jsx')
  const changesContent = await fs.readFile(changesFile, 'utf8')
  assert.ok(changesContent.includes('PeerReview'), 'Changes imports and renders PeerReview')

  const overviewFile = path.resolve('frontend/workbench/overview.jsx')
  const overviewContent = await fs.readFile(overviewFile, 'utf8')
  assert.ok(overviewContent.includes('peer_review: \'独立审查\''), 'Overview includes peer_review label')
})
