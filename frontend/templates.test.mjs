import test from 'node:test'
import assert from 'node:assert'
import fs from 'node:fs'
import path from 'node:path'
import { transformSync } from 'esbuild'

test('Templates component code validation and esbuild compilation', () => {
  const filePath = path.resolve('frontend/workbench/templates.jsx')
  assert.ok(fs.existsSync(filePath), 'frontend/workbench/templates.jsx should exist')

  const code = fs.readFileSync(filePath, 'utf8')
  assert.match(code, /export function Templates/, 'Should export function Templates')
  assert.match(code, /Choice/, 'Should use Choice component')
  assert.doesNotMatch(code, /<Choice[^>]*\boptions\s*=/i, 'Must not use options= on Choice')
  assert.doesNotMatch(code, /<Choice[^>]*\b(on)?change\s*=/i, 'Must not use onChange= on Choice')
  assert.doesNotMatch(code, /<select\b/, 'Must not use native <select>')

  // Test compilation with esbuild
  const result = transformSync(code, {
    loader: 'jsx',
    jsx: 'automatic',
    target: 'es2022',
  })
  assert.ok(result.code, 'esbuild should successfully compile templates.jsx')
})
