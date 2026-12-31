const labels = {
  passed: '通过', blocked: '无法验证', failed: '阻断提交', deferred: '既有失败，不阻断',
  pending: '待执行', queued: '排队中', running: '运行中',
  resolving: '正在处理冲突', testing: '正在验证',
  new: '新增失败', related: '既有相关失败', unrelated: '既有无关失败',
  missing: '无此测试文件', not_run: '未运行', timeout: '超时',
  skipped: '未运行', repairing: '正在修复', unknown: '归属未知',
}
const scopeLabels = {
  docs_only: '仅文档，跳过功能测试',
  affected_modules: '受影响模块',
  conflict_modules: '冲突模块及相关功能',
  integration: '跨模块集成验证',
  broad: '扩大验证范围',
  full: '全量验证',
}
const selectionSourceLabels = {
  agent: 'Agent 选测',
  fixed_gate: '固定交付门禁',
  rule_skip: '按规则跳过',
  selection_failed: '选测失败',
  user_full: '用户要求全量',
}

export function conflictTestStatusLabel(test) {
  if (test?.comparison?.status === 'running') return '正在对照基线'
  if (['pending', 'queued'].includes(test?.comparison?.status)) return '等待对照基线'
  if (test?.status === 'failed') return labels.failed
  if (test?.abnormal_exit) return '进程异常终止，可续跑'
  if (test?.interrupted) return '已中断，可续跑'
  return test?.timed_out ? '超时，需人工确认' : labels[test?.status] || '执行中'
}

export function conflictTestAutoOpen(report) {
  if (!report) return false
  const tests = report.tests || []
  return ['failed', 'manual', 'blocked'].includes(report.status)
    || tests.some(test => test.failures?.length || test.status === 'blocked'
      || test.status === 'running' || test.comparison?.status === 'running')
}

