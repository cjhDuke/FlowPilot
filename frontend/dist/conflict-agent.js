import {
  conflictLive,
  conflictRunning as running,
  createConflictChat,
  conflictReviewable,
  conflictReviewQueue, conflictBatchReviewQueue, conflictBatchRepresentatives, conflictWatching,
} from './conflict-chat.js'
import {
  createConflictTestTriage,
  conflictTestAutoOpen,
  conflictTestStatusLabel,
} from './conflict-test-triage.js'
import {createGitHubPR} from './github-pr.js'
import {createConfirmDialog, createConfirmController} from './confirm-dialog.js'
import {useJellyCollapse} from './sheet-motion.js'

export function conflictRepoKey(value) {
  return String(value || '').trim().replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase()
}

export function conflictWorktreeDeleteConfirmation(detail) {
  return detail?.code === 'worktree_delete_confirmation_required'
    && detail?.confirmation?.token ? detail : null
}

export function conflictSessionOrder(sessions) {
  const list = Array.isArray(sessions) ? sessions : []
  const ordered = list
    .map((session, index) => ({session, index}))
    .sort((left, right) => {
      const leftNumber = Number(left.session?.pr_number || 0)
      const rightNumber = Number(right.session?.pr_number || 0)
      const leftHasNumber = Number.isInteger(leftNumber) && leftNumber > 0
      const rightHasNumber = Number.isInteger(rightNumber) && rightNumber > 0
      if (leftHasNumber && rightHasNumber && leftNumber !== rightNumber) {
        return leftNumber - rightNumber
      }
      if (leftHasNumber !== rightHasNumber) return leftHasNumber ? -1 : 1
      return left.index - right.index
    })
  const groups = new Map()
  ordered.forEach((item, slot) => {
    const batchKey = String(item.session?.batch?.id || item.session?.batch_id || '')
    if (!batchKey) return
    const group = groups.get(batchKey) || []
    group.push({item, slot})
    groups.set(batchKey, group)
  })
  const withinBatch = (left, right) => {
    const leftPosition = Number(left?.batch_position || left?.batch_order || 0)
    const rightPosition = Number(right?.batch_position || right?.batch_order || 0)
    if (leftPosition > 0 && rightPosition > 0 && leftPosition !== rightPosition) {
      return leftPosition - rightPosition
    }
    if ((leftPosition > 0) !== (rightPosition > 0)) return leftPosition > 0 ? -1 : 1
    const leftPriority = Number(left?.batch_priority || 0) > 0
    const rightPriority = Number(right?.batch_priority || 0) > 0
    if (leftPriority !== rightPriority) return leftPriority ? -1 : 1
    const leftNumber = Number(left?.pr_number || 0)
    const rightNumber = Number(right?.pr_number || 0)
    if (leftNumber > 0 && rightNumber > 0 && leftNumber !== rightNumber) {
      return leftNumber - rightNumber
    }
    if ((leftNumber > 0) !== (rightNumber > 0)) return leftNumber > 0 ? -1 : 1
    return String(left?.id || '').localeCompare(String(right?.id || ''))
  }
  for (const group of groups.values()) {
    if (group.length < 2) continue
    const sorted = [...group].sort((left, right) => withinBatch(left.item.session, right.item.session))
    group.forEach((slot, index) => {
      ordered[slot.slot] = sorted[index].item
    })
  }
  return ordered.map(item => item.session)
}

export function conflictBulkDeleteBlocked(session) {
  if (!session) return false
  if (session.batch?.agent_session_id) return true
  return ['queued', 'running', 'processing', 'cancelling'].includes(session.status)
    || (session.batch?.status === 'processing'
      && session.batch.current_session_id === session.id)
}

export function conflictStatusLabel(status) {
  return {
    draft: '待执行',
    ready: '待执行',
    queued: '排队中',
    running: '执行中',
    processing: '处理中',
    waiting_acceptance: '待人工验收',
    paused: '已暂停',
    terminated: '已终止',
    skipped: '已跳过',
    merged: '已合并',
    pending: '待处理',
    awaiting_acceptance: '待人工验收',
    completed: '已处理',
    failed: '失败',
    cancelled: '已取消',
    merged_cleaned: '已合并清理',
    waiting: '等待处理',
    awaiting: '待验收',
    abandoned: '已放弃',
    watching: '持续发现新 PR',
  }[status] || status || '待执行'
}

function conflictWaitingLabel(value) {
  const reason = value?.waiting_for?.reason || value?.waiting_reason || ''
  if (!reason) return ''
  const status = value?.status || ''
  if (!['ready', 'queued', 'waiting', 'watching', ''].includes(status)) return ''
  return reason.startsWith('等待') ? `等待中 · ${reason}` : `等待中 · 等待${reason}`
}

function waitingForCI(session) {
  return session?.status === 'awaiting_acceptance'
    && /等待.*(?:CI|GitHub)/i.test(session.events?.at(-1)?.title || '')
}

function mergedPR(session) {
  return session?.pr_state === 'merged' || ['merged', 'merged_cleaned'].includes(session?.status)
}

function batchPullMerged(row) {
  return Boolean(mergedPR(row) || row?.lifecycle_state === 'merged')
}

function batchPullRemoveBlocked(row) {
  return Boolean(!row?.id || row.repo_lock_held || row.repo_lock_oid
    || ['running', 'cancelling'].includes(row.status)
    || (row.status === 'queued' && row.turn_claimed))
}

function activePhase(session) {
  if (session?.lock?.lost || session?.repo_lock_held === 0 || session?.repo_lock_held === false) return ''
  return session?.lock?.phase || (session?.repo_lock_held ? session.repo_lock_phase : '')
}

export function conflictBatchStatusLabel(status, batch, session, merging = false) {
  if (batch?.agent_session_id) {
    if (batch.publish_state === 'publishing' && batch.status !== 'failed') return '已验收，正在发布'
    if (batch.status === 'processing' && batch.verification_status === 'testing') return '固定门禁验证中'
    return ({
      waiting_acceptance: '待整批验收', processing: '整批处理中', completed: '整批已发布',
    })[batch.status] || conflictStatusLabel(batch.status)
  }
  if (mergedPR(session) || ['merged', 'merged_cleaned'].includes(status)) return '已合并'
  if (['skipped', 'cancelled', 'terminated', 'completed'].includes(status)) return conflictStatusLabel(status)
  const waiting = conflictWaitingLabel(session || {status})
  if (waiting && !merging) return waiting
  const automatic = batch?.merge_mode === 'auto' || session?.batch?.merge_mode === 'auto'
  if (!automatic) return conflictStatusLabel(status)
  const phase = activePhase(session)
  if (status === 'failed' || batch?.status === 'failed') return '自动合并未完成'
  if (waitingForCI(session)) return '等待 GitHub 检查'
  if (merging || phase === '验收合并') return '正在自动合并 PR'
  if (status === 'awaiting_acceptance' || status === 'waiting_acceptance'
    || session?.status === 'awaiting_acceptance') return '检查自动合并条件'
  return conflictStatusLabel(status)
}

export function conflictVerificationLabel(tier, state, status) {
  const known = {
    quick_passed: '快速验证通过',
    full_passed: '完整验证通过',
    failed: '验证失败',
    unverified: '未验证（跳过验证）',
    skipped: '已跳过（无代码改动）',
    running: '验证中',
  }
  if (state && known[state]) return known[state]
  if (status === 'unverified') return known.unverified
  if (status === 'failed') return known.failed
  if (status === 'passed') return tier === 'quick' ? known.quick_passed : known.full_passed
  return ''
}

export function conflictCandidateUrl(value) {
  if (!value) return ''
  try {
    const url = new URL(String(value).trim())
    return ['http:', 'https:'].includes(url.protocol) && ['localhost', '127.0.0.1', '[::1]'].includes(url.hostname)
      && !url.username && !url.password ? url.href : ''
  } catch {
    return ''
  }
}

export function conflictReviewDigest(session, report, row) {
  const text = [session?.last_output, report?.selection_summary, session?.context_summary]
    .map(value => String(value || '').replace(/<<<FLOWPILOT_TEST_PLAN>>>[\s\S]*?(?:<<<END_FLOWPILOT_TEST_PLAN>>>|$)/g, '').trim())
    .find(Boolean)
  const tests = report?.tests || []
  const result = report?.selection_source === 'rule_skip'
    ? report.skip_reason || report.selection_skip_reason || report.summary || '按规则跳过功能测试'
    : tests.length && tests.every(test => test.status === 'passed')
      ? tests.length + ' 项检查通过'
      : report?.summary || '请核对提交前验证记录'
  const conflicts = [
    ...(report?.conflicts || []),
    ...(row?.conflicts || []),
    ...(session?.conflicts || []),
    ...(session?.conflict_files || []),
  ].filter(value => typeof value === 'string' && value.trim())
  return {
    summary: text?.trim() || '',
    conflicts: [...new Set(conflicts)],
    tests, result,
  }
}

export function conflictStageLabel(value) {
  if (mergedPR(value)) return value.worktree_deleted || value.status === 'merged_cleaned' ? '已合并，工作树已清理' : '已合并'
  const phase = activePhase(value)
  const report = value?.status === 'running' ? value.triage || value.report : null
  const automatic = value?.batch?.merge_mode === 'auto'
  if (automatic && waitingForCI(value) && value.batch.status !== 'failed') return '等待 GitHub 检查'
  if (automatic && phase === '验收合并') {
    return '正在自动合并 PR'
  }
  if (automatic && (value?.status === 'failed' || value?.batch?.status === 'failed')) {
    return '自动合并未完成'
  }
  const waiting = conflictWaitingLabel(value)
  if (waiting) return waiting
  if (value?.status === 'awaiting_acceptance' && value.batch?.merge_mode === 'auto') return '检查自动合并条件'
  if (phase === '验收合并') return '验收合并'
  if (phase === '推送') return '提交并推送'
  const tests = report?.tests || []
  if (tests.some(test => test.status === 'running' || test.comparison?.status === 'running')) {
    return '正在运行测试'
  }
  if (report?.status === 'testing') return '准备测试'
  if (report?.status === 'resolving') return '分析并解决冲突'
  return {
    draft: '等待执行',
    ready: '等待执行',
    queued: '排队等待',
    running: '处理冲突',
    processing: '处理冲突',
    awaiting_acceptance: '人工验收',
    waiting_acceptance: '人工验收',
    paused: '已暂停，等待恢复',
    failed: '失败待处理',
    skipped: '已跳过',
    completed: '本地处理完成',
    merged: '已合并',
    merged_cleaned: '已合并，工作树已清理',
    cancelled: '已取消',
    terminated: '已终止',
  }[value?.status] || conflictStatusLabel(value?.status)
}

export function conflictLockLabel(value) {
  const lock = value?.lock
  const phase = lock?.phase || value?.repo_lock_phase || ''
  if (lock?.lost || value?.lock_lost || value?.lock_status === 'lost'
    || (value?.repo_lock_oid && value?.repo_lock_held === 0)) {
    return `仓库锁已失联${phase ? ' · ' + phase : ''}`
  }
  if (lock || value?.repo_lock_oid || value?.repo_lock_held) {
    return `仓库锁使用中${phase ? ' · ' + phase : ''}`
  }
  return value?.waiting_reason || '未持有仓库锁'
}

const modes = {manual: '整批人工验收（单 Agent 隔离集成）', auto: '自动合并（兼容）'}

