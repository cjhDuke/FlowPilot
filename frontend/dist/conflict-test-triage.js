export function createConflictTestTriage(React, Button) {
  const h = React.createElement
  const labels = {
    passed: '通过', blocked: '无法验证', failed: '阻断提交', deferred: '既有失败，不阻断',
    resolving: '正在处理冲突', testing: '正在验证',
    new: '新增失败', related: '既有相关失败', unrelated: '既有无关失败',
    missing: '无此测试文件',
  }

  return function ConflictTestTriage({report, disabled, onFollowup}) {
    if (!report) return null
    const finished = report.tests.filter(test => test.status).length
    return h('section', {className: 'ca-events'},
      h('div', {className: 'ca-events-head'},
        h('strong', null, '提交前测试'),
        h('span', null, report.summary || labels[report.status]),
        report.planned != null && h('span', null, `${finished}/${report.planned} 个文件`)),
      h('p', null, `目标分支基线 ${report.base.slice(0, 12)}`),
      report.conflicts.length > 0 && h('details', null,
        h('summary', null, `冲突文件（${report.conflicts.length}）`),
        h('pre', null, report.conflicts.join('\n'))),
      report.tests.map(test => h('article', {key: test.file, className: 'ca-event'},
        h('div', {className: 'ca-event-head'},
          h('span', null, test.required ? '冲突必跑' : '按改动选测'),
          h('strong', null, test.file),
          h('span', null, labels[test.status] || '执行中')),
        h('small', null, [test.reason, test.baseline && (test.baseline === 'failed' ? '基线也失败' : `基线 ${labels[test.baseline]}`)]
          .filter(Boolean).join(' · ')),
        test.output && h('details', null, h('summary', null, '查看测试输出'), h('pre', null, test.output)),
        test.failures.map(failure => h('div', {key: failure.id, className: 'ca-event'},
          h('strong', null, labels[failure.kind], ' · ', failure.case),
          h('pre', null, failure.detail),
          failure.kind === 'unrelated' && (failure.requirement_id
            ? h('small', {role: 'status'}, '已转需求待办')
            : h(Button, {
              type: 'button', size: 'sm', disabled,
              onClick: () => onFollowup(failure.id),
            }, '转需求待办')))))))
  }
}