export function createConflictTestTriage(React, Button) {
  const h = React.createElement
  const finished = status => !['pending', 'queued', 'running'].includes(status)
  const seconds = value => {
    const number = Number(value)
    return Number.isFinite(number) ? `${Number.isInteger(number) ? number : number.toFixed(1)} 秒` : ''
  }
  const statusLabel = conflictTestStatusLabel
  const attemptStatus = attempt => attempt.status === 'failed' ? labels.failed
    : attempt.abnormal_exit ? '进程异常终止'
    : attempt.interrupted ? '已中断，可续跑'
    : attempt.timed_out ? '超时' : labels[attempt.status] || attempt.status || '执行中'

  return function ConflictTestTriage({
    report, disabled, onFollowup, open, onOpenChange, title = '提交前测试',
  }) {
    if (!report) return null
    const tests = report.tests || []
    const planned = Number.isInteger(report.planned) ? report.planned : tests.length
    const completed = tests.filter(test => finished(test.status)
      && (!test.comparison || finished(test.comparison.status))).length
    const runningTests = tests.map(test => test.comparison?.status === 'running'
      ? {...test.comparison, file: '基线 · ' + test.file} : test).filter(test => test.status === 'running')
    const queued = tests.filter(test =>
      ['pending', 'queued'].includes(test.status)
      || ['pending', 'queued'].includes(test.comparison?.status)).length
    const attemptCount = tests.reduce((total, test) => {
      const attempts = value => Math.max(
        Number(value?.attempt) || 0, value?.attempts?.length || 0,
      )
      return total + attempts(test) + attempts(test.comparison)
    }, 0)
    const concurrencyLimit = Number.isInteger(report.test_concurrency_limit)
      ? report.test_concurrency_limit : 4
    const active = runningTests.length > 0
    const attention = ['failed', 'manual', 'blocked'].includes(report.status)
      || tests.some(test => test.failures?.length || test.status === 'blocked')
    const controlled = typeof open === 'boolean'
    const expanded = controlled ? open : conflictTestAutoOpen(report)
    const selecting = report.selection_source === 'selecting'
    const selectionFailed = report.selection_source === 'selection_failed'
    const recovery = report.recovery
    const hasCounts = Array.isArray(recovery?.blocking) && Array.isArray(recovery?.fixed)
      && !selecting && !selectionFailed && !active && !['testing', 'resolving'].includes(report.status)
    const longSummary = report.selection_summary?.length > 160
    const repairing = recovery?.round > 0 && !recovery.stopped && !recovery.resolved
      && report.status === 'failed' && disabled
    const result = selecting ? 'Agent 正在选测'
      : repairing ? `Agent 返工 · 第 ${recovery.round}/${recovery.limit} 轮`
      : selectionFailed ? '选测失败 · 验证受阻'
      : report.selection_source === 'rule_skip' ? '按规则跳过'
      : report.logic_issue ? '合并逻辑不兼容'
      : attention ? (report.summary || '需检查')
      : report.status === 'passed' ? `${tests.filter(test => test.status === 'passed').length}/${planned} 项通过`
      : active ? `${completed}/${planned} 项完成`
      : labels[report.status] || report.status
    return h('details', {
      id: 'ca-info-tests',
      className: 'ca-fold' + (attention ? ' ca-warning' : ''),
      key: controlled ? undefined : String(attention) + ':' + String(active),
      open: expanded,
      'data-info-panel': 'tests',
    },
      h('summary', {
        'aria-controls': 'ca-info-tests',
        'aria-expanded': expanded,
        onClick: controlled && typeof onOpenChange === 'function'
          ? event => {
              if (event && typeof event.preventDefault === 'function') event.preventDefault()
              onOpenChange(!expanded)
            }
          : undefined,
      }, title, h('span', null, result)),
      recovery?.round > 0 && h('div', {className: 'ca-event', 'aria-label': '自动修复记录'},
        h('strong', null, `第 ${recovery.round}/${recovery.limit} 轮`),
        hasCounts && h('small', {className: 'ca-test-meta'},
          `复测通过 ${recovery.fixed.length} 项 · 仍阻断 ${recovery.blocking.length} 项`,
          report.logic_issue && ' · 功能逻辑待修复',
          recovery.prior_rounds > 0 && ` · 此前已排查 ${recovery.prior_rounds} 轮`),
        h('small', {className: 'ca-test-meta'},
          `本轮开始前已用 ${seconds(recovery.elapsed)} · 预算 ${recovery.minutes} 分钟`),
        recovery.cause && h('p', null, recovery.resolved ? '此前问题 · ' : '最近阻断 · ', recovery.cause),
        recovery.history?.length > 0 && h('details', null,
          h('summary', null, '查看历史修复记录'),
          [...recovery.history].reverse().map((item, index) => h('div', {key: index, className: 'ca-test-attempt'},
            h('strong', null, `第 ${item.attempt || item.round} 次 · ${item.changed ? '已修改' : '未改代码'}`),
            item.files?.length > 0 && h('small', {className: 'ca-test-meta'}, item.files.join('、')),
            h('pre', null, item.result || item.cause))))),
      report.summary && !attention && report.selection_source !== 'rule_skip' && h('p', null, report.summary),
      report.selection_source === 'rule_skip'
        ? h('p', {className: 'ca-selection-scope'},
          `按规则跳过功能测试`
            + ` · ${report.selection_skip_reason || report.selection_summary || report.summary || '无净改动或仅文档改动'}`)
        : report.selection_source === 'selection_failed'
          ? h('p', {className: 'ca-selection-scope ca-warning'},
            `选测失败：${report.selection_error || report.selection_summary || 'Agent 清单缺失或无效'}`)
          : report.selection_scope && h('p', {className: 'ca-selection-scope'},
            `${selectionSourceLabels[report.selection_source] ? selectionSourceLabels[report.selection_source] + ' · ' : ''}`
            + `验证范围：${scopeLabels[report.selection_scope] || report.selection_scope}`
            + (report.selection_summary && !longSummary ? ` · ${report.selection_summary}` : '')),
      longSummary && report.selection_scope && !selecting && !selectionFailed
        && report.selection_source !== 'rule_skip' && h('details', {className: 'ca-selection-scope'},
          h('summary', null, '查看固定门禁说明'),
          h('p', null, report.selection_summary)),
      report.logic_issue && h('p', {className: 'ca-error', role: 'alert'}, '合并逻辑不兼容 · ', report.logic_issue),
      report.selection_limitations?.length > 0 && h('ul', {
        className: 'ca-selection-limitations', 'aria-label': '验证局限',
      }, report.selection_limitations.map((item, index) =>
        h('li', {key: index}, item))),
      report.base && h('p', null, `目标分支基线 ${report.base.slice(0, 12)}`),
      report.conflicts?.length > 0 && h('details', null,
        h('summary', null, `冲突文件（${report.conflicts.length}）`),
        h('pre', null, report.conflicts.join('\n'))),
      (selecting || selectionFailed) && h('p', {role: 'status'},
        `选测尝试 ${report.selection_attempts || 0} 次 · ${selecting ? '正在核对合并逻辑、用例与覆盖范围' : '本轮测试尚未启动'}`),
      !selecting && !selectionFailed && planned > 0 && h('div', {className: 'ca-test-overview', role: 'status'},
        h('strong', null, active
          ? `当前文件：${runningTests.map(test => test.file).join('、')}`
          : `验证进度：${completed}/${planned} 项完成`),
        h('span', null, active && `${completed}/${planned} 项完成`),
        h('progress', {max: planned, value: completed, 'aria-label': '检查完成进度'}),
        h('small', {className: 'ca-test-concurrency'},
          `测试配置上限 ${concurrencyLimit} · 运行 ${runningTests.length} · `
          + `排队 ${queued} · 尝试 ${attemptCount} 次`),
        runningTests.map(test => h('small', {key: test.file},
          `${test.file} · 已用 ${seconds(test.elapsed_seconds) || '0.0 秒'}`
          + ` · 已完成 ${test.completed_cases ?? 0} 个用例实例`
          + (test.attempt > 1 ? ` · 第 ${test.attempt} 次尝试` : '')))),
      tests.map(test => h('details', {key: test.file, className: 'ca-event ca-test-group',
        open: ['failed', 'blocked', 'timeout'].includes(test.status) || undefined},
        h('summary', {className: 'ca-event-head'},
          h('span', null, test.required ? '必跑' : '按改动选测'),
          h('strong', null, test.file),
          test.cases?.length > 0 && h('small', null, '选中 ' + test.cases.length + ' 项'),
          h('span', null, statusLabel(test), test.cached && ' · 已复用')),
        h('small', {className: 'ca-test-meta'}, [
          `选测原因：${test.selection_reason || '未记录'}`,
          test.blocked_kind === 'environment' && '验证环境受阻',
          test.abnormal_exit && '进程异常终止',
          test.interrupted && '验证已中断，可续跑',
          test.exit_code != null && `退出码 ${test.exit_code}`,
          test.timeout != null && `时限 ${seconds(test.timeout)}`,
          test.elapsed_seconds != null && `已用 ${seconds(test.elapsed_seconds)}`,
          test.completed_cases != null && `已完成 ${test.completed_cases} 个用例实例`,
          test.attempt && `第 ${test.attempt} 次尝试`,
          test.cached && '复用已通过结果',
          test.baseline && (test.baseline === 'failed'
            ? '基线也失败' : `基线 ${labels[test.baseline] || test.baseline}`),
        ].filter(Boolean).join(' · ')),
        test.reason && h('small', {className: 'ca-test-reason'}, test.reason),
        test.cases?.length > 0 && h('details', {className: 'ca-required-cases'},
          h('summary', null, `必跑用例清单（${test.cases.length}）`),
          h('ul', {'aria-label': '必跑用例清单'},
            test.cases.map((item, index) => h('li', {key: item.id || index},
              h('strong', null, item.name || item.id),
              h('span', null, ` · ${labels[item.status] || item.status || '待执行'}`),
              h('small', null, ` · 选择原因：${item.reason || '必跑'}`))))),
        test.comparison?.output && !test.comparison.timed_out && h('details', {className: 'ca-test-output'},
          h('summary', null, '查看基线输出'),
          h('pre', null, test.comparison.output)),
        test.comparison?.timed_out && h('details', {className: 'ca-test-output'},
          h('summary', null, '基线超时记录'),
          test.comparison.attempts?.map((attempt, index) => h('div', {key: index},
            h('small', null, `第 ${index + 1} 次 · ${seconds(attempt.elapsed_seconds)} · 已完成 ${attempt.completed_cases} 个用例实例`),
            h('pre', null, attempt.output)))),
        (test.attempts?.length > 1
          || ((test.abnormal_exit || test.interrupted) && test.attempts?.length))
          && h('details', {className: 'ca-test-attempts'},
          h('summary', null, `尝试记录（${test.attempts.length}）`),
          test.attempts.map((attempt, index) => h('div', {key: index, className: 'ca-test-attempt'},
            h('strong', null, `第 ${index + 1} 次 · ${attemptStatus(attempt)}`),
            h('small', null, [
              attempt.timeout != null && `时限 ${seconds(attempt.timeout)}`,
              attempt.elapsed_seconds != null && `已用 ${seconds(attempt.elapsed_seconds)}`,
              attempt.completed_cases != null && `已完成 ${attempt.completed_cases} 个用例实例`,
              attempt.exit_code != null && `退出码 ${attempt.exit_code}`,
            ].filter(Boolean).join(' · ')),
            attempt.reason && h('small', {className: 'ca-test-reason'}, attempt.reason),
            attempt.output && h('pre', null, attempt.output)))),
        test.output && h('details', {className: 'ca-test-output'},
          h('summary', null, '查看最后输出'), h('pre', null, test.output)),
        test.failures?.map(failure => h('div', {key: failure.id, className: 'ca-event'},
          h('strong', null, labels[failure.kind], ' · ', failure.case),
          h('pre', null, failure.detail),
          (failure.requirement_id
            ? h('small', {role: 'status'}, '已转需求待办')
            : h(Button, {
              type: 'button', size: 'sm', disabled,
              onClick: () => onFollowup(failure.id),
            }, '转需求待办')))))))
  }
}
