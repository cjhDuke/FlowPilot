import test from 'node:test'
import assert from 'node:assert/strict'
import {canRemoveProjectPath, mergeProjectPaths, projectPathAction} from './dist/project-settings.js'

test('mergeProjectPaths prioritizes current, recent, then known paths and removes duplicates/empty values', () => {
  assert.deepEqual(mergeProjectPaths([' /recent ', '', '/shared'], ['/shared', '/known'], '/current'),
    ['/current', '/recent', '/shared', '/known'])
  assert.deepEqual(mergeProjectPaths([], [], ''), [])
  assert.deepEqual(mergeProjectPaths([{path: '/object'}], [{repo: '/known'}]), ['/object', '/known'])
})

test('canRemoveProjectPath only allows removable recent history', () => {
  const recent = ['/recent', '/known', '/current']
  assert.equal(canRemoveProjectPath('/recent', recent, ['/known'], '/current'), true)
  assert.equal(canRemoveProjectPath('/known', recent, ['/known'], '/current'), false)
  assert.equal(canRemoveProjectPath('/current', recent, [], '/current'), false)
  assert.equal(canRemoveProjectPath('/other', recent, [], '/current'), false)
  assert.equal(canRemoveProjectPath('', recent, [], '/current'), false)
})

test('projectPathAction classifies missing, existing Git, and ordinary folders', () => {
  assert.equal(projectPathAction(null), 'missing')
  assert.equal(projectPathAction({exists: false}), 'missing')
  assert.equal(projectPathAction({is_missing: true}), 'missing')
  assert.equal(projectPathAction({exists: true, is_git_repo: true}), 'bind')
  assert.equal(projectPathAction({exists: true, is_git_repo: false, is_empty: true}), 'confirm_init')
  assert.equal(projectPathAction({is_git_repo: false}), 'confirm_init')
})