export function conflictInstructionPulls(instruction, pulls) {
  const eligible = pulls.filter(pull => !pull.draft && pull.state === 'open'
    && pull.base?.ref === 'main' && pull.head?.sha)
  const numbers = [...new Set(Array.from(instruction.matchAll(/(?:pr\s*#?|#)\s*(\d+)/gi),
    match => Number(match[1])))]
  const remaining = instruction.replace(/(?:pr\s*#?|#)\s*\d+/gi, '')
  if (/\d/.test(remaining) || /排除|除了|跳过|不要合并|不合并|除外|仅限|except|exclude/i.test(instruction)) {
    throw new Error('请明确写出要处理的 PR 编号（如 #12、#15），或在列表中勾选。')
  }
  if (!numbers.length) {
    if (!/pr/i.test(instruction) || !/合并|合入|merge/i.test(instruction) || !/main/i.test(instruction)) {
      throw new Error('请指定 PR 编号，或输入“依次合并开放 PR 到 main，注意处理冲突”。')
    }
    if (!eligible.length) throw new Error('当前列表中没有目标为 main 的开放非草稿 PR。')
    return eligible.sort((left, right) => left.number - right.number)
  }
  return numbers.map(number => {
    const pull = eligible.find(item => item.number === number)
    if (!pull) throw new Error(`PR #${number} 不在可处理列表中，请核对编号、草稿状态和目标分支。`)
    return pull
  })
}
function displayRepoName(value) {
  const clean = String(value || '').trim().replace(/[\\/]+$/, '')
  if (!clean) return ''
  const parts = clean.split(/[\\/]/).filter(Boolean)
  return parts.length > 2 || clean.length > 28 ? (parts.at(-1) || clean) : clean
}
function conflictSessionTitle(session) {
  const prefix = session?.pr_number ? `PR #${session.pr_number} · ` : ''
  return prefix + (session?.pr_title || session?.requirement_title || session?.title || '未命名会话')
}
function sessionHasRepoLock(session) {
  return Boolean(session?.repo_lock_held || session?.repo_lock_oid
    || session?.lock?.oid || session?.lock?.lost)
}
export function conflictPathHint(value) {
  const clean = String(value || '').trim().replace(/[\\/]+$/, '')
  if (!clean) return ''
  const parts = clean.split(/[\\/]/).filter(Boolean)
  return parts.length > 2 ? `…/${parts.slice(-2).join('/')}` : parts.join('/')
}
export function conflictWorktreeState(session) {
  if (!session) return {label: '未知', note: '等待工作树信息', tone: 'pending'}
  if (session.worktree_deleted) {
    return {label: '已清理', note: '分支与恢复引用已保留', tone: 'cleared'}
  }
  if (session.cleanup_state === 'blocked') {
    return {label: '清理受阻', note: session.cleanup_reason, tone: 'warning'}
  }
  if (!session.worktree_path || (session.source_kind === 'local_worktree' && !session.local_base)) {
    return {label: '待创建', note: '执行时按需创建', tone: 'pending'}
  }
  if (session.worktree_exists === false) {
    return {label: '缺失', note: '执行时自动重建', tone: 'warning'}
  }
  return {label: '可用', note: '独立改动区', tone: 'ready'}
}
const actionNames = {pause: '暂停', resume: '恢复', retry: '重试', skip: '跳过', terminate: '终止批次'}
const actions = {
  processing: ['pause', 'terminate'],
  watching: ['pause', 'terminate'],
  waiting_acceptance: ['skip', 'terminate'],
  paused: ['resume', 'retry', 'skip', 'terminate'],
  failed: ['retry', 'skip', 'terminate'],
  terminated: ['resume'],
}

export function conflictCliSupportsThirdParty(cli) {
  return cli?.supports_third_party_api !== false
}

export function conflictCliDefaultModel(cli) {
  return String(cli?.default_model ?? '')
}

export function conflictCliOfficialProviderName(cli) {
  return String(cli?.official_provider_name || '').trim()
}

export function conflictProviderMode(provider, fallback = 'official') {
  return provider?.mode || provider?.provider_mode || fallback
}

export function conflictProviderChoices(providers, cli) {
  const values = (providers || []).filter(item => !item.cli_id || item.cli_id === cli?.id)
  const official = values.find(item => item.id === 'official')
    || values.find(item => conflictProviderMode(item) === 'official')
    || {id: 'official', name: '官方默认（本机 CLI 登录/配置）', mode: 'official'}
  const choices = conflictCliSupportsThirdParty(cli)
    ? (values.includes(official) ? values : [official, ...values])
    : [official]
  const officialName = conflictCliOfficialProviderName(cli)
  return choices.map(item => item.id === 'official' && officialName
    ? {...item, name: officialName}
    : item)
}

export function conflictProviderForCli(providers, cli, providerId = '', providerMode = '') {
  const choices = conflictProviderChoices(providers, cli)
  const requestedId = String(providerId || '')
  if (requestedId) {
    const matched = choices.find(item => item.id === requestedId)
    if (matched) return matched
    const legacy = choices.filter(item => item.legacy_id === requestedId)
    if (legacy.length === 1) return legacy[0]
    return choices.find(item => item.id === 'official') || choices[0]
  }
  const requestedMode = providerMode || 'official'
  return choices.find(item => conflictProviderMode(item) === requestedMode)
    || choices.find(item => item.id === 'official')
    || choices[0]
}

export function conflictProviderRequest(cli, provider) {
  const mode = conflictCliSupportsThirdParty(cli)
    ? conflictProviderMode(provider)
    : 'official'
  return {
    provider_mode: mode,
    provider_id: mode === 'third_party' ? provider?.id || 'custom' : 'official',
  }
}

export function conflictAgentConfigForm(response) {
  const cfg = response?.config || {}
  const clis = response?.clis || []
  const selected = clis.find(item => item.id === cfg.cli_id) || clis[0] || null
  const cliId = selected?.id || cfg.cli_id || ''
  const sameSavedCli = Boolean(selected && cfg.cli_id === selected.id)
  const provider = conflictProviderForCli(
    response?.providers, selected, sameSavedCli ? cfg.provider_id : '', sameSavedCli ? cfg.provider_mode : ''
  )
  const providerMode = conflictProviderMode(provider)
  const allowedEfforts = selected?.reasoning_efforts
  const effortSupported = !Array.isArray(allowedEfforts)
    || (cfg.reasoning_effort && allowedEfforts.includes(cfg.reasoning_effort))
  return {
    cli: cliId,
    provider: provider.id || 'official',
    providerMode,
    model: sameSavedCli ? String(cfg.model || '') : conflictCliDefaultModel(selected),
    effort: effortSupported ? cfg.reasoning_effort || '' : '',
    baseUrl: providerMode === 'third_party' ? cfg.api_base_url || '' : '',
  }
}

export function conflictCliSwitchState(cli, providers) {
  const provider = conflictProviderForCli(providers, cli)
  return {
    provider: provider.id || 'official',
    providerMode: conflictProviderMode(provider),
    model: conflictCliDefaultModel(cli),
    effort: '',
  }
}

export function prHeadLabel(pull) {
  const head = pull?.head || {}
  const base = pull?.base || {}
  const repo = head.repo ? `${head.repo}:` : ''
  return `${repo}${head.ref || '未知分支'} → ${base.ref || 'main'}`
}

export function conflictPrDetailTarget(session) {
  if (!session) return null
  const delivery = Number(session.delivery_pr_number || 0)
  const number = delivery || Number(session.pr_number || 0)
  const url = delivery ? session.delivery_pr_url : session.pr_url
  if (!number || !url) return null
  return {number, repo: session.repo_root || ''}
}

export function conflictPrMergeReady(session, prDialog) {
  const target = conflictPrDetailTarget(session)
  if (!target || !prDialog || Number(prDialog.number) !== target.number) return false
  return conflictReviewable(session)
}

export function conflictBatchLive(owner) {
  return owner?.publish?.status === 'publishing' && owner?.batch?.status !== 'failed'
    || ['processing', 'queued'].includes(owner?.batch?.status)
    || conflictWatching(owner?.batch)
}

function conflictBatchMergedCount(owner) {
  const rows = owner?.batch_summary || []
  return rows.filter(row => {
    const evidence = row?.integration_evidence || {}
    return ['merged', 'already_merged'].includes(evidence.status)
      || ['已合入本机', '已在本地合入', '基线已包含', '已发布'].includes(row?.lifecycle_label)
      || Boolean(row?.merge_commit)
  }).length
}

function conflictBatchVerificationPassed(owner) {
  const batch = owner?.batch || {}
  const verification = owner?.verification || {}
  return verification.status === 'passed'
    || (batch.verification_status === 'passed' && verification.status !== 'invalidated')
}

export function conflictBatchStage(owner) {
  const batch = owner?.batch || {}
  const verification = owner?.verification || {}
  const publish = owner?.publish || {}
  const rows = owner?.batch_summary || []
  const merged = conflictBatchMergedCount(owner)
  const allMerged = rows.length > 0 && merged === rows.length
  const verificationPassed = conflictBatchVerificationPassed(owner)
  const verificationFailed = ['failed', 'blocked', 'manual'].includes(verification.status)
    || verification.status === 'invalidated'
  if (publish.status === 'published' || batch.status === 'completed') {
    return {
      key: 'published', label: '整批已统一发布',
      detail: '目标分支已更新；发布阶段只核对已验证快照，不重复运行固定门禁。',
    }
  }
  if (publish.status === 'publishing') {
    return {
      key: 'publishing', label: '正在统一更新目标分支',
      detail: '固定门禁已通过；现在只发布已验证的集成分支，不重复运行 pytest。',
    }
  }
  if (['failed', 'partial'].includes(publish.status)) {
    return {
      key: 'publishing', label: '批次发布受阻', error: true,
      detail: publish.error || batch.last_error || '已验证的提交和发布记录已保留。',
    }
  }
  if (batch.status === 'waiting_acceptance') {
    return verificationPassed ? {
      key: 'acceptance', label: '等待整批人工验收',
      detail: 'PR 已合入隔离集成分支且固定门禁通过；验收通过前不会更新远端。',
    } : {
      key: 'verification', label: '等待完成固定门禁',
      detail: '整批进入人工验收前必须先通过固定门禁。',
    }
  }
  if (verification.status === 'testing') {
    return {
      key: 'verification', label: '正在运行固定门禁',
      detail: '所有 PR 已进入隔离集成分支；正在验证最终合并树，通过后才进入验收。',
    }
  }
  if (verification.status === 'invalidated') {
    return {
      key: 'verification', label: '固定门禁结果已失效', error: true,
      detail: verification.summary || '基线、PR 或目录树发生变化，需要重新验证。',
    }
  }
  if (verificationFailed) {
    return {
      key: 'verification', label: '固定门禁未通过', error: true,
      detail: verification.summary || '失败日志已交回同一 Agent 修复，修改后需要重新验证。',
    }
  }
  if (batch.status === 'failed') {
    if (allMerged || verification.has_data) {
      return {
        key: 'verification', label: '批次在验证或验收前受阻', error: true,
        detail: batch.last_error || '当前目录树与验证证据已保留，等待继续处理。',
      }
    }
    return {
      key: 'merge', label: '批次合并受阻', error: true,
      detail: batch.last_error || '已保留隔离工作树，等待继续处理。',
    }
  }
  if (batch.status === 'paused') {
    return {
      key: 'paused', label: '批次已暂停',
      detail: batch.last_error || '隔离工作树和已有合并提交已保留，可恢复继续。',
    }
  }
  if (batch.status === 'terminated') {
    return {
      key: 'terminated', label: '批次已终止',
      detail: '已保留隔离集成分支和证据，不会更新目标分支。',
    }
  }
  if (batch.status === 'queued') {
    return {
      key: 'merge', label: '排队等待仓库执行轮次',
      detail: '取得隔离工作区后，由同一个 Agent 合并 PR 并运行固定门禁。',
    }
  }
  if (batch.status === 'watching') {
    return {
      key: 'merge', label: '持续发现新 PR',
      detail: '当前已选 PR 完成隔离合并、固定门禁和人工验收后才会更新目标分支。',
    }
  }
  if (batch.status === 'processing') {
    if (allMerged) {
      return {
        key: 'verification', label: '隔离合并已完成，正在准备固定门禁',
        detail: '正在核对最终合并树；接下来运行完整固定门禁，验收前不会更新远端。',
      }
    }
    return {
      key: 'merge', label: 'Agent 正在隔离集成分支处理 PR',
      detail: rows.length
        ? `已形成 ${merged}/${rows.length} 个独立 merge commit；全部合入后再统一运行固定门禁。`
        : '正在准备隔离集成分支和 PR 合并顺序。',
    }
  }
  return {
    key: 'merge', label: '等待开始批次处理',
    detail: rows.length
      ? 'Agent 将自主决定 PR 合并顺序，全部合入后由平台运行固定门禁。'
      : '等待选择要处理的 PR。',
  }
}

export function conflictBatchSteps(owner) {
  const batch = owner?.batch || {}
  const verification = owner?.verification || {}
  const publish = owner?.publish || {}
  const rows = owner?.batch_summary || []
  const stage = conflictBatchStage(owner)
  const merged = conflictBatchMergedCount(owner)
  const allMerged = rows.length > 0 && merged === rows.length
  const verificationPassed = conflictBatchVerificationPassed(owner)
  const verificationFailed = ['failed', 'blocked', 'manual', 'invalidated'].includes(verification.status)
  const accepted = ['publishing', 'published'].includes(publish.status) || batch.status === 'completed'
  const published = publish.status === 'published' || batch.status === 'completed'
  const mergeState = allMerged ? 'done'
    : stage.key === 'merge' && stage.error ? 'error'
      : stage.key === 'merge' ? 'active' : 'pending'
  const verificationState = verificationPassed ? 'done'
    : verificationFailed || (stage.key === 'verification' && stage.error) ? 'error'
      : stage.key === 'verification' ? 'active' : 'pending'
  return [
    {
      key: 'merge', label: '隔离合并', state: mergeState,
      detail: rows.length ? `${merged}/${rows.length} 个 PR 已形成独立 merge commit` : '等待 PR',
    },
    {
      key: 'verification', label: '固定门禁', state: verificationState,
      detail: verificationPassed ? '整批固定门禁已通过'
        : verificationFailed ? '未通过或结果失效，需重新验证'
          : stage.key === 'verification' ? '正在验证最终合并树'
            : '合并完成后自动运行',
    },
    {
      key: 'acceptance', label: '人工验收',
      state: accepted ? 'done' : stage.key === 'acceptance' ? 'active' : 'pending',
      detail: accepted ? '整批已验收' : stage.key === 'acceptance' ? '验收前不更新远端' : '门禁通过后人工确认',
    },
    {
      key: 'publish', label: '统一发布',
      state: published ? 'done'
        : ['failed', 'partial'].includes(publish.status) ? 'error'
          : stage.key === 'publishing' ? 'active' : 'pending',
      detail: published ? '目标分支已更新'
        : ['failed', 'partial'].includes(publish.status) ? '发布受阻，记录已保留'
          : stage.key === 'publishing' ? '只发布已验证的提交'
            : '验收通过后执行',
    },
  ]
}

export function createConflictAgent(React, glass, Choice, request, githubRequest) {
  const h = React.createElement
  const {useEffect, useRef, useState} = React
  const {Button} = glass
  const ConflictChat = createConflictChat(React, glass, request)
  const ConflictTestTriage = createConflictTestTriage(React, Button)
  const GitHubPR = githubRequest
    ? createGitHubPR(React, glass, githubRequest, Choice)
    : null
  const ConfirmDialog = createConfirmDialog(React, glass)
  const useConfirmDialog = createConfirmController(
    typeof React.useCallback === 'function' ? React : {...React, useCallback: fn => fn},
    ConfirmDialog
  )
  const packSession = res => ({
    ...(res?.session || res || {}),
    batch_summary: res?.batch_summary ?? res?.session?.batch_summary ?? [],
    triage: res?.triage ?? res?.session?.triage ?? null,
    messages: res?.messages || res?.session?.messages || [],
    events: res?.events || res?.session?.events || [],
  })
  return function ConflictAgent({
    projectRepo = '',
    initialRequirementId, onConsumedRequirement, initialSessionId, onConsumedSession,
    sessionIndex: {sessions: allSessions, refresh, remove: removeSessions, problem: listError},
  }) {
    const [confirm, confirmDialog] = useConfirmDialog()
    const [panel, setPanel] = useState('')
    const [mode, setMode] = useState('remote')
    const local = mode === 'local'
    const [localRepo, setLocalRepo] = useState('')
    const [trees, setTrees] = useState([])
    const [target, setTarget] = useState('')
    const [sources, setSources] = useState([])
    const [scan, setScan] = useState(0)
    const [scanning, setScanning] = useState(false)
    const sessions = allSessions.filter(item => local
      ? item.source_kind === 'local_worktree' && [projectRepo, localRepo].some(repo =>
        repo && conflictRepoKey(item.repo_root) === conflictRepoKey(repo))
      : item.source_kind !== 'local_worktree')
    const [detail, setDetail] = useState(null)
    const hasSessions = !!detail || sessions.length > 0
    const mergePanel = local ? 'worktrees' : 'pulls'
    const openPanel = panel || (hasSessions ? '' : mergePanel)
    const [config, setConfig] = useState({clis: [], providers: []})
    const [pulls, setPulls] = useState([])
    const pullRepo = projectRepo.trim()
    const currentRepo = useRef(pullRepo)
    const pullRequest = useRef(0)
    const [pullRepoLabel, setPullRepoLabel] = useState('')
    const [selectedPulls, setSelectedPulls] = useState([])
    const [picker, setPicker] = useState(null)
    const [pullError, setPullError] = useState('')
    const [pullBusy, setPullBusy] = useState(false)
    const [repoLock, setRepoLock] = useState(null)
    const [repoLockError, setRepoLockError] = useState('')
    const [repoLockBusy, setRepoLockBusy] = useState(false)
    const [repoLockActor, setRepoLockActor] = useState('')
    const [repoLockReason, setRepoLockReason] = useState('')
    const [batchBusy, setBatchBusy] = useState(false)
    const [watchNewPrs, setWatchNewPrs] = useState(false)
    const [autoPublishAfterMerge, setAutoPublishAfterMerge] = useState(false)
    const [skipVerification, setSkipVerification] = useState(false)
    const [pending, setPending] = useState(null)
    const [pollError, setPollError] = useState('')
    const [selectedId, setSelectedId] = useState('')
    const [showArchived, setShowArchived] = useState(false)
    const configCollapse = useJellyCollapse(React, openPanel === 'config')
    const pullsCollapse = useJellyCollapse(React, openPanel === 'pulls')
    const repoLockCollapse = useJellyCollapse(React, openPanel === 'repoLock')
    const archivedCollapse = useJellyCollapse(React, showArchived)
    const [batchDetail, setBatchDetail] = useState(null)
    const [agentDetail, setAgentDetail] = useState(null)
    const [batchReturnText, setBatchReturnText] = useState('')
    const [batchActionBusy, setBatchActionBusy] = useState(false)
    const [prDialog, setPrDialog] = useState(null)
    const [prStatus, setPrStatus] = useState(null)
    const prLoad = useRef(0)
    const selection = useRef(0)
    const loading = useRef(null)
    const detailPane = useRef(null)
    const detailIdRef = useRef('')
    const revealResult = useRef(false)
    const [error, setError] = useState('')
    const [notice, setNotice] = useState('')
    const [cli, setCli] = useState('')
    const [provider, setProvider] = useState('')
    const [model, setModel] = useState('')
    const [effort, setEffort] = useState('')
    const [manual, setManual] = useState(false)
    const [refreshing, setRefreshing] = useState(false)
    const [baseUrl, setBaseUrl] = useState('')
    const [apiKey, setApiKey] = useState('')
    const [clearKey, setClearKey] = useState(false)
    const [autoTest, setAutoTest] = useState(true)
    const [autoPush, setAutoPush] = useState(true)
    const [reviewLockMinutes, setReviewLockMinutes] = useState(10)
    const [repairRounds, setRepairRounds] = useState(8)
    const [repairMinutes, setRepairMinutes] = useState(90)
    const [autoCleanup, setAutoCleanup] = useState(false)
    const [batchCleanup, setBatchCleanup] = useState(null)
    const cleanupEnabled = batchCleanup ?? Boolean(autoCleanup || watchNewPrs)
    const [drafts, setDrafts] = useState({})
    const [batchInstruction, setBatchInstruction] = useState('')
    const [busy, setBusy] = useState(false)
    const [stopping, setStopping] = useState(false)
    const [merging, setMerging] = useState(false)
    const [launching, setLaunching] = useState(false)
    const [launchState, setLaunchState] = useState(null)
    const [sessionMaintenance, setSessionMaintenance] = useState(null)
    const [infoPanel, setInfoPanel] = useState('auto')
    const [infoAutoKey, setInfoAutoKey] = useState('')
    const [infoSessionId, setInfoSessionId] = useState('')
    const [bulkSelected, setBulkSelected] = useState([])
    const [bulkBusy, setBulkBusy] = useState(false)
    const [bulkResult, setBulkResult] = useState(null)
    const [lockBusy, setLockBusy] = useState(false)
    const [actor, setActor] = useState('')
    const [reason, setReason] = useState('')
    const [followupBusy, setFollowupBusy] = useState(false)
    const currentCli = config.clis?.find(item => item.id === cli) || config.clis?.[0]
    const providerChoices = conflictProviderChoices(config.providers, currentCli)
    const currentProvider = conflictProviderForCli(config.providers, currentCli, provider)
    const providerRequest = conflictProviderRequest(currentCli, currentProvider)

    const fetchSessionRecord = async id => {
      const value = packSession(await request(
        `/conflict-agents/sessions/${encodeURIComponent(id)}`
      ))
      const agentId = value.batch?.agent_session_id || ''
      if (!agentId) return {value, batchDetail: null, agentDetail: null}
      const [owner, agent] = await Promise.all([
        request(`/conflict-agents/batches/${encodeURIComponent(value.batch.id)}`),
        request(`/conflict-agents/sessions/${encodeURIComponent(agentId)}`),
      ])
      return {value, batchDetail: owner, agentDetail: packSession(agent)}
    }

    const load = async (id, reveal = false, followBatch = false) => {
      const version = ++selection.current
      loading.current = version
      setPollError('')
      setError('')
      try {
        const loaded = await fetchSessionRecord(id)
        const {value, batchDetail: owner, agentDetail: agent} = loaded
        if (version !== selection.current) return
        const next = value.batch?.current_session_id
        if (followBatch && !value.batch?.agent_session_id && next && next !== value.id) {
          return load(next, reveal)
        }
        revealResult.current = reveal
        setMode(value.source_kind === 'local_worktree' ? 'local' : 'remote')
        setDetail(value)
        setBatchDetail(owner)
        setAgentDetail(agent)
        setPicker(prev => prev?.batchId === value.batch?.id ? prev : null)
        setSelectedId(value.id)
        setPanel('')
        setActor('')
        setReason('')
      } catch (problem) {
        if (version === selection.current) setError(problem.message)
      } finally {
        if (loading.current === version) loading.current = null
      }
    }
    const createFollowup = async fingerprint => {
      const id = detail.id
      setFollowupBusy(true)
      setError('')
      try {
        await request(`/conflict-agents/sessions/${encodeURIComponent(id)}/failures/${encodeURIComponent(fingerprint)}/followup`, {
          method: 'POST',
        })
        const fresh = packSession(await request(`/conflict-agents/sessions/${encodeURIComponent(id)}`))
        setDetail(current => current?.id === id ? fresh : current)
      } catch (err) {
        setError(err.message)
      } finally {
        setFollowupBusy(false)
      }
    }
    useEffect(() => {
      currentRepo.current = pullRepo
      if (local) {
        selection.current++
        setSelectedId('')
        setDetail(null)
        setPanel('')
        setBulkSelected([])
      }
      setPicker(null)
      setPulls([])
      setPullRepoLabel('')
      setSelectedPulls([])
      setBatchInstruction('')
      setBatchCleanup(null)
      setWatchNewPrs(false)
      setAutoPublishAfterMerge(false)
      setSkipVerification(false)
      setPullError('')
      setPullBusy(false)
      setRepoLock(null)
      setRepoLockError('')
      setRepoLockActor('')
      setRepoLockReason('')
      return () => {
        currentRepo.current = ''
        pullRequest.current++
      }
    }, [pullRepo])

    const switchMode = next => {
      if (next === mode || batchBusy || merging || busy) return
      selection.current++
      pullRequest.current++
      setMode(next)
      setPanel('')
      setSelectedId('')
      setDetail(null)
      setPicker(null)
      setPrDialog(null)
      setPullBusy(false)
      setBulkSelected([])
      setBulkResult(null)
      setError('')
      setPollError('')
      setNotice('')
    }

    useEffect(() => {
      if (!local) return
      setSources([])
      setTrees([])
      setLocalRepo('')
      setTarget('')
      if (!pullRepo) {
        setScanning(false)
        return
      }
      let live = true
      setScanning(true)
      setError('')
      request(`/conflict-agents/local/worktrees?repo=${encodeURIComponent(pullRepo)}`).then(data => {
        if (!live) return
        const options = data.worktrees || []
        setLocalRepo(data.repo)
        setTrees(options)
        setTarget((options.find(item => item.branch === 'main') || options[0])?.branch || '')
      }).catch(problem => live && setError(problem.message))
        .finally(() => live && setScanning(false))
      return () => { live = false }
    }, [local, pullRepo, scan])

    const refreshPulls = async () => {
      if (local || !pullRepo || currentRepo.current !== pullRepo) return
      const version = ++pullRequest.current
      setPullBusy(true)
      setPullError('')
      try {
        const data = await request(`/conflict-agents/pulls?repo=${encodeURIComponent(pullRepo)}`)
        if (version !== pullRequest.current) return
        setPulls(data.pulls || [])
        setPullRepoLabel(data.repository?.full_name || data.repo || '')
        setSelectedPulls(ids => ids.filter(id => (data.pulls || []).some(pull => pull.number === id)))
        return data
      } catch (problem) {
        if (version === pullRequest.current) setPullError(problem.message)
      } finally {
        if (version === pullRequest.current) setPullBusy(false)
      }
    }
    const loadRepoLock = async () => {
      const repo = pullRepo
      if (!repo || currentRepo.current !== repo) {
        setRepoLock(null)
        return
      }
      setRepoLockBusy(true)
      setRepoLockError('')
      try {
        const value = await request(`/conflict-agents/repo-lock?repo=${encodeURIComponent(repo)}`)
        if (currentRepo.current === repo) setRepoLock(value)
      } catch (problem) {
        if (currentRepo.current === repo) setRepoLockError(problem.message)
      } finally {
        if (currentRepo.current === repo) setRepoLockBusy(false)
      }
    }
    const reloadModels = async () => {
      setRefreshing(true)
      try {
        const next = await request('/conflict-agents/config')
        const clis = next.clis || []
        const selected = clis.find(item => item.id === cli) || clis[0] || null
        setConfig(prev => ({...prev, clis, providers: next.providers || prev.providers}))
        if (selected?.id && selected.id !== cli) {
          const switched = conflictCliSwitchState(selected, next.providers || config.providers)
          setCli(selected.id)
          setProvider(switched.provider)
          setModel(switched.model)
          setEffort(switched.effort)
          if (switched.providerMode !== 'third_party') {
            setBaseUrl('')
            setApiKey('')
            setClearKey(false)
          }
        } else if (selected) {
          const nextProvider = conflictProviderForCli(
            next.providers || config.providers, selected, currentProvider?.id, providerRequest.provider_mode
          )
          setProvider(nextProvider.id)
          if (conflictProviderMode(nextProvider) !== 'third_party') {
            setApiKey('')
            setClearKey(false)
          }
          if (effort && !(selected.reasoning_efforts || []).includes(effort)) setEffort('')
        }
        setNotice('模型列表已刷新')
        setTimeout(() => setNotice(''), 2500)
        setError('')
      } catch (problem) {
        setError(problem.message)
      } finally {
        setRefreshing(false)
      }
    }

    useEffect(() => {
      if (openPanel === 'repoLock') loadRepoLock()
    }, [openPanel, pullRepo])

    useEffect(() => {
      request('/conflict-agents/config').then(c => {
        const cfg = c.config || {}
        const form = conflictAgentConfigForm(c)
        setConfig(c)
        setCli(form.cli)
        setProvider(form.provider)
        setModel(form.model)
        setEffort(form.effort)
        setBaseUrl(form.baseUrl)
        setApiKey('')
        setClearKey(false)
        setAutoTest(cfg.auto_test ?? true)
        setAutoPush(cfg.auto_commit_push ?? true)
        setReviewLockMinutes(cfg.review_lock_minutes ?? 10)
        setRepairRounds(cfg.repair_rounds ?? 8)
        setRepairMinutes(cfg.repair_minutes ?? 90)
        setAutoCleanup(cfg.auto_cleanup_worktree ?? false)
      }).catch(problem => setError(problem.message))
    }, [])

    useEffect(() => {
      if (!initialRequirementId) return
      let live = true
      const version = ++selection.current
      request(
        `/conflict-agents/from-requirement/${encodeURIComponent(initialRequirementId)}`,
        {method: 'POST', body: '{}'}
      ).then(async value => {
        if (!live || version !== selection.current) return
        const session = packSession(value)
        setMode('remote')
        setSelectedId(session.id)
        setDetail(session)
        await refresh()
        onConsumedRequirement?.()
      }).catch(problem => live && setError(problem.message))
      return () => { live = false }
    }, [initialRequirementId])

    useEffect(() => {
      if (initialSessionId) load(initialSessionId, true).then(onConsumedSession)
    }, [initialSessionId])

    useEffect(() => {
      if (!revealResult.current) return
      revealResult.current = false
      detailPane.current?.focus({preventScroll: true})
      detailPane.current?.scrollIntoView({block: 'start'})
    }, [detail])
    useEffect(() => {
      detailIdRef.current = detail?.id || ''
    }, [detail?.id])

    const executing = running(detail?.status)
    const batch = detail?.batch
    const listed = sessions.find(item => item.id === selectedId)
    const processing = batch?.status === 'processing'
    const watching = batchDetail ? conflictBatchLive(batchDetail)
      : conflictLive(detail) || conflictLive(agentDetail) || conflictLive(listed)
    useEffect(() => {
      if (!selectedId || !watching || batchBusy || merging || busy) return
      let live = true
      let timer
      let delay = executing || processing ? 1500 : 3000
      const poll = async () => {
        if (loading.current === selection.current) {
          timer = setTimeout(poll, 1500)
          return
        }
        const version = selection.current
        try {
          let loaded = await fetchSessionRecord(selectedId)
          let value = loaded.value
          if (!live) return
          const next = value.batch?.current_session_id
          if (version === selection.current && !value.batch?.agent_session_id
            && next && next !== selectedId
            && batch?.current_session_id === selectedId) {
            loaded = await fetchSessionRecord(next)
            value = loaded.value
          }
          if (live && version === selection.current) {
            setPollError('')
            if (value.id !== selectedId) {
              selection.current++
              setSelectedId(value.id)
              setActor('')
              setReason('')
            }
            setDetail(value)
            setBatchDetail(loaded.batchDetail)
            if (loaded.batchDetail?.publish?.status === 'published') setError('')
            setAgentDetail(loaded.agentDetail)
            delay = running(value.status) || value.batch?.status === 'processing' ? 1500 : 3000
            const done = loaded.batchDetail ? !conflictBatchLive(loaded.batchDetail) : !conflictLive(value)
            if (done || value.id !== selectedId) {
              await refresh()
              if (value.batch && pulls.length) await refreshPulls()
              return
            }
          }
        } catch (problem) {
          if (live && version === selection.current) setPollError(problem.message)
        }
        if (live) timer = setTimeout(poll, delay)
      }
      poll()
      return () => { live = false; clearTimeout(timer) }
    }, [selectedId, watching, processing, batch?.current_session_id, batchBusy, merging, busy])

    const save = async (showNotice = true) => {
      setError('')
      const body = {
        cli_id: cli,
        ...providerRequest,
        model,
        reasoning_effort: effort,
        auto_test: local ? undefined : autoTest,
        auto_commit_push: local ? undefined : autoPush,
        review_lock_minutes: local ? undefined : reviewLockMinutes,
        repair_rounds: repairRounds,
        repair_minutes: repairMinutes,
        auto_cleanup_worktree: local ? undefined : autoCleanup,
        auto_merge_pr: local ? undefined : false,
      }
      if (providerRequest.provider_id === 'custom') {
        body.api_base_url = baseUrl
        body.clear_api_key = clearKey
        if (apiKey) body.api_key = apiKey
      }
      const res = await request('/conflict-agents/config', {
        method: 'PUT',
        body: JSON.stringify(body),
      })
      setConfig(prev => ({...prev, ...res, config: res.config || prev.config}))
      setApiKey('')
      setClearKey(false)
      if (showNotice) {
        setNotice('配置已保存')
        setTimeout(() => setNotice(''), 2500)
      }
      return res
    }
    const saveClick = async () => {
      try {
        await save()
      } catch (problem) {
        setError(problem.message)
      }
    }
    const togglePull = (number, checked) => {
      setSelectedPulls(ids => checked
        ? [...new Set([...ids, number])]
        : ids.filter(id => id !== number))
    }
    const destination = trees.find(item => item.branch === target)
    const startLocal = async () => {
      if (!sources.length || !destination || destination.reason || batchBusy || scanning) return
      const version = selection.current
      if (!await confirm({
        title: '确认本机试合并',
        message: `${sources.join('、')} → ${target}\n将在独立工作树中尝试合并并执行项目测试，需要时调用 ${cli} 解决冲突。验证后仅创建本机候选提交，每条都等你验收，不推送。\n${destination.path || '目标未检出，仅更新本地分支引用'}`,
        confirmLabel: '开始试合并',
      }) || currentRepo.current !== pullRepo || selection.current !== version) return
      setBatchBusy(true)
      setError('')
      let first
      try {
        await save(false)
        for (const source of sources) {
          if (currentRepo.current !== pullRepo || selection.current !== version) break
          const item = trees.find(tree => tree.branch === source)
          const result = await request('/conflict-agents/local', {
            method: 'POST',
            body: JSON.stringify({repo: pullRepo, source, source_sha: item.head, target, confirm: true}),
          })
          first ||= result.session_id
          setSources(list => list.filter(branch => branch !== source))
        }
        if (first && currentRepo.current === pullRepo && version === selection.current) await load(first, true)
      } catch (problem) {
        setError((first ? '部分工作树已加入队列。' : '') + problem.message)
      } finally {
        setBatchBusy(false)
        await refresh()
      }
    }
    const startBatch = async () => {
      const instruction = batchInstruction.trim()
      const fromInstruction = !selectedPulls.length && !!instruction
      if (current || !pullRepo || currentRepo.current !== pullRepo
        || (!selectedPulls.length && !watchNewPrs && !fromInstruction) || batchBusy || pullBusy) return
      const version = selection.current
      setBatchBusy(true)
      setError('')
      try {
        let ordered = [...selectedPulls]
        let expectedHeads
        if (fromInstruction) {
          const data = await refreshPulls()
          if (!data || currentRepo.current !== pullRepo) return
          const planned = conflictInstructionPulls(instruction, data.pulls || [])
          ordered = planned.map(pull => pull.number)
          expectedHeads = Object.fromEntries(planned.map(pull => [pull.number, pull.head.sha]))
          const scope = ordered.map(number => '#' + number).join(' → ')
          if (!await confirm({
            title: `${modes.manual} · ${planned.length} 条 PR`,
            message: `${data.repository?.full_name || pullRepo} → main\n${scope}\n`
              + '将由同一个 Agent 在隔离集成分支内合并多个 PR、解决冲突并完成固定门禁。'
              + '先在本地完成整批合并和验证。人工验收通过后才统一更新远端。'
              + (autoPublishAfterMerge && !skipVerification
                ? '已选择“合并后直接发布”：验证通过且远端基线未变化时将自动 fast-forward 发布。'
                : '')
              + (watchNewPrs ? '持续发现后续 PR 已开启。' : ''),
            confirmLabel: '开始整批处理',
          }) || currentRepo.current !== pullRepo || selection.current !== version) return
        }
        if (skipVerification) {
          if (!await confirm({
            title: '确认跳过验证',
            message: '将跳过快速验证与完整固定门禁，批次会标记为“未验证”，且不会自动发布。'
              + '之后如人工验收通过，仍会按已验证的集成分支更新远端。',
            confirmLabel: '跳过验证并继续',
          }) || currentRepo.current !== pullRepo || selection.current !== version) return
        }
        await save(false)
        if (currentRepo.current !== pullRepo) return
        const result = await request('/conflict-agents/batches', {
          method: 'POST',
          body: JSON.stringify({
            repo: pullRepo,
            pr_numbers: ordered,
            merge_mode: 'manual',
            instruction,
            expected_heads: expectedHeads,
            auto_cleanup_worktree: false,
            cli_id: cli,
            ...providerRequest,
            model,
            reasoning_effort: effort,
            watch_new_prs: watchNewPrs,
            parallel_prepare: true,
            auto_publish: autoPublishAfterMerge && !skipVerification,
            skip_verification: skipVerification,
            confirm_skip_verification: skipVerification,
          }),
        })
        if (currentRepo.current !== pullRepo) return refresh()
        setSelectedPulls([])
        setBatchInstruction('')
        setBatchCleanup(null)
        setWatchNewPrs(false)
        setAutoPublishAfterMerge(false)
        setSkipVerification(false)
        setNotice(`已创建一个批次 · ${ordered.length} 条 PR · 同一 Agent 处理`
          + (watchNewPrs ? ' · 持续发现后续 PR' : ''))
        setTimeout(() => setNotice(''), 5000)
        const first = result.session_id || result.batch?.current_session_id || result.sessions?.[0]?.id || result.agent_session_id
        if (first && version === selection.current) await load(first, false, true)
        await Promise.all([refresh(), refreshPulls()])
      } catch (problem) {
        setError(problem.message)
      } finally {
        setBatchBusy(false)
      }
    }
    const appendSelectedToBatch = async () => {
      const target = batch
      if (!canAppend || !picking || !appendNumbers.length || pullBusy || pullError || batchBusy || batchActionBusy) return
      const version = selection.current
      const expectedHeads = Object.fromEntries(appendNumbers.map(number => [number, picker.heads[number]]))
      setBatchBusy(true)
      setError('')
      try {
        const result = await request(`/conflict-agents/batches/${encodeURIComponent(target.id)}/pulls`, {
          method: 'POST',
          body: JSON.stringify({
            pr_numbers: appendNumbers,
            expected_heads: expectedHeads,
          }),
        })
        const added = result.added?.length || 0
        await refresh()
        if (currentRepo.current !== pullRepo || version !== selection.current) return
        const existing = appendNumbers.length - added
        setPicker(null)
        setNotice(added
          ? `已将 ${added} 条 PR 加入当前批次${existing ? `，${existing} 条原本就在批次中` : ''}`
            + (target.agent_session_id ? ' · 由 Agent 决定合并顺序'
              : ` · 追加顺序 ${appendNumbers.map(number => '#' + number).join(' → ')}`)
          : '所选 PR 已全部在当前批次中')
        setTimeout(() => setNotice(''), 5000)
        await load(selectedId)
      } catch (problem) {
        setError(problem.message)
      } finally {
        setBatchBusy(false)
      }
    }
    const removePullFromBatch = async row => {
      const target = detail?.batch
      const number = Number(row?.pr_number || 0)
      if (!target || !number || batchBusy || merging || busy
        || ['terminated', 'completed'].includes(target.status)) return
      const version = selection.current
      if (!await confirm({
        title: `将 PR #${number} 移出批次`,
        message: `确定将 PR #${number} 移出当前批次？移出后会话会从列表收起，`
          + '可在「已归档」中恢复；对话、分支和 PR 工作树都会保留，'
          + '持续发现不会自动重新加入，需要时可手动重新添加。',
        confirmLabel: '移出批次',
        cancelLabel: '取消',
        danger: true,
      })) return
      if (version !== selection.current || detail?.batch?.id !== target.id) return
      const removeCurrent = detail?.id === row.id
      setBatchBusy(true)
      setError('')
      try {
        const result = await request(
          `/conflict-agents/batches/${encodeURIComponent(target.id)}/pulls/${number}`,
          {method: 'DELETE'},
        )
        setSelectedPulls(ids => ids.filter(id => id !== number))
        setNotice(`已将 PR #${number} 移出批次并从列表收起，对话、分支与工作树均已保留`)
        setTimeout(() => setNotice(''), 5000)
        if (version === selection.current) {
          const nextId = result.session_id || result.batch?.current_session_id
            || (removeCurrent ? '' : detail.id)
          if (nextId) await load(nextId, false, true)
          else {
            selection.current++
            setDetail(null)
            setSelectedId('')
          }
        }
        await Promise.all([refresh(), refreshPulls()])
      } catch (problem) {
        if (version === selection.current) setError(problem.message)
      } finally {
        setBatchBusy(false)
      }
    }
    const stopWatching = async () => {
      const target = detail?.batch
      if (!target?.watch_new_prs || batchBusy) return
      const version = selection.current
      if (!await confirm({
        title: '取消持续发现后续 PR',
        message: '取消后不再自动发现并加入后续新 PR；当前批次已经加入的 PR 会继续处理，'
          + '仍可手动添加指定 PR。',
        confirmLabel: '取消持续发现',
        cancelLabel: '返回',
      })) return
      if (version !== selection.current || detail?.batch?.id !== target.id) return
      setBatchBusy(true)
      setError('')
      try {
        const result = await request(
          `/conflict-agents/batches/${encodeURIComponent(target.id)}/watch`,
          {method: 'DELETE'},
        )
        setNotice('已取消持续发现后续 PR，后续新 PR 不会再自动加入当前批次')
        setTimeout(() => setNotice(''), 5000)
        if (version === selection.current) {
          if (target.agent_session_id) await load(target.agent_session_id)
          else if (result.session_id) await load(result.session_id, false, true)
          else setDetail(prev => prev ? {...prev, batch: result.batch} : prev)
        }
        await Promise.all([refresh(), refreshPulls()])
      } catch (problem) {
        if (version === selection.current) setError(problem.message)
      } finally {
        setBatchBusy(false)
      }
    }
    const control = async action => {
      if (batchBusy || merging || !actions[batch.status]?.includes(action)) return
      if (action === 'terminate' && !await confirm({
        title: '终止整个批次',
        message: '终止整个批次？' + (batch.auto_cleanup_worktree
          ? '将清理空闲的 PR 工作树，之后仍可恢复并重建。仅撤销与验证快照完全一致的未完成合并，保留分支和恢复引用。'
          : '保留工作树与处理进度，之后可恢复批次或单独清理。'),
        confirmLabel: '终止批次',
        cancelLabel: '取消',
        danger: true,
      })) return
      if (action === 'skip' && !await confirm({
        title: '跳过当前 PR',
        message: `跳过当前 PR #${detail.pr_number} 并继续批次？`
          + (batch.auto_cleanup_worktree ? '将尝试清理该 PR 的干净工作树，保留分支和提交。' : ''),
        confirmLabel: '跳过',
        cancelLabel: '取消',
      })) return
      const version = ++selection.current
      setBatchBusy(true)
      setError('')
      try {
        const result = await request(`/conflict-agents/batches/${encodeURIComponent(batch.id)}/${action}`,
          {method: 'POST', body: '{}'})
        setPending(processing && result.batch.status === 'processing' ? {id: batch.id, action} : null)
        if (version === selection.current) {
          setDetail(prev => ({...prev, batch: result.batch}))
          await load(result.session_id || result.batch.current_session_id || detail.id, false, true)
        }
        await Promise.all([refresh(), refreshPulls()])
      } catch (problem) {
        if (version === selection.current) setError(problem.message)
      } finally {
        setBatchBusy(false)
      }
    }
    const selectedBatchOwner = batchDetail?.batch?.id || ''
    const batchAgentId = batchDetail?.agent_session_id || agentDetail?.id || ''
    const reloadBatchView = async (targetId = '') => {
      const next = selectedId || targetId
      await load(next, false, false)
      await refresh()
    }
    const acceptSelectedBatch = async () => {
      if (!selectedBatchOwner || batchActionBusy) return
      if (!await confirm({
        title: '整批验收通过并统一更新远端',
        message: '确认整批验收通过？通过后才会把已验证的隔离集成分支一次性更新到远端目标分支，所有 PR 随独立 merge commit 一起生效。',
        confirmLabel: '验收并统一更新远端',
        cancelLabel: '再看看',
      })) return
      setBatchActionBusy(true)
      setError('')
      try {
        const result = await request(
          `/conflict-agents/batches/${encodeURIComponent(selectedBatchOwner)}/accept`,
          {method: 'POST', body: JSON.stringify({method: 'merge'})},
        )
        setBatchDetail(result)
        setNotice('整批验收通过，已验证的集成分支已统一更新到远端目标分支')
        setTimeout(() => setNotice(''), 5000)
        await reloadBatchView(batchAgentId)
      } catch (problem) {
        await reloadBatchView(batchAgentId)
        setError(problem.message)
      } finally {
        setBatchActionBusy(false)
      }
    }
    const returnSelectedBatch = async () => {
      if (!selectedBatchOwner || batchActionBusy) return
      const instruction = batchReturnText.trim()
      if (!instruction) {
        setError('请填写整批退回说明，让同一 Agent 知道需要修正什么。')
        return
      }
      setBatchActionBusy(true)
      setError('')
      try {
        const result = await request(
          `/conflict-agents/batches/${encodeURIComponent(selectedBatchOwner)}/return`,
          {method: 'POST', body: JSON.stringify({instruction})},
        )
        setBatchDetail(result)
        setBatchReturnText('')
        setNotice('已整批退回，同一 Agent 将继续处理')
        setTimeout(() => setNotice(''), 5000)
        await reloadBatchView(batchAgentId)
      } catch (problem) {
        setError(problem.message)
      } finally {
        setBatchActionBusy(false)
      }
    }
    const controlSelectedBatch = async action => {
      if (!selectedBatchOwner || batchActionBusy) return
      if (action === 'terminate' && !await confirm({
        title: '终止整个批次',
        message: '终止整个批次？隔离集成分支和已完成提交会保留，之后可从检查点恢复。',
        confirmLabel: '终止批次',
        cancelLabel: '取消',
        danger: true,
      })) return
      setBatchActionBusy(true)
      setError('')
      try {
        const result = await request(
          `/conflict-agents/batches/${encodeURIComponent(selectedBatchOwner)}/${action}`,
          {method: 'POST', body: '{}'},
        )
        setNotice(result.batch?.publish_state === 'published' ? '已从断点完成整批发布' : `批次已${action === 'pause' ? '暂停' : action === 'resume' ? '恢复' : action === 'retry' ? '重新排队' : '终止'}`)
        setTimeout(() => setNotice(''), 5000)
        await reloadBatchView(result.session_id || batchAgentId)
      } catch (problem) {
        setError(problem.message)
      } finally {
        setBatchActionBusy(false)
      }
    }
    const runBatchAgent = async () => {
      const id = batchAgentId
      const instruction = (drafts[id] || '').trim()
      if (!id || !instruction || batchActionBusy) return
      setBatchActionBusy(true)
      setError('')
      try {
        await request(
          `/conflict-agents/sessions/${encodeURIComponent(id)}/run`,
          {method: 'POST', body: JSON.stringify({instruction})},
        )
        setDrafts(prev => ({...prev, [id]: ''}))
        await reloadBatchView(id)
      } catch (problem) {
        setError(problem.message)
      } finally {
        setBatchActionBusy(false)
      }
    }
    const stopBatchAgent = async () => {
      if (!batchAgentId) return
      try {
        await request(
          `/conflict-agents/sessions/${encodeURIComponent(batchAgentId)}/cancel`,
          {method: 'POST', body: '{}'},
        )
        await reloadBatchView(batchAgentId)
      } catch (problem) {
        setError(problem.message)
      }
    }
    const run = async () => {
      const id = detail.id
      const instruction = (drafts[id] || '').trim()
      if (busy || merging || (running(detail.status) && !instruction)) return
      const command = /^(?:请)?(暂停|终止)(?:批次)?[。！!]*$/.exec(instruction)
      if (command && batch?.current_session_id === id) {
        const action = command[1] === '暂停' ? 'pause' : 'terminate'
        if (actions[batch.status]?.includes(action)) await control(action)
        return
      }
      const version = selection.current
      setBusy(true)
      setLaunchState(null)
      setError('')
      try {
        const result = await request(`/conflict-agents/sessions/${encodeURIComponent(id)}/run`, {
          method: 'POST',
          body: JSON.stringify({
            cli_id: cli,
            ...providerRequest,
            model,
            reasoning_effort: effort,
            instruction,
          }),
        })
        setDrafts(prev => ({...prev, [id]: ''}))
        if (version === selection.current) {
          setDetail(prev => prev?.id === id ? {
            ...prev,
            status: result.status || prev.status,
            events: result.events || prev.events,
            pending_messages: result.pending_messages || prev.pending_messages || [],
          } : prev)
          if (result.progress_reply || result.followup) {
            setNotice(result.progress_reply || '补充消息已提交，将在当前步骤的安全点生效')
            setTimeout(() => setNotice(''), 3500)
          }
        }
        await refresh()
      } catch (problem) {
        setError(problem.message)
      } finally {
        setBusy(false)
      }
    }
    const launchCandidate = async () => {
      if (!detail || launching || busy || merging || running(detail.status)) return
      const id = detail.id
      const version = selection.current
      setLaunching(true)
      setError('')
      try {
        const value = await request(
          `/conflict-agents/sessions/${encodeURIComponent(id)}/launch`,
          {method: 'POST', body: '{}'},
        )
        const url = conflictCandidateUrl(value?.url)
        const message = value?.message || '候选版本已启动'
        if (version === selection.current) {
          setLaunchState({sessionId: id, message, url})
        }
        setNotice(message)
        setTimeout(() => setNotice(''), 5000)
        if (url && typeof window !== 'undefined' && typeof window.open === 'function') {
          window.open(url, '_blank', 'noopener,noreferrer')
        }
      } catch (problem) {
        setError(problem.message)
      } finally {
        setLaunching(false)
      }
    }
    const lock = detail?.lock
    const repoLockInfo = repoLock?.lock
    const lockRequest = async action => {
      const id = detail.id
      const version = selection.current
      const url = `/conflict-agents/sessions/${encodeURIComponent(id)}/lock`
      const title = action === 'release' ? '手动释放' : '接管并重新处理'
      if (action && !await confirm({
        title,
        message: `确认${title} PR #${lock.pr || '?'} 的仓库锁？旧执行将失效。\n操作者：${actor}\n原因：${reason}`,
        confirmLabel: title,
        cancelLabel: '取消',
        danger: true,
      })) return
      setLockBusy(true)
      setError('')
      try {
        if (action) {
          await request(`${url}/${action}`, {
            method: 'POST',
            body: JSON.stringify({oid: lock.oid, actor: actor.trim(), reason: reason.trim(), confirm: true}),
          })
          setReason('')
          if (version === selection.current) await load(id)
          await refresh()
        } else {
          const value = await request(url)
          setDetail(prev => prev?.id === id ? {...prev, lock: value.lock} : prev)
        }
      } catch (problem) {
        setError(problem.message)
      } finally {
        setLockBusy(false)
      }
    }
    const releaseRepoLock = async () => {
      const repo = pullRepo
      const info = repoLock?.lock
      if (!info || !repo || repoLockBusy) return
      if (!await confirm({
        title: '手动释放失联仓库锁',
        message: `确认释放 ${repoLock.repository || repo} 的失联仓库锁？\n`
          + `持锁会话：${info.session_id || '未知'} · PR #${info.pr || '?'} · ${info.phase || '未知阶段'}`,
        confirmLabel: '释放',
        cancelLabel: '取消',
        danger: true,
      })) return
      setRepoLockBusy(true)
      setRepoLockError('')
      try {
        const value = await request('/conflict-agents/repo-lock/release', {
          method: 'POST',
          body: JSON.stringify({
            repo, oid: info.oid, actor: repoLockActor.trim(),
            reason: repoLockReason.trim(), confirm: true,
          }),
        })
        if (currentRepo.current === repo) {
          setRepoLock(value)
          setRepoLockActor('')
          setRepoLockReason('')
          setNotice('失联仓库锁已释放，可以重试冲突处理')
          setTimeout(() => setNotice(''), 5000)
        }
        await Promise.all([refresh(), refreshPulls()])
      } catch (problem) {
        if (currentRepo.current === repo) setRepoLockError(problem.message)
      } finally {
        setRepoLockBusy(false)
      }
    }
    const cancel = async () => {
      const version = selection.current
      setStopping(true)
      setError('')
      try {
        await request(`/conflict-agents/sessions/${encodeURIComponent(detail.id)}/cancel`, {
          method: 'POST', body: '{}',
        })
        if (version === selection.current) await load(detail.id)
        await Promise.all([refresh(), refreshPulls()])
      } catch (problem) {
        setError(problem.message)
      } finally {
        setStopping(false)
      }
    }
    const complete = async force => {
      if (sessionMaintenance) return
      const version = selection.current
      setSessionMaintenance({id: detail.id, action: 'cleanup'})
      setError('')
      try {
        let confirmationToken = ''
        while (true) {
          try {
            await request(
              `/conflict-agents/sessions/${encodeURIComponent(detail.id)}/complete`,
              {
                method: 'POST',
                body: JSON.stringify({force, confirmation_token: confirmationToken}),
              }
            )
            break
          } catch (problem) {
            const confirmation = conflictWorktreeDeleteConfirmation(problem.detail)
            if (!confirmation) throw problem
            if (!await confirm({
              title: '确认清理并删除工作树',
              message: confirmation.confirmation.message || '检测到未跟踪或忽略内容。',
              confirmLabel: '确认清理并删除',
              cancelLabel: '取消',
              danger: true,
            })) return
            confirmationToken = confirmation.confirmation.token
          }
        }
        if (version === selection.current) await load(detail.id)
        await refresh()
      } catch (problem) {
        setError(problem.message)
      } finally {
        setSessionMaintenance(null)
      }
    }
    const cleanWorktree = async () => {
      if (!detail?.worktree_path || !canComplete || sessionMaintenance) return
      if (!await confirm({
        title: '核对并清理工作树',
        message: '确认清理工作树 ' + detail.worktree_path
          + '？分支和提交将保留。未完成的合并仅在与验证快照完全一致时撤销。',
        confirmLabel: '核对并清理',
        cancelLabel: '取消',
        danger: true,
      })) return
      await complete(false)
    }
    const archive = async restore => {
      if (!detail || running(detail.status) || sessionMaintenance) return
      const id = detail.id
      const version = selection.current
      setSessionMaintenance({id, action: restore ? 'restore' : 'archive'})
      setError('')
      try {
        const action = restore ? 'restore' : 'archive'
        const value = await request(
          `/conflict-agents/sessions/${encodeURIComponent(id)}/${action}`,
          {method: 'POST', body: '{}'},
        )
        if (version === selection.current) setDetail(prev => ({...prev, ...value.session}))
        setNotice(restore ? '对话已恢复' : '对话已归档')
        setTimeout(() => setNotice(''), 3500)
        Promise.resolve(refresh()).catch(problem => setError(problem.message))
      } catch (problem) {
        setError(problem.message)
      } finally {
        setSessionMaintenance(current => current?.id === id ? null : current)
      }
    }
    const deleteConversation = async forceRelease => {
      if (!detail || running(detail.status) || sessionMaintenance) return
      const id = detail.id
      const version = selection.current
      const remove = (force, confirmationToken = '') => {
        const suffix = [
          force ? 'force_release_lock=true' : '',
          confirmationToken ? `confirmation_token=${encodeURIComponent(confirmationToken)}` : '',
        ].filter(Boolean).join('&')
        return request(
          `/conflict-agents/sessions/${encodeURIComponent(id)}${suffix ? '?' + suffix : ''}`,
          {method: 'DELETE'},
        )
      }
      setSessionMaintenance({id, action: 'delete'})
      setError('')
      try {
        let force = forceRelease
        let confirmationToken = ''
        while (true) {
          try {
            await remove(force, confirmationToken)
            break
          } catch (problem) {
            const confirmation = conflictWorktreeDeleteConfirmation(problem.detail)
            if (confirmation) {
              if (!await confirm({
                title: '确认清理并删除工作树',
                message: confirmation.confirmation.message || '检测到未跟踪或忽略内容。',
                confirmLabel: '确认清理并删除',
                cancelLabel: '取消',
                danger: true,
              })) return
              confirmationToken = confirmation.confirmation.token
              continue
            }
            if (!force && String(problem.message).includes('仓库锁')
                && await confirm({
                  title: '强制释放仓库锁',
                  message: '此会话仍持有远端仓库锁。强制释放锁并删除对话？',
                  confirmLabel: '强制释放并删除',
                  cancelLabel: '取消',
                  danger: true,
                })) {
              force = true
              confirmationToken = ''
              continue
            }
            throw problem
          }
        }
        if (version === selection.current) {
          selection.current++
          detailIdRef.current = ''
          setDetail(null)
          setSelectedId('')
        }
        removeSessions?.(id)
        setNotice('对话已删除')
        setTimeout(() => setNotice(''), 3500)
        Promise.all([refresh(), refreshPulls()]).catch(problem => setError(problem.message))
      } catch (problem) {
        setError(problem.message)
      } finally {
        setSessionMaintenance(current => current?.id === id ? null : current)
      }
    }
    const toggleBulkSession = (id, checked) => {
      setBulkSelected(current => checked
        ? [...new Set([...current, id])]
        : current.filter(item => item !== id))
    }
    const visibleBulkSessions = () => conflictSessionOrder(sessions)
      .filter(session => !session.batch?.agent_session_id && (!session.archived || showArchived))
    const toggleAllBulkSessions = checked => {
      const ids = visibleBulkSessions()
        .filter(session => !conflictBulkDeleteBlocked(session))
        .map(session => session.id)
      setBulkSelected(current => {
        if (checked) return [...new Set([...current, ...ids])]
        const remove = new Set(ids)
        return current.filter(id => !remove.has(id))
      })
    }
    const bulkDeleteConversations = async () => {
      if (bulkBusy) return
      const selected = visibleBulkSessions()
        .filter(session => bulkSelected.includes(session.id))
      if (!selected.length) return
      const blocked = selected.filter(conflictBulkDeleteBlocked)
      const deletable = selected.filter(session => !conflictBulkDeleteBlocked(session))
      const blockedItems = blocked.map(session => ({
        session, status: 'blocked', reason: '会话正在运行，已跳过',
      }))
      if (!deletable.length) {
        setBulkResult({
          success: 0, failed: 0, blocked: blockedItems.length, items: blockedItems,
        })
        return
      }
      const locked = deletable.filter(sessionHasRepoLock)
      const prWorktrees = deletable.filter(session =>
        session.source_kind === 'github_pr' && session.worktree_path && !session.worktree_deleted)
      const requirementWorktrees = deletable.filter(session => session.source_kind === 'requirement')
      const message = [
        `确定删除选中的 ${deletable.length} 条冲突处理会话`
          + (blocked.length ? `（另有 ${blocked.length} 条运行中会话将跳过）` : '') + '？',
        ...(local ? ['· 源、目标和候选工作树均保留，正在等待验收的合并将结束。'] : [
        `· PR 工作树：${prWorktrees.length
          ? `${prWorktrees.length} 条会请求清理，分支和提交保留；如检测到未跟踪或忽略内容会阻塞，不会自动清理`
          : '当前选择无需清理 PR 工作树'}。`,
        `· 仓库锁：${locked.length
          ? `${locked.length} 条会话仍关联远端仓库锁，将继续并强制释放`
          : '当前选择未关联仓库锁'}。`,
        `· 需求工作树：${requirementWorktrees.length
          ? `${requirementWorktrees.length} 条需求会话会保留需求工作树`
          : '需求会话始终保留需求工作树'}。`]),
        '· 对话、执行记录与会话条目将删除且无法在本页恢复。',
      ].join('\n')
      if (!await confirm({
        title: '批量删除冲突处理会话',
        message,
        confirmLabel: `删除 ${deletable.length} 条会话`,
        cancelLabel: '取消',
        danger: true,
      })) return
      const version = selection.current
      setBulkBusy(true)
      setError('')
      setBulkResult(null)
      const items = [...blockedItems]
      try {
        for (const session of deletable) {
          const suffix = [
            local ? 'cleanup_worktree=false' : 'cleanup_worktree=true',
            sessionHasRepoLock(session) ? 'force_release_lock=true' : '',
          ].filter(Boolean).join('&')
          try {
            await request(
              `/conflict-agents/sessions/${encodeURIComponent(session.id)}?${suffix}`,
              {method: 'DELETE'},
            )
            items.push({session, status: 'success', reason: ''})
            removeSessions?.(session.id)
            setBulkSelected(current => current.filter(id => id !== session.id))
            if (detailIdRef.current === session.id) {
              detailIdRef.current = ''
              if (version === selection.current) selection.current++
              setDetail(current => current?.id === session.id ? null : current)
              setSelectedId(current => current === session.id ? '' : current)
            }
          } catch (problem) {
            const confirmation = conflictWorktreeDeleteConfirmation(problem?.detail)
            const status = Number(problem?.status)
            const reason = String(problem?.message || '删除失败')
            const isBlocked = Boolean(confirmation) || status === 409 || status === 423
              || /正在执行|运行中|请先停止|仓库锁|清理受阻/.test(reason)
            items.push({
              session,
              status: isBlocked ? 'blocked' : 'failed',
              reason: confirmation
                ? '检测到未跟踪或忽略内容，需在单会话中确认清理范围。'
                : reason,
            })
          }
        }
        const successIds = new Set(items
          .filter(item => item.status === 'success')
          .map(item => item.session.id))
        const summary = {
          success: successIds.size,
          failed: items.filter(item => item.status === 'failed').length,
          blocked: items.filter(item => item.status === 'blocked').length,
          items,
        }
        setBulkResult(summary)
        setNotice(`批量删除完成：成功 ${summary.success} 条，失败 ${summary.failed} 条，阻塞 ${summary.blocked} 条`)
        setTimeout(() => setNotice(''), 5000)
        Promise.all([refresh(), refreshPulls()]).catch(problem => setError(problem.message))
      } catch (problem) {
        setError(problem.message)
      } finally {
        setBulkBusy(false)
      }
    }
    const accept = async () => {
      if (!detail || merging || running(detail.status)) return
      const version = selection.current
      const delivery = detail.delivery_pr_number && detail.delivery_pr_number !== detail.pr_number
        ? `交付 PR #${detail.delivery_pr_number}` : `PR #${detail.pr_number || ''}`
      const message = local
        ? `将本机 ${detail.base_branch} 快进到已验证的候选提交 ${detail.local_candidate}。\n${detail.local_target_path || '目标未检出，仅更新本地分支引用'}\n源分支和工作树将保留，不推送。`
        : `人工验收已通过吗？确认将${delivery} 合并到远端 ${detail.base_branch || 'main'}。`
      if (!await confirm({
        title: local ? '确认合入本机目标分支' : '确认合并 PR',
        message,
        confirmLabel: '确认合并',
        cancelLabel: '取消',
      })) return
      setMerging(true)
      setError('')
      try {
        const value = await request(
          `/conflict-agents/sessions/${encodeURIComponent(detail.id)}/accept`,
          {method: 'POST', body: JSON.stringify({method: 'merge',
            expected_candidate: local ? detail.local_candidate : undefined})}
        )
        if (version === selection.current) setDetail(packSession(value))
        if (local) setScan(count => count + 1)
        setNotice(local ? `已合并到本机 ${detail.base_branch}，未推送。` :
          `PR #${value.merge?.number || detail.pr_number || ''} 已合并到远端主分支`
          + (value.next_session ? '，下一条冲突处理已开始。'
            : value.next_error ? `；下一条未启动：${value.next_error}` : '')
        )
        setTimeout(() => setNotice(''), 5000)
        if (version === selection.current && value.next_session?.id) await load(value.next_session.id, false, true)
        await Promise.all([refresh(), refreshPulls()])
      } catch (problem) {
        if (version === selection.current) await load(detail.id)
        setError(problem.message)
      } finally {
        setMerging(false)
      }
    }
    const fetchPrStatus = async repo => {
      const query = repo ? `?repo=${encodeURIComponent(repo)}` : ''
      try {
        return await githubRequest(`/github/status${query}`)
      } catch (problem) {
        return {
          configured: false, connected: false, needs_reconnect: false,
          account: null, repository: null, origin_repository: null,
          upstream_repository: null, fork: null, upstream_url: '',
          upstream_required: false, proxy_enabled: false,
          repository_error: problem?.message || String(problem),
          storage: 'windows-dpapi',
        }
      }
    }
    const openPrDetail = (number, repo = '') => {
      if (!GitHubPR || !number) return
      const version = ++prLoad.current
      const target = Number(number)
      setPrStatus(null)
      setPrDialog({number: target, repo: String(repo || '')})
      fetchPrStatus(repo).then(status => {
        if (version === prLoad.current) setPrStatus(status)
      })
    }
    const refreshPrStatus = async repo => {
      const status = await fetchPrStatus(repo)
      setPrStatus(status)
      return status
    }
    const mergeFromPrDetail = async ({method}) => {
      if (!detail?.id) throw new Error('当前没有可验收合并的冲突会话。')
      const version = selection.current
      const value = await request(
        `/conflict-agents/sessions/${encodeURIComponent(detail.id)}/accept`,
        {method: 'POST', body: JSON.stringify({method})}
      )
      if (version === selection.current && value.session) {
        setDetail(packSession(value))
        const mergedNumber = value.merge?.number || detail.delivery_pr_number || detail.pr_number || ''
        setNotice(
          `PR #${mergedNumber} 已合并到远端主分支`
          + (value.next_session ? '，下一条冲突处理已开始。'
            : value.next_error ? `；下一条未启动：${value.next_error}` : '')
        )
        setTimeout(() => setNotice(''), 5000)
      }
      await Promise.all([refresh?.(), refreshPulls?.()])
      if (version === selection.current && value.next_session?.id) {
        await load(value.next_session.id, false, true)
      }
      return value.merge || {message: 'Pull Request 已合并。', local_sync: {message: ''}}
    }
    const handlePrChanged = change => {
      if (change?.number && prDialog?.number === change.number) {
        if (change.type === 'state') {
          setDetail(previous => previous ? {...previous, pr_state: change.state} : previous)
        } else if (change.type === 'edit') {
          setDetail(previous => previous ? {
            ...previous, pr_title: change.title, pr_body: change.body,
          } : previous)
        }
      }
      refresh?.()
    }

    const options = rows => (rows || []).map(item => ({value: item.id, label: item.name}))
    const changeCli = value => {
      const next = config.clis.find(item => item.id === value)
      const switched = conflictCliSwitchState(next, config.providers)
      setCli(value)
      setManual(false)
      setProvider(switched.provider)
      setModel(switched.model)
      setEffort(switched.effort)
      if (switched.providerMode !== 'third_party') {
        setBaseUrl('')
        setApiKey('')
        setClearKey(false)
      }
    }
    const changeProvider = value => {
      setProvider(value)
      const next = providerChoices.find(item => item.id === value)
      if (next?.id === 'custom') {
        setBaseUrl(config.config?.api_base_url || '')
      } else {
        setApiKey('')
        setClearKey(false)
      }
    }
    const models = [...new Set([...(currentCli?.models || []), model].filter(Boolean))]
    const field = (label, items, value, onValueChange) => h(
      'label', null, label,
      h(Choice, {items, value, onValueChange, 'aria-label': label})
    )
    const modelField = manual
      ? h('label', null, '模型', h('div', {className: 'ca-manual'},
          h('input', {
            autoFocus: true, 'aria-label': '模型名称', value: model,
            onChange: event => setModel(event.target.value),
            placeholder: '留空继承本机 CLI',
          }),
          h('button', {type: 'button', onClick: () => setManual(false)}, '返回列表')))
      : field('模型', [
          {value: '', label: '默认（继承本机 CLI）'},
          ...models.map(value => ({value, label: value})),
          {value: null, label: '手动输入模型名…'},
        ], model, value => value === null ? setManual(true) : setModel(value))
    const canAccept = detail && conflictReviewable(detail)
    const pendingReview = [...conflictBatchReviewQueue(sessions), ...conflictReviewQueue(sessions)]
      .find(item => item.id !== selectedId && (!item.batch?.agent_session_id || item.batch.id !== batch?.id)
        && (!pullRepo || !item.repo_root || item.repo_root === pullRepo))
    const prTarget = conflictPrDetailTarget(detail)
    const prDialogMatchesSession = Boolean(
      prDialog && prTarget && prDialog.number === prTarget.number
    )
    const prMergeEnabled = conflictPrMergeReady(detail, prDialog)
    const prMergeDisabledReason = prMergeEnabled
      ? ''
      : detail?.batch?.agent_session_id ? '本批次需整批验收后统一更新远端，不单独合并 PR。'
      : prDialogMatchesSession
        ? '请先完成当前冲突处理、测试和推送，再从冲突会话中验收合并。'
        : '请从对应的冲突处理会话完成测试和推送后，再验收合并。'
    const canComplete = detail?.worktree_path && !running(detail.status) && !detail.worktree_deleted
      && (!local || detail.pr_state === 'merged')
      && (detail.source_kind !== 'github_pr'
        || detail.pr_state === 'merged' || detail.status === 'skipped' || batch?.status === 'terminated')
    const other = batch?.current_session_id && batch.current_session_id !== selectedId
    const batchBlocked = batch && (other || !['waiting_acceptance', 'failed'].includes(batch.status))
    const sessionPending = sessionMaintenance && sessionMaintenance.id === detail?.id
      ? sessionMaintenance.action : ''
    const protectedSession = executing || batchBusy || merging || launching || !!sessionPending
      || (!!actions[batch?.status] && batch?.status !== 'terminated')
    const pendingAction = processing && pending && pending.id === batch.id && pending.action
    const settling = executing && !other && ['paused', 'terminated'].includes(batch?.status)
    useEffect(() => {
      if (pending && !processing && pending.id === batch?.id) setPending(null)
    }, [processing, batch?.id, pending])
    const waitingCI = detail?.triage?.waiting_ci && batch?.status === 'failed'
    const needsHelp = ['paused', 'failed'].includes(batch?.status)
    const currentRow = detail?.batch_summary.find(row => row.pr_number === detail.pr_number)
    const currentRemoval = detail && batch ? (() => {
      const row = currentRow ? {...detail, ...currentRow} : detail
      return {
        row,
        blocked: batchPullRemoveBlocked(row),
        allowed: !batchPullMerged(row)
          && !['terminated', 'completed'].includes(batch.status),
      }
    })() : null
    const reviewDigest = conflictReviewDigest(detail, detail?.triage, currentRow)
    const currentLaunch = launchState?.sessionId === detail?.id ? launchState : null
    const candidateUrl = conflictCandidateUrl(currentLaunch?.url)
    const reviewBusy = busy || merging || batchBusy || launching || running(detail?.status)
    const diagnostic = batch?.last_error || (!other && (detail?.last_error || currentRow?.last_error))
    const failureReason = detail?.last_error || currentRow?.last_error || ''
    const repoKey = conflictRepoKey(pullRepo)
    const activeBatchState = target => target && target.status !== 'terminated'
      && (actions[target.status] || (target.agent_session_id && target.status === 'queued'))
    const activeBatch = conflictBatchRepresentatives(sessions.filter(item => !item.archived)).find(item =>
      repoKey && conflictRepoKey(item.repo_root) === repoKey && activeBatchState(item.batch)
      && (item.batch.agent_session_id || item.batch.current_session_id === item.id)
    )
    const current = activeBatch || (activeBatchState(batch)
      && (!detail.repo_root || conflictRepoKey(detail.repo_root) === repoKey) ? detail : null)
    const appendableBatch = target => target?.id && !['terminated', 'completed'].includes(target.status)
      && (!target.agent_session_id || target.publish_state === 'pending')
    const canAppend = appendableBatch(batch) && pullRepo
      && repoKey && (!detail.repo_root || conflictRepoKey(detail.repo_root) === repoKey)
      && (!current || current.batch.id === batch.id)
    const picking = canAppend && picker && picker.batchId === batch.id && picker.repo === pullRepo
    const members = new Set(detail?.batch_summary.map(row => row.pr_number))
    if (batch) members.add(detail.pr_number)
    const unavailable = pull => {
      if (members.has(pull.number) || pull.conflict_session?.batch_id === batch.id) return '已在批次'
      if (pull.draft) return '草稿'
      if (pull.base?.ref !== 'main') return '目标非 main'
      if (!pull.head?.sha) return '缺少提交'
      return ''
    }
    const appendNumbers = picking ? pulls.filter(pull => !unavailable(pull)
      && picker.heads[pull.number] === pull.head.sha).map(pull => pull.number).sort((a, b) => a - b) : []
    const openPicker = () => {
      if (!batch?.id) return
      setPanel('')
      setSelectedPulls([])
      setPicker({batchId: batch.id, repo: pullRepo, heads: {}})
      return refreshPulls()
    }
    const openCurrentPicker = async () => {
      const target = current
      if (!appendableBatch(target?.batch)) return
      setPanel('')
      setSelectedPulls([])
      setPicker({batchId: target.batch.id, repo: pullRepo, heads: {}})
      if (!batch || batch.id !== target.batch.id) await load(target.batch.agent_session_id || target.id)
      return refreshPulls()
    }
    useEffect(() => {
      if (current?.batch?.id) setSelectedPulls([])
    }, [current?.batch?.id])
    const issue = conflictBatchRepresentatives(sessions.filter(item => !item.archived))
      .find(item => item.batch && item.batch.id !== batch?.id
        && (item.batch.agent_session_id || item.batch.current_session_id === item.id)
        && ['failed', 'paused'].includes(item.batch.status))
    const prWorktree = conflictWorktreeState(detail)
    const integration = detail?.integration
    const integrationPath = String(integration?.worktree_path || '')
    const integrationHead = String(integration?.head_sha || '').slice(0, 12)
    const orderedSessions = conflictSessionOrder(sessions)
    const activeSessions = conflictBatchRepresentatives(orderedSessions.filter(session => !session.archived))
    const executingSessions = activeSessions.filter(item => item.batch?.agent_session_id
      ? item.batch.status === 'processing'
      : item.status === 'running' || (item.batch?.status === 'processing' && item.batch.current_session_id === item.id))
    const activeOwners = new Set(activeSessions.map(item => item.batch?.agent_session_id).filter(Boolean))
    const archivedSessions = conflictBatchRepresentatives(orderedSessions.filter(session =>
      session.archived && !activeOwners.has(session.batch?.agent_session_id)))
    const visibleSessions = visibleBulkSessions()
    const bulkManageableSessions = visibleSessions.filter(session => !conflictBulkDeleteBlocked(session))
    const bulkSelectedSessions = visibleSessions.filter(session => bulkSelected.includes(session.id))
    const bulkAllSelected = bulkManageableSessions.length > 0
      && bulkManageableSessions.every(session => bulkSelected.includes(session.id))
    const bulkPartiallySelected = !bulkAllSelected && bulkSelectedSessions.length > 0
    const bulkBlockedSelected = bulkSelectedSessions.filter(conflictBulkDeleteBlocked).length
    const orderedBatchSummary = conflictSessionOrder(detail?.batch_summary || [])
    const queuedBatchRows = batch ? orderedBatchSummary.filter(row =>
      row.id !== batch.current_session_id
      && ['pending', 'draft', 'ready', 'queued'].includes(row.status)
      && !batchPullMerged(row)) : []
    const testAutoOpen = conflictTestAutoOpen(detail?.triage)
    const lockAutoOpen = Boolean(lock?.lost)
    const autoInfoPanel = lockAutoOpen ? 'lock' : testAutoOpen ? 'tests' : ''
    const autoInfoKey = autoInfoPanel ? `${detail?.id || ''}:${autoInfoPanel}` : ''
    const infoSessionMatches = infoSessionId === (detail?.id || '')
    const activeInfoPanel = infoSessionMatches && infoPanel !== 'auto' ? infoPanel : autoInfoPanel
    const toggleInfoPanel = id => setInfoPanel(activeInfoPanel === id ? '' : id)
    useEffect(() => {
      const id = detail?.id || ''
      if (id === infoSessionId) return
      setInfoSessionId(id)
      setInfoPanel('auto')
      setInfoAutoKey('')
    }, [detail?.id, infoSessionId])
    useEffect(() => {
      if (!autoInfoKey) {
        if (infoAutoKey) setInfoAutoKey('')
        return
      }
      if (autoInfoKey === infoAutoKey) return
      setInfoAutoKey(autoInfoKey)
      setInfoPanel('auto')
    }, [autoInfoKey, infoAutoKey])
    const renderSessionRow = (session, archived = false) => {
      if (session.batch?.agent_session_id) {
        const members = sessions.filter(item => item.batch?.id === session.batch.id && item.pr_number)
        return h('button', {
          type: 'button', key: session.batch.id,
          className: 'ca-session-main' + (batch?.id === session.batch.id ? ' active' : ''),
          onClick: () => load(session.batch.agent_session_id),
        },
          h('strong', null, '批次 · ' + (members.map(item => '#' + item.pr_number).join('、') || '持续发现中')),
          h('span', {className: 'ca-session-meta'}, conflictBatchStatusLabel(session.status, session.batch, session)),
          h('small', null, session.batch.integration_branch || '等待创建集成分支'))
      }
      const worktree = conflictWorktreeState(session)
      const blocked = conflictBulkDeleteBlocked(session)
      const statusClass = mergedPR(session) ? 'merged' : session.status
      const batchStatus = session.batch?.current_session_id === session.id
        && !!actions[session.batch.status]
        && conflictBatchStatusLabel(session.status, session.batch, session)
          !== conflictBatchStatusLabel(session.batch.status, session.batch, session)
        ? conflictBatchStatusLabel(session.batch.status, session.batch, session) : ''
      const lockStatus = session.lock?.lost ? '仓库锁失联'
        : sessionHasRepoLock(session) && !mergedPR(session) ? '持有仓库锁' : ''
      return h('div', {
        key: session.id,
        className: 'ca-session-row' + (session.id === selectedId ? ' active' : ''),
      },
        h('label', {
          className: 'ca-session-check' + (blocked ? ' is-disabled' : ''),
          title: blocked ? '运行中的会话不可批量删除' : `选择 ${conflictSessionTitle(session)}`,
        },
          h('input', {
            type: 'checkbox',
            'aria-label': `选择 ${conflictSessionTitle(session)}`,
            checked: bulkSelected.includes(session.id),
            disabled: blocked || bulkBusy,
            onChange: event => toggleBulkSession(session.id, event.target.checked),
          })),
        h('button', {
          type: 'button',
          className: 'ca-session-main' + (session.id === selectedId ? ' active' : ''),
          onClick: () => load(session.id),
        },
          h('strong', null, conflictSessionTitle(session)),
          h('span', {className: 'ca-session-meta'},
            session.batch_total > 1 && h('span', {className: 'ca-session-batch'},
              `批次 ${session.batch_position || '?'} / ${session.batch_total}`),
            h('small', {className: 'ca-state-' + statusClass},
              conflictBatchStatusLabel(session.status, session.batch, session),
              batchStatus && ` · ${batchStatus}`),
            lockStatus && h('span', {className: 'ca-session-lock'}, lockStatus),
            archived && h('span', {className: 'ca-session-archived'}, '已归档')),
          h('span', {
            className: `ca-session-worktree ca-tree-tone-${worktree.tone}`,
            title: session.worktree_path || worktree.note,
          },
            h('span', {className: 'ca-session-worktree-label'}, local ? '候选工作树' : 'PR 工作树'),
            h('code', null, session.worktree_path && !session.worktree_deleted && (!local || session.local_base)
              ? conflictPathHint(session.worktree_path)
              : worktree.label))))
    }

    const activeBatchDetail = batchDetail && detail
      && batchDetail.batch?.id === detail.batch?.id && detail.batch?.agent_session_id
      ? batchDetail : null
    const renderBatchChat = owner => {
      const batchState = owner.batch || {}
      const publish = owner.publish || {}
      const publishing = publish.status === 'publishing' && batchState.status !== 'failed'
      const agent = agentDetail || owner.agent_session
        || {id: owner.agent_session_id || '', batch: batchState, messages: [], events: []}
      return h('section', {className: 'ca-batch-chat-shell', 'aria-label': '批次执行过程与对话'},
        h(ConflictChat, {
          key: agent.id || 'batch-agent',
          session: agent,
          title: '批次执行过程与对话',
          hint: '实时命令、文件修改和固定门禁进度可独立滚动查看',
          draft: drafts[agent.id] || '',
          onDraft: value => setDrafts(prev => ({...prev, [agent.id]: value})),
          onRun: runBatchAgent,
          onStop: ['running', 'queued'].includes(agent.status) ? stopBatchAgent : null,
          busy: batchActionBusy,
          blocked: batchState.status === 'completed' || publishing,
        }))
    }
    const renderBatchDetail = owner => {
      const stateLabels = {
        processing: '处理中', waiting_acceptance: '待整批验收',
        completed: '已完成并统一发布', failed: '失败待处理',
        paused: '已暂停', terminated: '已终止', queued: '排队中',
        watching: '持续发现中',
      }
      const batchState = owner.batch || {}
      const verification = owner.verification || {}
      const verificationLabel = conflictVerificationLabel(
        verification.tier || batchState.verification_tier,
        verification.state || batchState.verification_state,
        verification.has_data ? verification.status : '',
      )
      const verificationAccepted = ['passed', 'unverified', 'skipped'].includes(verification.status)
      const rows = owner.batch_summary || []
      const integration = owner.integration || {}
      const publish = owner.publish || {}
      const stage = conflictBatchStage(owner)
      const steps = conflictBatchSteps(owner)
      const mergedCount = conflictBatchMergedCount(owner)
      const verificationPassed = conflictBatchVerificationPassed(owner)
      const verificationFailed = ['failed', 'blocked', 'manual', 'invalidated'].includes(verification.status)
      const triageReport = verification.has_data && (verification.tests || []).length
        ? {
            ...verification,
            planned: Number.isInteger(verification.total) ? verification.total : verification.tests.length,
            selection_source: 'fixed_gate',
            selection_scope: 'full',
            base: verification.base && verification.base !== '暂无' ? verification.base : '',
            tests: verification.tests.map(test => ({
              ...test, required: true, selection_reason: '固定交付门禁',
            })),
          }
        : null
      const canAcceptBatch = batchState.status === 'waiting_acceptance'
        && verificationAccepted && !batchActionBusy
      const publishing = publish.status === 'publishing' && batchState.status !== 'failed'
      const publishedHead = publish.head || batchState.published_head || ''
      const targetBaseline = integration.target_baseline || batchState.integration_base || '暂无'
      const integrationBranch = integration.branch || batchState.integration_branch || '暂无'
      const integrationWorktree = integration.worktree_path
        || batchState.integration_worktree_path || '暂无'
      const verificationSummary = verification.summary && verification.summary !== '暂无'
        ? verification.summary : ''
      const remainingCases = verification.remaining_cases || []
      const exitCodes = verification.exit_codes || []
      const hasNonZeroExit = exitCodes.some(item => Number(item.exit_code) !== 0)
      const gateLabel = verificationLabel || (verificationPassed ? '已通过'
        : verification.status === 'invalidated' ? '已失效'
          : verificationFailed ? '未通过'
          : verification.status === 'testing' ? '验证中' : '待运行')
      const gateTone = verificationPassed ? 'passed'
        : verificationFailed ? 'failed'
          : verification.status === 'testing' ? 'testing' : 'pending'
      const titleState = publishing ? '已验收，正在发布'
        : batchState.status === 'processing' && stage.key === 'verification'
          ? (verification.status === 'testing' ? '固定门禁验证中' : '准备固定门禁')
          : stateLabels[batchState.status] || batchState.status || '暂无'
      const rowState = row => {
        const evidence = row.integration_evidence || {}
        const state = evidence.status || ''
        if (row.lifecycle_label === '已发布' || row.publish_status === 'published' || row.published_head) {
          return {key: 'published', label: '已发布'}
        }
        if (state === 'already_merged' || row.lifecycle_label === '基线已包含') {
          return {key: 'merged', label: '基线已包含'}
        }
        if (['merged'].includes(state)
            || ['已合入本机', '已在本地合入'].includes(row.lifecycle_label)
            || row.merge_commit) {
          return {key: 'merged', label: '已合入隔离分支'}
        }
        if (state === 'failed' || row.lifecycle_label === '合入失败') {
          return {key: 'failed', label: '合入失败'}
        }
        return {
          key: 'pending',
          label: row.lifecycle_label && row.lifecycle_label !== '待处理'
            ? row.lifecycle_label : '待合入',
        }
      }
      const renderPrRow = row => {
        const state = rowState(row)
        const files = row.changed_files || []
        const conflicts = row.conflict_files || []
        const parents = row.merge_parents || []
        const evidence = row.integration_evidence || {}
        const summary = row.verification_summary && row.verification_summary !== '暂无'
          ? row.verification_summary : ''
        const hasEvidence = files.length > 0 || conflicts.length > 0
          || Boolean(row.merge_commit || parents.length || row.verified_tree || summary)
        const errorText = row.last_error || evidence.error || ''
        return h('article', {
          key: row.pr_number || row.id,
          className: `ca-batch-pr is-${state.key}`,
        },
          h('div', {className: 'ca-batch-pr-head'},
            h('span', {className: `ca-batch-pr-state is-${state.key}`}, state.label),
            h('strong', null,
              `PR #${row.pr_number ?? '暂无'} · ${row.pr_title || row.requirement_title || '暂无标题'}`)),
          (files.length > 0 || conflicts.length > 0 || row.merge_commit) && h('div', {
            className: 'ca-batch-pr-facts',
          },
            files.length > 0 && h('span', null, `改动 ${files.length} 个文件`),
            conflicts.length > 0 && h('span', {className: 'ca-batch-pr-conflict'},
              `冲突 ${conflicts.length} 个文件`),
            row.merge_commit && h('code', {title: row.merge_commit},
              `merge ${row.merge_commit.slice(0, 10)}`)),
          errorText && h('p', {className: 'ca-batch-pr-error', role: 'alert'}, errorText),
          hasEvidence && h('details', {className: 'ca-batch-pr-evidence'},
            h('summary', null, '查看合并与验证证据'),
            h('p', null, `改动文件：${files.length ? files.join('、') : '暂无'}`),
            h('p', null, `冲突文件：${conflicts.length ? conflicts.join('、') : '无冲突记录'}`),
            h('p', null, `冲突处理：${row.conflict_resolved ? '已在本地解决'
              : conflicts.length ? '待确认' : '无冲突记录'}`),
            h('p', null, `merge commit：${row.merge_commit || '暂无'}`),
            h('p', null, `提交关系：${parents.length ? parents.join(' ← ') : '暂无'}`),
            h('p', null, `验证证据：${summary || '暂无'}`
              + (row.verified_tree ? ` · 目录树 ${row.verified_tree.slice(0, 12)}` : ''))))
      }
      return h('article', {
        className: 'ca-detail ca-batch-detail', ref: detailPane, tabIndex: -1,
        'aria-busy': batchActionBusy,
      },
        h('div', {className: 'ca-summary'},
          h('div', {className: 'ca-title'},
            h('strong', null, `单 Agent 冲突批次 · ${titleState}`),
            h('span', null, `共 ${rows.length} 个 PR`)),
          h('p', {className: 'ca-batch-branch'},
            `目标基线：${targetBaseline} · 隔离集成分支：${integrationBranch}`),
          h('details', {className: 'ca-batch-where'},
            h('summary', null, '查看隔离工作树'),
            h('p', null, `批次集成工作树：${integrationWorktree}`)),
          h('div', {className: 'ca-batch-stage-card' + (stage.error ? ' is-error' : '')},
            h('div', null,
              h('strong', {role: 'status'}, stage.label),
              h('p', null, stage.detail))),
          publishedHead && h('p', {className: 'ca-batch-published'},
            `已发布提交：${publishedHead.slice(0, 12)}`),
          batchState.last_error && stage.detail !== batchState.last_error
            && h('p', {className: 'ca-error', role: 'alert'}, batchState.last_error)),
        h('div', {className: 'ca-actions'},
          ['processing', 'queued', 'watching'].includes(batchState.status) && h(Button, {
            type: 'button', size: 'sm', disabled: batchActionBusy,
            onClick: () => controlSelectedBatch('pause'),
          }, '暂停整批'),
          ['paused', 'terminated'].includes(batchState.status) && h(Button, {
            type: 'button', size: 'sm', disabled: batchActionBusy,
            onClick: () => controlSelectedBatch('resume'),
          }, '恢复整批'),
          batchState.status === 'failed' && h(Button, {
            type: 'button', size: 'sm', disabled: batchActionBusy,
            onClick: () => controlSelectedBatch('retry'),
          }, ['partial', 'publishing', 'failed'].includes(publish.status)
            && ['passed', 'unverified'].includes(batchState.verification_status)
            ? '继续已批准的发布' : '从断点继续'),
          Boolean(batchState.watch_new_prs) && !publishing && !['completed', 'terminated'].includes(batchState.status) && h(Button, {
            type: 'button', size: 'sm', disabled: batchBusy || batchActionBusy,
            onClick: stopWatching,
          }, '取消持续发现'),
          !publishing && !['completed', 'terminated'].includes(batchState.status) && h(Button, {
            type: 'button', size: 'sm', disabled: batchActionBusy,
            onClick: () => controlSelectedBatch('terminate'),
          }, '终止整批')),
        h('ol', {className: 'ca-batch-steps', 'aria-label': '冲突批次处理阶段'},
          steps.map(step => h('li', {
            key: step.key,
            className: `ca-batch-step is-${step.state}`,
            'aria-current': step.state === 'active' ? 'step' : undefined,
          },
            h('span', {className: 'ca-batch-step-dot', 'aria-hidden': true},
              step.state === 'done' ? '✓' : step.state === 'error' ? '!' : '·'),
            h('div', null,
              h('strong', null, step.label),
              h('small', null, step.detail))))),
        batchState.status === 'waiting_acceptance' && verificationAccepted
          && (!publish.status || publish.status === 'pending')
          && h('section', {className: 'ca-review', 'aria-label': '整批人工验收'},
          h('div', {className: 'ca-review-head'},
            h('div', null,
              h('strong', {role: 'status'}, '整批人工验收'),
              h('small', null, '固定门禁已通过；验收前不会更新远端。通过后只发布已验证的集成分支，不重复运行 pytest。'))),
          h(Button, {
            type: 'button', size: 'sm', variant: 'filled',
            disabled: !canAcceptBatch,
            onClick: acceptSelectedBatch,
          }, '整批验收通过并统一更新远端'),
          h('textarea', {
            'aria-label': '整批退回说明', placeholder: '填写整批退回说明，由同一 Agent 继续处理',
            value: batchReturnText,
            onChange: event => setBatchReturnText(event.target.value),
          }),
          h(Button, {
            type: 'button', size: 'sm',
            disabled: batchActionBusy
              || !['waiting_acceptance', 'failed'].includes(batchState.status),
            onClick: returnSelectedBatch,
          }, '整批退回')),
        h('section', {className: 'ca-batch-prs', 'aria-label': 'PR 合并清单'},
          h('div', {className: 'ca-section-head'},
            h('h3', null, `PR 合并清单（${rows.length}）`),
            rows.length > 0 && h('small', null, `已完成 ${mergedCount}/${rows.length}`)),
          rows.length
            ? h('div', {className: 'ca-batch-pr-list'}, rows.map(renderPrRow))
            : h('p', null, '暂无 PR')),
        h('section', {className: 'ca-batch-verification', 'aria-label': '批次测试进度'},
          h('div', {className: 'ca-section-head'},
            h('div', null,
              h('h3', null, '固定门禁（验收前最后一步）'),
              h('small', null, '对所有 PR 合入后的最终目录树运行一次完整项目门禁；发布阶段不重复运行。')),
            h('span', {className: `ca-batch-gate-state is-${gateTone}`}, gateLabel)),
          verification.has_data && verification.status === 'testing' && !verification.planned_cases
            && h('progress', {'aria-label': '正在统计最终测试进度'}),
          verification.has_data && Number(verification.planned_cases) > 0 && h('progress', {
            'aria-label': '最终测试完成进度', max: verification.planned_cases,
            value: verification.completed_cases ?? 0, style: {width: '100%'},
          }),
          verification.has_data && h('p', {className: 'ca-batch-gate-progress'},
            `已完成 ${verification.completed_cases ?? 0} 个用例`
            + ` · 计划 ${verification.planned_cases || '待统计'}`
            + ` · 剩余 ${verification.remaining_count ?? 0} 项`),
          verificationSummary && h('p', {className: 'ca-batch-gate-summary'}, verificationSummary),
          !verification.has_data && !verificationFailed && h('p', {className: 'ca-batch-gate-note'},
            'Agent 完成隔离合并后，FlowPilot 会自动运行项目固定门禁（pytest / npm test）；通过后才可人工验收。'),
          triageReport
            ? h(ConflictTestTriage, {report: triageReport, disabled: true, title: '固定门禁验证'})
            : null,
          remainingCases.length > 0 && h('details', {className: 'ca-batch-remaining'},
            h('summary', null, `剩余或失败用例（${remainingCases.length}）`),
            h('ul', null, remainingCases.map((item, index) => h('li', {key: index},
              `${item.file || '暂无'} · ${item.case || '暂无'} · ${item.status || '暂无'} · ${item.reason || '暂无'}`)))),
          hasNonZeroExit && h('details', {className: 'ca-batch-remaining'},
            h('summary', null, `退出记录（${exitCodes.length}）`),
            exitCodes.map((item, index) => h('p', {key: index},
              `${item.file || '暂无'} · 退出码 ${item.exit_code ?? '暂无'}`
              + ` · ${item.exit_kind || '暂无'} · ${item.reason || '暂无'}`)))))
    }

    return h('section', {className: 'ca-root'},
      h('header', {className: 'ca-heading'},
        h('div', {className: 'ca-heading-copy'},
          h('h1', null, '冲突合并 Agent'),
          h('p', null, local ? '本机 Worktree 在独立候选中试合并、验证，人工验收后只更新本地目标。' : '单批次由同一个 Agent 在隔离集成分支内自主合并 PR；整批一次验收后统一更新远端。')),
        h('div', {className: 'ca-actions'},
          pendingReview && h(Button, {
            type: 'button', size: 'sm', variant: 'filled',
            onClick: () => load(pendingReview.batch?.agent_session_id || pendingReview.id, true),
          }, local ? '验收 ' + pendingReview.local_source : pendingReview.batch?.agent_session_id ? '整批验收' : '验收 PR #' + (pendingReview.delivery_pr_number || pendingReview.pr_number)),
          [
            ['config', '执行器配置'],
            ...(hasSessions && !current ? [[mergePanel, '新建合并']] : []),
            ...(!local ? [['repoLock', '仓库锁']] : []),
          ].map(([id, label]) =>
            h(Button, {key: id, type: 'button', size: 'sm',
              className: 'ca-panel-toggle' + (openPanel === id ? ' active' : ''),
              'aria-expanded': openPanel === id,
              onClick: () => setPanel(openPanel === id ? '' : id)},
            label))),
        h('div', {className: 'ca-mode-bar'},
          h(glass.SegmentedControl, {
            className: 'ca-mode-switch', 'aria-label': '合并模式', size: 'md',
            value: mode, onValueChange: switchMode,
            items: [{value: 'remote', label: '远端 PR 合并'}, {value: 'local', label: '本机 Worktree 合并'}],
          }),
          h('p', null, local ? '在独立工作树试合并，验收后更新本机分支。'
            : '逐条处理 PR，验证后人工验收或自动合并到 main。'))),
      prDialog && GitHubPR && h(GitHubPR, {
        repo: prDialog.repo,
        status: prStatus,
        open: true,
        initialView: 'detail',
        initialNumber: prDialog.number,
        mergeHandler: prMergeEnabled ? mergeFromPrDetail : undefined,
        mergeDisabledReason: prMergeDisabledReason,
        onOpenChange: open => {
          if (open) return
          prLoad.current++
          setPrDialog(null)
          setPrStatus(null)
        },
        onStatusRefresh: () => refreshPrStatus(prDialog.repo),
        onChanged: handlePrChanged,
        onNotify: message => setNotice(message),
      }),
      notice && h('p', {className: 'ca-notice', role: 'status'}, notice),
      issue && h('div', {className: 'ca-error', role: 'alert'},
        `${issue.batch.agent_session_id ? '冲突批次' : 'PR #' + issue.pr_number} · ${conflictBatchStatusLabel(issue.batch.status, issue.batch, issue)} · `,
        issue.batch.last_error || issue.last_error || conflictStatusLabel(issue.batch.status),
        h(Button, {type: 'button', size: 'sm', onClick: () => load(issue.batch.agent_session_id || issue.id)},
          issue.batch.agent_session_id ? '查看批次' : '查看当前 PR')),
      error && h('p', {className: 'ca-error', role: 'alert'}, error),
      pollError && h('p', {className: 'ca-error', role: 'alert'}, '刷新失败，正在重试 · ', pollError),
      listError && h('p', {className: 'ca-error', role: 'alert'}, listError,
        ' ', h(Button, {type: 'button', size: 'sm', onClick: refresh}, '重试刷新会话')),
      bulkResult && h('section', {
        className: 'ca-bulk-result', role: 'status', 'aria-label': '批量删除结果',
      },
        h('div', {className: 'ca-bulk-result-head'},
          h('strong', null,
            `批量删除结果：成功 ${bulkResult.success} · 失败 ${bulkResult.failed} · 阻塞 ${bulkResult.blocked}`),
          h(Button, {type: 'button', size: 'sm', onClick: () => setBulkResult(null)}, '关闭')),
        bulkResult.items.some(item => item.status !== 'success') && h('ul', {
          className: 'ca-bulk-result-list',
        }, bulkResult.items.filter(item => item.status !== 'success').map(item =>
          h('li', {key: item.session.id, className: 'ca-bulk-result-' + item.status},
            h('strong', null, conflictSessionTitle(item.session)),
            h('span', null, item.status === 'blocked' ? '阻塞' : '失败'),
            h('span', null, item.reason))))),
      configCollapse.present && h('div', {
        ref: configCollapse.ref,
        className: 'fp-jelly-collapse',
        style: configCollapse.exiting ? {pointerEvents: 'none'} : undefined,
      },
        h('div', {className: 'ca-config'},
        h('div', {className: 'ca-config-grid'},
          field('本地 CLI', options(config.clis), cli, changeCli),
          field('供应商', options(providerChoices), currentProvider?.id || provider, changeProvider),
          modelField,
          field('思考强度', [
            {value: '', label: '默认'},
            ...(currentCli?.reasoning_efforts || []).map(value => ({value, label: value})),
          ], effort, setEffort),
          field('自动修复轮次上限', [...new Set([1, 2, 4, 6, 8, 12, 16, 24, 30, repairRounds])]
            .sort((a, b) => a - b).map(n => ({value: String(n), label: n + ' 轮'})),
            String(repairRounds), value => setRepairRounds(Number(value))),
          field('自动修复时间预算', [...new Set([15, 30, 60, 90, 120, 180, 360, 720, repairMinutes])]
            .sort((a, b) => a - b).map(n => ({value: String(n), label: n + ' 分钟'})),
            String(repairMinutes), value => setRepairMinutes(Number(value))),
          !local && field('等待验收时保留仓库锁', [...new Set([0, 5, 10, 15, 30, 60, 120, reviewLockMinutes])]
            .sort((a, b) => a - b).map(n => ({value: String(n), label: n ? n + ' 分钟' : '立即释放'})),
            String(reviewLockMinutes), value => setReviewLockMinutes(Number(value)))),
        providerRequest.provider_id === 'custom'
          && h('div', {className: 'ca-credentials'},
            h('input', {
              placeholder: 'Base URL', value: baseUrl,
              onChange: event => setBaseUrl(event.target.value),
            }),
            h('input', {
              type: 'password', placeholder: config.config?.api_key_hint || '留空保持不变',
              value: apiKey, onChange: event => setApiKey(event.target.value),
            }),
            h('button', {type: 'button', onClick: () => setClearKey(true)}, '清空 API Key')),
        h('div', {className: 'ca-config-foot'},
          local ? h('small', null, '本机模式始终运行交付检查，逐条人工验收。') : h('div', {className: 'ca-checks'}, [
            ['旧会话自动测试', autoTest, setAutoTest],
            ['旧会话自动提交并推送', autoPush, setAutoPush],
            ['旧会话自动清理已合并工作树', autoCleanup, setAutoCleanup],
          ].map(([label, value, set]) => h('label', {key: label},
            h('input', {
              type: 'checkbox', checked: value,
              onChange: event => set(event.target.checked),
            }), label))),
          h('div', {className: 'ca-save'},
            h(Button, {type: 'button', size: 'sm', variant: 'filled', onClick: saveClick}, '保存配置'),
            h(Button, {type: 'button', size: 'sm', onClick: reloadModels, disabled: refreshing || !cli},
              refreshing ? '正在读取…' : '刷新 CLI 模型'))))),
      local && openPanel === 'worktrees' && h('section', {className: 'ca-pulls ca-local'},
        h('div', {className: 'ca-pulls-head'},
          h('div', {className: 'ca-local-project'},
            h('strong', null, '本机工作树'),
            h('p', {className: 'ca-pull-repo', title: pullRepo}, pullRepo || '请先在项目设置中选择 Git 仓库。')),
          h(Button, {type: 'button', size: 'sm', disabled: scanning || !pullRepo || batchBusy,
            onClick: () => setScan(count => count + 1)}, scanning ? '读取中…' : '刷新工作树')),
        destination && h('div', {className: 'ca-local-target'},
          field('合入目标', trees.map(tree => ({value: tree.branch, label: tree.branch})), target,
            value => { setTarget(value); setSources([]) }),
          h('code', {title: destination.head}, destination.head.slice(0, 10)),
          h('small', {title: destination.path, className: destination.reason ? 'ca-local-blocked' : ''},
            destination.reason || destination.path || '未检出，仅更新本地分支引用')),
        trees.some(tree => !tree.target_only && tree.branch !== target)
          ? h('div', {className: 'ca-local-list', role: 'group', 'aria-label': '源工作树'},
              h('div', {className: 'ca-local-columns', 'aria-hidden': true},
                h('span', null, '源工作树'), h('span', null, '提交'), h('span', null, '状态')),
              trees.filter(tree => !tree.target_only && tree.branch !== target).map(tree => {
                const order = sources.indexOf(tree.branch) + 1
                const reason = tree.reason || (sessions.some(item => item.local_source === tree.branch
                  && item.base_branch === target && (running(item.status) || item.turn_claimed)) ? '已在队列中' : '')
                return h('label', {key: tree.branch, className: 'ca-local-row'},
                  h('input', {type: 'checkbox', checked: !!order, disabled: !!reason || batchBusy,
                    'aria-label': '选择工作树 ' + tree.branch,
                    onChange: event => setSources(event.target.checked
                      ? [...sources, tree.branch] : sources.filter(branch => branch !== tree.branch))}),
                  h('span', {className: 'ca-pull-main'},
                    h('strong', {title: tree.branch}, tree.branch),
                    h('small', {title: tree.path}, tree.path)),
                  h('code', {title: tree.head}, tree.head.slice(0, 10)),
                  h('span', {className: reason ? 'ca-local-blocked' : 'ca-local-status'},
                    reason || (order ? `第 ${order} 个合并` : '可选择')))
              })) : pullRepo && !scanning && h('p', null, '没有可选的源工作树。请切换目标或前往 Git 树创建工作树。'),
        h('div', {className: 'ca-config-foot'},
          h('small', {role: 'status'}, sources.length ? `已选 ${sources.length} 个工作树，按勾选顺序合入 ${target}` : '按勾选顺序逐条验证'),
          h(Button, {type: 'button', variant: 'filled', onClick: startLocal,
            disabled: !cli || !sources.length || !!destination?.reason || batchBusy || scanning},
          batchBusy ? '正在加入队列…' : '开始试合并'))),
      !local && !current && pullsCollapse.present && h('div', {
        ref: pullsCollapse.ref,
        className: 'fp-jelly-collapse',
        style: pullsCollapse.exiting ? {pointerEvents: 'none'} : undefined,
      },
        h('section', {className: 'ca-pulls'},
        h('div', {className: 'ca-pulls-head'},
          h('div', null,
            h('strong', null, '远端开放 PR'),
            h('p', {className: 'ca-pull-repo', title: pullRepo}, pullRepo
              ? `当前项目：${displayRepoName(pullRepo)}${pullRepoLabel ? ' · ' + pullRepoLabel : ''}`
              : '请先在侧栏的「项目设置」中选择 Git 仓库。')),
          h('div', {className: 'ca-pulls-tools'},
            h(Button, {
              type: 'button', size: 'sm', onClick: refreshPulls, disabled: !pullRepo || pullBusy,
            }, pullBusy ? '同步中…' : '同步远端开放 PR'))),
        pullError && h('p', {className: 'ca-error', role: 'alert'}, pullError),
        pulls.length > 0
          ? h('div', {className: 'ca-pull-list'}, pulls.map(pull =>
              h('div', {
                key: pull.number,
                className: `ca-pull-row${selectedPulls.includes(pull.number) ? ' selected' : ''}`,
              },
              h('label', {className: 'ca-pull-select'},
                h('input', {
                  type: 'checkbox',
                  checked: selectedPulls.includes(pull.number),
                  onChange: event => togglePull(pull.number, event.target.checked),
                }),
                h('span', {className: 'ca-pull-main'},
                  h('strong', null, `PR #${pull.number} · ${pull.title || ''}`),
                  h('small', null, prHeadLabel(pull)),
                  pull.conflict_session?.worktree_path && !pull.conflict_session?.batch_agent_session_id
                    && !sessions.find(item => item.id === pull.conflict_session.id)?.batch?.agent_session_id && h('small', {
                    className: 'ca-pull-worktree',
                    title: pull.conflict_session.worktree_path,
                  }, 'PR 工作树 · ', conflictPathHint(pull.conflict_session.worktree_path),
                  pull.conflict_session.cleanup_state === 'deleted' ? ' · 已清理' : ''))),
              h('span', {className: 'ca-pull-actions'},
                h('span', {
                  className: 'ca-pull-badge'
                    + (pull.mergeable_state === 'dirty' ? ' conflict' : ''),
                }, pull.conflict_session
                  ? conflictBatchStatusLabel(
                    pull.conflict_session.lifecycle_state || pull.conflict_session.status,
                    sessions.find(item => item.id === pull.conflict_session.id)?.batch
                      || (pull.conflict_session.batch_id === batch?.id ? batch : null),
                    sessions.find(item => item.id === pull.conflict_session.id))
                  : pull.mergeable_state === 'dirty' ? '有冲突' : '开放'),
                h(Button, {
                  type: 'button', size: 'sm',
                  disabled: !GitHubPR,
                  onClick: () => openPrDetail(pull.number, pullRepo.trim()),
                }, '查看详情')))))
          : pullRepo && h('p', {className: 'ca-pull-empty'}, '点击“同步远端开放 PR”读取列表。'),
        h('div', {className: 'ca-batch-bar'},
          h('span', null, `已选择 ${selectedPulls.length} 条`),
          h('label', {className: 'ca-batch-option'},
            h('input', {type: 'checkbox', checked: watchNewPrs,
              disabled: batchBusy, onChange: event => setWatchNewPrs(event.target.checked)}),
            '持续发现后续 PR'),
          h('label', {className: 'ca-batch-option'},
            h('input', {type: 'checkbox', checked: autoPublishAfterMerge,
              disabled: batchBusy || skipVerification,
              onChange: event => setAutoPublishAfterMerge(event.target.checked)}),
            '合并后直接发布'),
          h('label', {className: 'ca-batch-option'},
            h('input', {type: 'checkbox', checked: skipVerification,
              disabled: batchBusy,
              onChange: event => {
                const checked = event.target.checked
                setSkipVerification(checked)
                if (checked) setAutoPublishAfterMerge(false)
              }}),
            '跳过验证'),
          h('input', {
            className: 'ca-batch-instruction', value: batchInstruction, disabled: batchBusy,
            'aria-label': '批次补充说明', placeholder: selectedPulls.length ? '批次补充说明（可选）'
              : '由 Agent 自主安排合并顺序，解决冲突并验证',
            onChange: event => setBatchInstruction(event.target.value),
            onKeyDown: event => {
              if (event.key !== 'Enter' || event.nativeEvent?.isComposing || event.keyCode === 229) return
              event.preventDefault()
              startBatch()
            },
          }),
          h(Button, {
            type: 'button', variant: 'filled',
            disabled: !pullRepo || (!selectedPulls.length && !watchNewPrs && !batchInstruction.trim())
              || batchBusy || pullBusy,
            onClick: startBatch,
          }, batchBusy ? '处理中…' : !selectedPulls.length && batchInstruction.trim() ? '预览处理范围' : '开始批量处理')),
        h('p', {className: 'ca-mode-hint'}, '同一 Agent 自主安排合并、测试和返工。整批在本地验证完成后，只需人工验收一次。'),
        h('p', {className: 'ca-mode-hint ca-batch-entry-hint'},
          '这里用于创建新批次；已有活动批次时，请在左侧「当前批次」点「添加 PR」追加。'))),
      !local && repoLockCollapse.present && h('div', {
        ref: repoLockCollapse.ref,
        className: 'fp-jelly-collapse',
        style: repoLockCollapse.exiting ? {pointerEvents: 'none'} : undefined,
      },
        h('section', {className: 'ca-pulls ca-repo-lock'},
          h('div', {className: 'ca-pulls-head'},
            h('div', null,
              h('strong', null, '仓库锁'),
              h('p', {className: 'ca-pull-repo', title: pullRepo}, pullRepo
                ? `当前项目：${displayRepoName(pullRepo)}${repoLock?.repository ? ' · ' + repoLock.repository : ''}`
                : '请先在侧栏的「项目设置」中选择 Git 仓库。')),
            h('div', {className: 'ca-pulls-tools'},
              h(Button, {
                type: 'button', size: 'sm', onClick: loadRepoLock,
                disabled: !pullRepo || repoLockBusy,
              }, repoLockBusy ? '读取中…' : '刷新仓库锁'))),
          repoLockError && h('p', {className: 'ca-error', role: 'alert'}, repoLockError),
          !pullRepo && h('p', {className: 'ca-pull-empty'}, '请先选择 Git 仓库。'),
          pullRepo && repoLock && !repoLockInfo
            && h('p', {className: 'ca-pull-empty'},
              `当前仓库 ${repoLock.repository || pullRepo} 没有冲突处理锁。`),
          pullRepo && repoLockInfo && h('div', {
            className: 'ca-repo-lock-card' + (repoLockInfo.lost ? ' ca-warning' : ''),
          },
            h('p', {role: 'status'},
              `${sessions.some(item => item.batch?.agent_session_id === repoLockInfo.session_id)
                ? '批次集成锁' : 'PR #' + (repoLockInfo.pr || '?')} · ${repoLockInfo.phase || '未知阶段'} · 会话 ${repoLockInfo.session_id || '未知'}`,
              h('br'),
              `获取于 ${repoLockInfo.acquired ? new Date(repoLockInfo.acquired).toLocaleString() : '未知'}`,
              ` · 最后续期 ${repoLockInfo.renewed ? new Date(repoLockInfo.renewed).toLocaleString() : '未知'}`,
              h('br'),
              repoLockInfo.lost
                ? repoLockInfo.session_exists === false
                  ? '锁已失联，且本机已找不到对应会话，可直接释放。'
                  : '锁已失联，请核实后手动释放。'
                : '锁仍在有效期内，暂不能从本入口释放。'),
            repoLockInfo.lost && h('div', {className: 'ca-actions'},
              h('input', {
                'aria-label': '仓库锁操作者', placeholder: '操作者', value: repoLockActor,
                onChange: event => setRepoLockActor(event.target.value),
              }),
              h('input', {
                'aria-label': '仓库锁释放原因', placeholder: '释放原因', value: repoLockReason,
                onChange: event => setRepoLockReason(event.target.value),
              }),
              h(Button, {
                type: 'button', disabled: repoLockBusy || !repoLockActor.trim() || !repoLockReason.trim(),
                onClick: releaseRepoLock,
              }, '手动释放失联锁'))))),
      h('div', {className: 'ca-workspace'},
        (!!sessions.length || batch) && h('aside', {className: 'ca-sidebar'},
          current && current.batch.id !== batch?.id && h('section', {className: 'ca-progress'},
            h('strong', null, '当前批次 · ', conflictBatchStatusLabel(current.batch.status, current.batch, current)),
            h('small', null, current.batch.agent_session_id
              ? '可向当前批次添加其他开放 PR，由 Agent 决定合并顺序。'
              : `PR #${current.pr_number} 属于当前批次；可继续添加其他开放 PR 到队尾。`),
            h('div', {className: 'ca-current-batch-actions'},
              appendableBatch(current.batch) && h(Button, {
                type: 'button', size: 'sm', variant: 'filled',
                disabled: batchBusy || batchActionBusy || merging || busy || !!pendingAction
                  || (settling && current.batch.status !== 'paused'),
                title: '打开当前批次并选择要追加的开放 PR',
                onClick: openCurrentPicker,
              }, '添加 PR'),
              h(Button, {type: 'button', size: 'sm', onClick: () => load(current.batch.agent_session_id || current.id)},
                current.batch.agent_session_id ? '打开当前批次' : `打开当前批次 · PR #${current.pr_number}`))),
          batch && h('section', {className: 'ca-progress', 'aria-label': '批次进度'},
            h('div', {className: 'ca-queue-heading'},
              h('strong', null, current?.batch.id === batch.id ? '当前批次' : '会话所属批次'),
              canAppend && h(Button, {
                type: 'button', size: 'sm', variant: 'filled', 'aria-expanded': !!picking,
                disabled: batchBusy || batchActionBusy || merging || busy || !!pendingAction || (settling && batch.status !== 'paused'),
                onClick: picking ? () => setPicker(null) : openPicker,
              }, picking ? '取消添加' : '添加 PR')),
            batch.status !== 'terminated' && (!pullRepo || (detail.repo_root
              && conflictRepoKey(detail.repo_root) !== repoKey))
              && h('small', null, '请切换到此批次所在的项目后添加 PR。'),
            picking && h('section', {className: 'ca-picker', 'aria-label': '添加到当前批次'},
              h('div', {className: 'ca-queue-heading'},
                h('strong', null, '加入当前批次'),
                h(Button, {type: 'button', size: 'sm', disabled: pullBusy || batchBusy,
                  onClick: openPicker}, pullBusy ? '同步中…' : '重新同步')),
              h('small', {className: 'ca-picker-hint'},
                `${displayRepoName(pullRepo)} · main · ${batch.agent_session_id ? '勾选开放 PR 加入批次，由 Agent 决定合并顺序' : '勾选开放 PR 后按编号升序追加到队尾'}`),
              pullError && h('p', {className: 'ca-error', role: 'alert'}, pullError),
              !pullBusy && !pullError && (pulls.length
                ? h('div', {className: 'ca-picker-list'}, pulls.map(pull => {
                    const reason = unavailable(pull)
                    return h('label', {key: pull.number},
                      h('input', {type: 'checkbox', 'aria-label': `选择 PR #${pull.number} 加入当前批次`,
                        disabled: !!reason || batchBusy,
                        checked: appendNumbers.includes(pull.number),
                        onChange: event => {
                          const sha = event.target.checked ? pull.head.sha : undefined
                          setPicker(prev => ({...prev, heads: {...prev.heads, [pull.number]: sha}}))
                        }}),
                      h('span', null, `#${pull.number} · ${pull.title || pull.head?.ref || ''}`),
                      reason && h('small', {className: 'ca-picker-reason'}, reason))
                  }))
                : h('small', null, '暂无开放 PR')),
              h('small', null, batch.agent_session_id
                ? (appendNumbers.length ? '已选 · ' + appendNumbers.map(n => '#' + n).join('、') : '可多选，合并顺序由 Agent 决定')
                : appendNumbers.length ? '追加顺序 · ' + appendNumbers.map(n => '#' + n).join(' → ') : '可多选，按编号升序追加到队尾'),
              h(Button, {type: 'button', size: 'sm', variant: 'filled',
                disabled: !appendNumbers.length || pullBusy || batchBusy || batchActionBusy || !!pullError || merging || busy || !!pendingAction,
                onClick: appendSelectedToBatch}, `加入当前批次（${appendNumbers.length}）`)),
            !batch.agent_session_id && queuedBatchRows.length > 0 && h('small', {className: 'ca-batch-queue', role: 'status'},
              `后续排队（${queuedBatchRows.length}） · `
              + queuedBatchRows.map(row =>
                `PR #${row.pr_number}`
              ).join(' → ')),
            !batch.agent_session_id && h('div', {className: 'ca-progress-head'},
              h('strong', {role: 'status'}, modes[batch.merge_mode] || modes.manual,
                ' · ', batch.status === 'completed' ? '批次已完成'
                  : waitingCI ? '等待 GitHub CI' : conflictBatchStatusLabel(batch.status, batch, detail, merging),
                !other && ` · PR #${detail.pr_number}`,
                !other && detail.batch_total && ` · 第 ${detail.batch_position}/${detail.batch_total} 条`),
              !other && h('small', {className: 'ca-lock-status'}, conflictLockLabel(detail),
                detail.review_lock_until && ' · 保留至 ' + new Date(detail.review_lock_until).toLocaleTimeString('zh-CN', {hour12: false}),
                detail.status === 'awaiting_acceptance' && ' · 验收时重新核对主线和 PR'),
              other && actions[batch.status]
                ? h(Button, {type: 'button', size: 'sm', onClick: () => load(batch.current_session_id)}, '查看当前 PR')
                : (actions[batch.status] || []).filter(action => !canAccept || action !== 'skip').map(action => h(Button, {
                    type: 'button', size: 'sm', key: action,
                    disabled: batchBusy || merging || busy || !!pendingAction || (settling && action !== 'terminate'),
                    onClick: () => control(action),
                  }, waitingCI && action === 'retry' ? '继续核对 CI' : actionNames[action])),
              currentRemoval?.allowed && h(Button, {
                type: 'button', size: 'sm',
                'aria-label': `将 PR #${detail.pr_number} 移出批次`,
                title: currentRemoval.blocked
                  ? '当前 PR 正在处理或仍持有仓库锁，请先暂停、跳过或释放锁'
                  : '仅解除批次归属，从会话列表收起；保留对话、分支与工作树',
                disabled: batchBusy || merging || busy || !!pendingAction
                  || settling || !!sessionMaintenance || currentRemoval.blocked,
                onClick: () => removePullFromBatch(currentRemoval.row),
              }, '移出批次')),
              Boolean(batch.watch_new_prs) && h(Button, {
                type: 'button', size: 'sm',
                'aria-label': '取消持续发现后续 PR',
                title: '关闭持续发现后续 PR；已加入的 PR 会继续处理',
                disabled: batchBusy || !!sessionMaintenance,
                onClick: stopWatching,
              }, '取消持续发现'),
              settling && h('small', {role: 'status'}, '等待当前操作到达安全点并释放仓库锁。'),
            processing && h('small', {role: 'status'}, pendingAction
              ? `已请求${actionNames[pendingAction]}，等待安全点生效。` : '终止会停止任务并释放锁。已发出的推送或合并需先确认结果。'),
            !batch.agent_session_id && needsHelp && h('p', {role: 'alert', className: 'ca-error'},
              waitingCI ? '等待 CI 完成 · ' : '批次待人工处理 · ', diagnostic || '请检查当前 PR 的测试结果和执行记录。')),
          h('div', {className: 'ca-sessions'},
            visibleSessions.length > 0 && h('div', {className: 'ca-session-bulk-bar'},
              h('div', {className: 'ca-session-bulk-head'},
                h('label', {className: 'ca-session-select-all'},
                  h('input', {
                    type: 'checkbox',
                    'aria-label': '全选可管理会话',
                    checked: bulkAllSelected,
                    'aria-checked': bulkPartiallySelected ? 'mixed' : bulkAllSelected,
                    disabled: !bulkManageableSessions.length || bulkBusy,
                    ref: node => { if (node) node.indeterminate = bulkPartiallySelected },
                    onChange: event => toggleAllBulkSessions(event.target.checked),
                  }),
                  h('span', null, bulkAllSelected
                    ? '取消全选'
                    : `全选可管理（${bulkManageableSessions.length}）`)),
                h('span', {className: 'ca-session-selected-count'},
                  bulkSelectedSessions.length ? `已选 ${bulkSelectedSessions.length}` : '未选择')),
              bulkSelectedSessions.length > 0 && h('div', {className: 'ca-session-bulk-actions'},
                h('span', {className: 'ca-session-bulk-hint'}, bulkBlockedSelected
                  ? `运行中 ${bulkBlockedSelected} 条将跳过`
                  : '运行中会话不可批量删除'),
                h(Button, {
                  type: 'button', size: 'sm', className: 'ca-session-bulk-delete',
                  disabled: bulkBusy, onClick: bulkDeleteConversations,
                }, bulkBusy ? '批量删除中…' : `批量删除（${bulkSelectedSessions.length}）`))),
            executingSessions.length > 0 && h('strong', {className: 'ca-conversations-title'}, '正在执行'),
            executingSessions.map(session => renderSessionRow(session)),
            activeSessions.length > executingSessions.length && h('strong', {className: 'ca-conversations-title'}, '会话记录'),
            activeSessions.filter(item => !executingSessions.includes(item)).map(session => renderSessionRow(session)),
            h('button', {
              type: 'button', className: 'ca-archive-toggle',
              'aria-expanded': showArchived,
              onClick: () => setShowArchived(value => !value),
            }, `${showArchived ? '收起' : '展开'}已归档（${archivedSessions.length}）`),
            archivedCollapse.present && h('div', {
              ref: archivedCollapse.ref,
              className: 'fp-jelly-collapse',
              style: archivedCollapse.exiting ? {pointerEvents: 'none'} : undefined,
            },
              archivedSessions.map(session => renderSessionRow(session, true))))),
        (sessions.length > 0 || !local || openPanel !== 'worktrees') && !detail && h('div', {
          className: 'ca-welcome' + (sessions.length ? '' : ' is-empty'),
          style: {gridColumn: sessions.length ? 'auto' : '1 / -1'},
        },
          h('div', null,
            h('strong', null, sessions.length ? '选择一个合并会话' : '暂无合并会话'),
            h('p', null, sessions.length > 0
              ? '打开已有会话，查看执行记录和验证结果。'
              : local ? '收起执行器配置后即可选择工作树。'
              : !cli ? '先点击右上角「执行器配置」选择本机 CLI，再同步并选择待处理 PR。'
              : openPanel === 'pulls' ? '选择一个远端 PR 或需求即可开始合并。'
              : '收起当前面板后即可同步并选择远端 PR。'))),
        detail?.batch?.agent_session_id
          ? activeBatchDetail ? renderBatchDetail(activeBatchDetail)
            : h('article', {className: 'ca-detail ca-batch-detail', role: 'status'},
                '正在加载单 Agent 批次详情…',
                h(Button, {type: 'button', size: 'sm', onClick: () => load(detail.batch.agent_session_id)}, '刷新批次详情'))
          : detail && h('article', {
          className: 'ca-detail', ref: detailPane, tabIndex: -1, 'aria-busy': !!sessionPending,
        },
          h('div', {className: 'ca-summary'},
            h('div', {className: 'ca-title'},
              h('strong', null, local ? detail.requirement_title : `PR #${detail.pr_number || '—'} · ${detail.pr_title || detail.requirement_title || ''}`),
              prTarget && h(Button, {
                type: 'button', size: 'sm', disabled: !GitHubPR,
                onClick: () => openPrDetail(prTarget.number, prTarget.repo),
              }, '查看 PR 详情'),
              h('span', {className: 'ca-state-' + detail.status},
                conflictBatchStatusLabel(detail.status, batch, detail, merging))),
            local ? h('div', {className: 'ca-local-paths'},
              h('p', null, '源工作树 · ', detail.local_source_path, ' · ', detail.local_head.slice(0, 10)),
              h('p', null, '目标工作树 · ', detail.local_target_path || '未检出，仅更新本地分支引用', ' · ', detail.local_base.slice(0, 10) || '等待最新基线'),
              h('p', null, '候选工作树 · ', detail.worktree_deleted ? '已清理' : detail.local_base ? detail.worktree_path : '等待创建',
                detail.local_candidate && ' · ' + detail.local_candidate.slice(0, 10)))
              : h('p', {className: 'ca-branch'}, `${detail.pr_head_ref || detail.branch || ''} → ${detail.base_branch || 'main'}`),
            h('div', {className: 'ca-detail-meta'},
              h('span', null, '处理阶段 · ', conflictStageLabel(detail)),
              reviewDigest.conflicts.length
                ? h('div', {className: 'ca-conflict-files', 'aria-label': '冲突文件'},
                    h('span', null, '冲突文件'),
                    reviewDigest.conflicts.map(file => h('code', {key: file}, file)))
                : h('span', null, '无冲突文件记录')),
            canAccept && h('section', {className: 'ca-review', 'aria-label': '人工验收'},
              h('div', {className: 'ca-review-head'},
                h('div', null,
                  h('strong', {role: 'status'}, '待人工验收 · ', reviewDigest.result),
                  h('small', null, '核对改动和测试结果，验收通过后合并。有问题可填写说明退回修复。')),
                prTarget && h(Button, {
                  type: 'button', size: 'sm', disabled: !GitHubPR,
                  onClick: () => openPrDetail(prTarget.number, prTarget.repo),
                }, 'PR 详情与处理'),
                (detail.delivery_pr_url || detail.pr_url) && h('a', {
                  href: detail.delivery_pr_url || detail.pr_url, target: '_blank', rel: 'noreferrer',
                }, `查看 PR #${detail.delivery_pr_number || detail.pr_number}`)),
              h('div', {className: 'ca-review-launch'},
                h('div', null,
                  h('strong', null, '候选版本'),
                  h('small', null, local ? '在候选工作树启动，目标工作树保持原样。'
                    : '将在本机运行该 PR 的代码。请确认来源可信，再启动并核对双方功能。')),
                h(Button, {
                  type: 'button', disabled: reviewBusy, onClick: launchCandidate,
                }, launching ? '正在启动…' : '启动候选版本'),
                currentLaunch && h('p', {role: 'status'}, currentLaunch.message,
                  candidateUrl && ' ',
                  candidateUrl && h('a', {
                    href: candidateUrl, target: '_blank', rel: 'noreferrer',
                  }, '打开候选版本'))),
              h('div', {className: 'ca-review-actions'},
                h(Button, {
                  type: 'button', variant: 'filled', disabled: reviewBusy, onClick: accept,
                }, merging ? '合并中…' : local ? '验收并合入本机 ' + detail.base_branch : '验收通过并合并 PR'),
                batch && actions[batch.status]?.includes('skip') && h(Button, {
                  type: 'button', disabled: reviewBusy || !!pendingAction, onClick: () => control('skip'),
                }, '跳过此 PR')),
              h('div', {className: 'ca-review-return'},
                h('label', {htmlFor: 'ca-review-instruction-' + detail.id}, '退回修复说明'),
                h('textarea', {
                  id: 'ca-review-instruction-' + detail.id,
                  'aria-label': '退回修复说明',
                  rows: 2,
                  value: drafts[detail.id] || '',
                  disabled: reviewBusy || batchBlocked,
                  placeholder: '说明需要保留的功能、失败用例或验收问题',
                  onChange: event => setDrafts(prev => ({...prev, [detail.id]: event.target.value})),
                }),
                h(Button, {
                  type: 'button', disabled: reviewBusy || batchBlocked || !(drafts[detail.id] || '').trim(),
                  onClick: run,
                }, busy ? '正在退回…' : '退回修复并重跑')),
              h('div', {className: 'ca-review-block'},
                h('h3', null, '冲突处理摘要'),
                h('p', null, reviewDigest.summary
                  || 'Agent 尚未生成文字摘要，请结合下方测试清单验收。')),
              h('details', {className: 'ca-review-block'},
                h('summary', null, '测试清单与选择原因'),
                reviewDigest.tests.length
                  ? h('ul', {className: 'ca-review-tests'},
                      reviewDigest.tests.map(test => h('li', {key: test.file},
                        h('div', null,
                          h('strong', null, test.file),
                          h('span', {
                            className: test.status === 'passed' ? 'ca-test-passed' : 'ca-test-pending',
                          }, conflictTestStatusLabel(test))),
                        h('small', null, [
                          test.required ? '必跑' : '按改动选测',
                          test.selection_reason,
                          test.failures?.length && `失败 ${test.failures.length} 项`,
                        ].filter(Boolean).join(' · ')),
                        test.cases?.map(item => h('small', {key: item.id},
                          item.name || item.id, ' · ', conflictTestStatusLabel(item), ' · ', item.reason || '必跑')),
                        test.failures?.map(failure => h('small', {
                          key: failure.id, className: 'ca-test-failure',
                        }, `${failure.kind} · ${failure.case}`)))))
                  : h('p', null, reviewDigest.result))),
            (detail.source_kind === 'github_pr' || detail.batch || integration) && h('section', {
              className: 'ca-tree-map', 'aria-label': '工作树位置',
            },
            h('article', {className: 'ca-tree-card ca-tree-integration'},
              h('div', {className: 'ca-tree-head'},
                h('span', {className: 'ca-tree-label'}, '统一合并工作树'),
                h('span', {className: 'ca-tree-badge'}, integration ? '批次共享' : '待创建')),
              h('code', {
                className: 'ca-tree-path' + (integrationPath ? '' : ' is-empty'),
                title: integrationPath,
              }, integrationPath || '首次合入时按需创建'),
              h('div', {className: 'ca-tree-meta'},
                integration?.branch && h('span', null, integration.branch),
                integration && h('span', null, `目标 ${integration.base_branch || detail.base_branch || 'main'}`),
                integration && h('span', null, `HEAD ${integrationHead || '等待首次同步'}`))),
            h('article', {className: `ca-tree-card ca-tree-pr ca-tree-tone-${prWorktree.tone}`},
              h('div', {className: 'ca-tree-head'},
                h('span', {className: 'ca-tree-label'}, `PR #${detail.pr_number || '—'} · 本 PR 工作树`),
                h('span', {className: 'ca-tree-badge'}, prWorktree.label),
                canComplete && detail.source_kind === 'github_pr' && h(Button, {
                  type: 'button', size: 'sm', disabled: !!sessionPending,
                  onClick: cleanWorktree,
                }, sessionPending === 'cleanup' ? '清理中…' : detail.cleanup_reason
                  ? '重试清理工作树' : '清理 PR 工作树')),
              h('code', {
                className: 'ca-tree-path' + (detail.worktree_path ? '' : ' is-empty'),
                title: detail.worktree_path || '',
              }, detail.worktree_path || prWorktree.note),
              h('div', {className: 'ca-tree-meta'},
                detail.pr_head_ref || detail.branch
                  ? h('span', null, detail.pr_head_ref || detail.branch)
                  : null,
                detail.worktree_path && prWorktree.note && h('span', null, prWorktree.note),
                detail.base_branch && h('span', null, `目标 ${detail.base_branch}`)))),
            detail.context_mode && h('span', {className: 'ca-session-badge'},
              '最近对话 · ', ({manual_resume: '沿用原会话', fresh_rework: '重新载入上下文', fresh: '新会话'})[detail.context_mode] || '新会话'),
            detail.external_session_id && h('span', {className: 'ca-session-badge'}, '支持续聊'),
            detail.context_summary && h('details', {className: 'ca-memory'}, h('summary', null, '工作记忆摘要'), h('p', null, detail.context_summary))),
          (detail.status === 'completed' || detail.status === 'merged_cleaned')
            && h('p', {className: 'ca-notice', role: 'status'},
              detail.pr_state === 'merged'
                ? local ? `已合入本机 ${detail.base_branch}，未推送。` : `PR 已合并${detail.worktree_deleted ? '，工作树已清理' : ''}。`
                : '本地冲突处理已完成。请查看 Agent 回复和执行记录。'),
          detail.status === 'cancelled' && h('p', {className: 'ca-notice', role: 'status'}, '已停止冲突处理。'),
          detail.cleanup_reason && h('p', {className: 'ca-notice', role: 'status'},
            '工作树清理受阻 · ', detail.cleanup_reason),
          detail.status === 'failed' && failureReason
            && h('div', {className: 'ca-error-card', role: 'alert'},
            h('strong', null, '执行失败'),
            h('p', null, failureReason)),
          h('div', {className: 'ca-info', key: 'info-' + detail.id},
            h(ConflictTestTriage, {
              report: detail.triage,
              disabled: followupBusy || running(detail.status),
              onFollowup: createFollowup,
              open: activeInfoPanel === 'tests',
              onOpenChange: open => setInfoPanel(open ? 'tests' : ''),
            }),
            h('details', {
              id: 'ca-info-pr',
              className: 'ca-fold',
              open: activeInfoPanel === 'pr',
              'data-info-panel': 'pr',
            },
              h('summary', {
                'aria-controls': 'ca-info-pr',
                'aria-expanded': activeInfoPanel === 'pr',
                onClick: event => {
                  if (event && typeof event.preventDefault === 'function') event.preventDefault()
                  toggleInfoPanel('pr')
                },
              }, local ? '候选工作树与处理记录' : 'PR 详情、工作树与处理记录'),
              h('div', {className: 'ca-pr-info'},
                prTarget && h(Button, {
                  type: 'button', size: 'sm', disabled: !GitHubPR,
                  onClick: () => openPrDetail(prTarget.number, prTarget.repo),
                }, '打开 PR 处理面板'),
                detail.pr_url && h('a', {href: detail.pr_url, target: '_blank', rel: 'noreferrer'},
                  `${detail.pr_head_repo || ''} #${detail.pr_number}`),
                !!detail.delivery_pr_number && detail.delivery_pr_number !== detail.pr_number &&
                  h('p', null, '交付 PR ', detail.delivery_pr_url
                    ? h('a', {href: detail.delivery_pr_url, target: '_blank', rel: 'noreferrer'}, '#' + detail.delivery_pr_number)
                    : '#' + detail.delivery_pr_number),
                !local && h('p', null, detail.pr_body || '（无 PR 描述）'),
                h('div', {className: 'ca-pr-meta'},
                  h('p', null, '处理阶段 · ', conflictStageLabel(detail)),
                  h('p', null, '测试结果 · ',
                    currentRow?.test_result || detail.triage?.summary || reviewDigest.result),
                  h('p', null, '冲突文件 · ',
                    reviewDigest.conflicts.length ? reviewDigest.conflicts.join('、') : '无冲突文件记录'),
                  failureReason && h('p', {className: 'ca-pr-failure'}, '失败原因 · ', failureReason),
                  detail.cleanup_reason && h('p', {className: 'ca-pr-failure'},
                    '工作树保留 · ', detail.cleanup_reason)),
                h('code', null, detail.worktree_path || '', detail.worktree_deleted ? ' · 工作树已清理' : !detail.worktree_path || (local && !detail.local_base) ? '工作树待按需创建' : detail.worktree_exists === false ? ' · 工作树缺失' : ''))),
            !local && h('details', {
              id: 'ca-info-lock',
              className: 'ca-fold' + (lock?.lost ? ' ca-warning' : ''),
              open: activeInfoPanel === 'lock',
              'data-info-panel': 'lock',
            },
              h('summary', {
                'aria-controls': 'ca-info-lock',
                'aria-expanded': activeInfoPanel === 'lock',
                onClick: event => {
                  if (event && typeof event.preventDefault === 'function') event.preventDefault()
                  toggleInfoPanel('lock')
                },
              }, '仓库锁', h('span', null, lock ? (lock.lost ? '已失联' : `使用中 · ${lock.phase}`) : '本会话未持锁')),
              h(Button, {type: 'button', size: 'sm', disabled: lockBusy, onClick: () => lockRequest()},
                lockBusy ? '查询中…' : '刷新远端锁'),
              lock && h('p', {role: 'status'},
                `PR #${lock.pr || '?'} · ${lock.phase} · 会话 ${lock.session_id} · v${lock.version || 0}`,
                h('br'), `获取：${lock.acquired ? new Date(lock.acquired).toLocaleString() : '未知'}`,
                ` · 最近续期：${lock.renewed ? new Date(lock.renewed).toLocaleString() : '未知'}`,
                lock.lost ? '。续期已中断，请核实后释放或接管。'
                  : lock.session_id !== detail.id && '。请等待该阶段结束后重试。'),
              lock && (lock.lost || (lock.local && lock.phase === '冲突处理')) && h('div', {className: 'ca-actions'},
                h('input', {'aria-label': '操作者', placeholder: '操作者', value: actor,
                  onChange: e => setActor(e.target.value)}),
                h('input', {'aria-label': '操作原因', placeholder: '操作原因', value: reason,
                  onChange: e => setReason(e.target.value)}),
                h(Button, {type: 'button', disabled: lockBusy || !actor.trim() || !reason.trim(),
                  onClick: () => lockRequest('release')}, '手动释放'),
                lock.lost && !executing && !batchBlocked && h(Button, {
                  type: 'button', disabled: lockBusy || !actor.trim() || !reason.trim(),
                  onClick: () => lockRequest('takeover'),
                }, '接管并重新处理')))),
          h(ConflictChat, {
            key: detail.id, session: detail, draft: drafts[detail.id] || '',
            onDraft: value => setDrafts(prev => ({...prev, [detail.id]: value})),
            onRun: run, onStop: processing || settling ? null : cancel, busy: busy || merging || batchBusy, stopping,
            blocked: batchBlocked,
          }),
          h('div', {className: 'ca-actions'},
            local && !!detail.turn_claimed && !executing && !mergedPR(detail) && h(Button, {
              type: 'button', disabled: stopping || reviewBusy, onClick: cancel,
            }, '停止并释放队列'),
            h(Button, {type: 'button', disabled: protectedSession || (local && !!detail.turn_claimed), onClick: () => archive(Boolean(detail.archived))},
              sessionPending === 'archive' ? '归档中…'
                : sessionPending === 'restore' ? '恢复中…'
                  : detail.archived ? '恢复对话' : '归档对话'),
            h(Button, {type: 'button', disabled: protectedSession, onClick: async () => {
              if (!await confirm({
                title: '删除对话',
                message: local ? '确定删除此对话？源、目标和候选工作树都会保留。' : `确定删除此对话？${detail.source_kind === 'github_pr' ? '远端 PR 会话会同步清理临时工作树与临时分支。' : '需求会话会保留需求工作树。'}`,
                confirmLabel: '删除',
                cancelLabel: '取消',
                danger: true,
              })) return
              await deleteConversation(false)
            }}, sessionPending === 'delete' ? '删除中…' : '删除对话'),
            canComplete && detail.source_kind !== 'github_pr' && h(Button, {
              type: 'button', disabled: !!sessionPending, onClick: cleanWorktree,
            }, sessionPending === 'cleanup' ? '清理中…' : detail.cleanup_reason ? '重试清理工作树'
              : local ? '清理候选工作树' : '核对已完成并清理工作树')))),
        activeBatchDetail && renderBatchChat(activeBatchDetail),
        confirmDialog)
  }
}
