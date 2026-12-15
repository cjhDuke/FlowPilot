import test from 'node:test'
import assert from 'node:assert'
import fs from 'node:fs'
import path from 'node:path'
import { transformSync } from 'esbuild'

test('Maintenance component code validation and esbuild compilation', () => {
  const filePath = path.resolve('frontend/workbench/maintenance.jsx')
  assert.ok(fs.existsSync(filePath), 'frontend/workbench/maintenance.jsx should exist')

  const code = fs.readFileSync(filePath, 'utf8')
  assert.match(code, /export function Maintenance/, 'Should export function Maintenance')
  assert.doesNotMatch(code, /<select\b/, 'Must not use native <select>')
  assert.match(code, /\/maintenance\/health/, 'Should call /maintenance/health')
  assert.match(code, /\/maintenance\/data-flow/, 'Should call /maintenance/data-flow')
  assert.match(code, /\/maintenance\/backups/, 'Should call /maintenance/backups')
  assert.match(code, /\/maintenance\/backup/, 'Should call /maintenance/backup')
  assert.match(code, /\/maintenance\/workspaces/, 'Should call /maintenance/workspaces')
  assert.match(code, /\/maintenance\/workspaces\/cleanup/, 'Should call /maintenance/workspaces/cleanup')
  assert.match(code, /\/maintenance\/diagnostics\/preview/, 'Should call /maintenance/diagnostics/preview')
  assert.match(code, /\/maintenance\/diagnostics\/export/, 'Should call /maintenance/diagnostics/export')

  // Test compilation with esbuild
  const result = transformSync(code, {
    loader: 'jsx',
    jsx: 'automatic',
    target: 'es2022',
  })
  assert.ok(result.code, 'esbuild should successfully compile maintenance.jsx')
})

test('Workbench S1 integration with Maintenance component', () => {
  const filePath = path.resolve('frontend/workbench/workbench-s1.jsx')
  assert.ok(fs.existsSync(filePath), 'workbench-s1.jsx should exist')

  const code = fs.readFileSync(filePath, 'utf8')
  assert.match(code, /import\s*\{\s*Maintenance\s*\}\s*from\s*['"]\.\/maintenance\.jsx['"]/, 'Should import Maintenance in workbench-s1.jsx')
  assert.match(code, /<Maintenance/, 'Should render <Maintenance /> in workbench-s1.jsx')

  const result = transformSync(code, {
    loader: 'jsx',
    jsx: 'automatic',
    target: 'es2022',
  })
  assert.ok(result.code, 'esbuild should successfully compile workbench-s1.jsx with Maintenance')
})
