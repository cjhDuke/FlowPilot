const { spawnSync } = require('node:child_process')
const path = require('node:path')

const SCRIPTS = {
  normal: ['main-agent-welcome-smoke.cjs', 'main-agent-switch-smoke.cjs'],
  guided: ['usage-guide-smoke.cjs'],
}

function scriptsFor(args) {
  return [...(args.includes('--guided') ? SCRIPTS.guided : SCRIPTS.normal)]
}

function runSmoke(args = process.argv.slice(2), options = {}) {
  const runProcess = options.runProcess || spawnSync
  const node = options.node || process.execPath
  const cwd = options.cwd || path.resolve(__dirname, '..')
  const env = options.env || process.env

  for (const script of scriptsFor(args)) {
    const result = runProcess(node, [path.resolve(__dirname, script)], {
      cwd,
      env,
      stdio: 'inherit',
    })
    if (result.error) {
      const error = new Error(`无法启动 ${script}: ${result.error.message}`, { cause: result.error })
      error.exitCode = 1
      throw error
    }
    if (result.status !== 0) {
      const detail = result.signal ? `signal ${result.signal}` : `exit code ${result.status}`
      const error = new Error(`${script} 失败（${detail}）`)
      error.exitCode = typeof result.status === 'number' && result.status > 0 ? result.status : 1
      throw error
    }
  }
}

if (require.main === module) {
  try {
    runSmoke()
  } catch (error) {
    console.error(error.message)
    process.exitCode = error.exitCode || 1
  }
}

module.exports = { scriptsFor, runSmoke }
