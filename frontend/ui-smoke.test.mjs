import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { basename } from 'node:path'

const require = createRequire(import.meta.url)
const { scriptsFor, runSmoke } = require('./ui-smoke.cjs')

test('标准 UI 冒烟依次运行主 Agent 欢迎页和切换脚本', () => {
  const calls = []
  runSmoke([], {
    node: 'node-test',
    cwd: 'repo-test',
    env: { TEST_ENV: '1' },
    runProcess(command, args, options) {
      calls.push({ command, args, options })
      return { status: 0 }
    },
  })

  assert.deepEqual(
    calls.map(call => basename(call.args[0])),
    ['main-agent-welcome-smoke.cjs', 'main-agent-switch-smoke.cjs'],
  )
  for (const call of calls) {
    assert.equal(call.command, 'node-test')
    assert.equal(call.options.cwd, 'repo-test')
    assert.deepEqual(call.options.env, { TEST_ENV: '1' })
    assert.equal(call.options.stdio, 'inherit')
  }
})

test('--guided 只运行当前使用指南冒烟脚本', () => {
  const calls = []
  assert.deepEqual(scriptsFor(['--guided']), ['usage-guide-smoke.cjs'])

  runSmoke(['--guided'], {
    runProcess(command, args) {
      calls.push(basename(args[0]))
      return { status: 0 }
    },
  })

  assert.deepEqual(calls, ['usage-guide-smoke.cjs'])
})

test('子脚本非零退出时传播退出码并停止后续脚本', () => {
  let calls = 0
  assert.throws(() => runSmoke([], {
    runProcess() {
      calls += 1
      return { status: 17 }
    },
  }), error => {
    assert.equal(error.exitCode, 17)
    assert.match(error.message, /main-agent-welcome-smoke\.cjs.*exit code 17/)
    return true
  })
  assert.equal(calls, 1)
})

test('子脚本启动失败时返回失败状态并保留原始错误', () => {
  const cause = Object.assign(new Error('spawn EACCES'), { code: 'EACCES' })
  assert.throws(() => runSmoke([], {
    runProcess() {
      return { error: cause }
    },
  }), error => {
    assert.equal(error.exitCode, 1)
    assert.equal(error.cause, cause)
    assert.match(error.message, /无法启动 main-agent-welcome-smoke\.cjs: spawn EACCES/)
    return true
  })
})
