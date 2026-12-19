import {request} from './main-agents.js'

const BILLING_LABELS = {
  membership: '会员订阅',
  api: 'API 按量',
  free: '免费',
  none: '未付费 / 不可用',
  unknown: '未确认',
}

const BILLING_ITEMS = Object.entries(BILLING_LABELS).map(([value, label]) => ({value, label}))
const EFFORT_LABELS = {'': '跟随 CLI / Magpie 默认', low: '低 (low)', medium: '中 (medium)', high: '高 (high)', xhigh: '极高 (xhigh)', max: '最高 (max)'}
function effortLabel(value) { return EFFORT_LABELS[value] || value }
function effortItems(efforts = []) { return [{value: '', label: EFFORT_LABELS['']}, ...efforts.map(value => ({value, label: effortLabel(value)}))] }
const MODE_ITEMS = [
  {value: 'readonly', label: '只读检查'},
  {value: 'code', label: '可修改 Worktree'},
]
const PERMISSION_LABELS = {
  readonly: '只读',
  code: '可写',
  any: '只读 / 可写',
}
const PERMISSION_ITEMS = Object.entries(PERMISSION_LABELS).map(([value, label]) => ({value, label}))
const SCORE_ITEMS = Array.from({length: 10}, (_, index) => ({
  value: String(index + 1),
  label: `${index + 1} 分`,
}))
const EMPTY_CANDIDATES = {api: [], cli: []}
const API_MODE_ITEMS = [
  {value: 'official', label: '官方登录 / 本机默认（含 Magpie）'},
  {value: 'provider', label: '复用第三方 API 渠道（模型与密钥）'},
  {value: 'custom', label: '自定义 Base URL + API Key'},
]

function apiModeSummary(item) {
  if (item.api_mode === 'provider') return `第三方渠道 · ${item.api_profile_name || item.api_profile_id || '未选择'}`
  if (item.api_mode === 'custom') return `自定义 API${item.api_key_hint ? ` · ${item.api_key_hint}` : ''}`
  return ''
}

function keyOf(item) {
  return `${item.kind}:${item.id}`
}

function moneyLabel(value) {
  return BILLING_LABELS[value] || value || '未确认'
}

function itemPayload(item, overrides = {}) {
  return {
    enabled: item.enabled ?? true,
    display_name: item.display_name || '',
    model: item.selected_model || '',
    reasoning_effort: item.reasoning_effort || '',
    source: item.source || '',
    billing: item.billing || (item.kind === 'api' ? 'api' : 'unknown'),
    strengths: item.strengths || '',
    limitations: item.limitations || '',
    aesthetic: item.aesthetic ?? null,
    cost: item.cost ?? null,
    intelligence: item.intelligence ?? null,
    responsibilities: item.responsibilities || [],
    main_mode: item.main_mode || 'code',
    ...(item.kind === 'cli' ? {
      api_mode: item.api_mode || 'official',
      api_profile_id: item.api_profile_id || '',
      api_base_url: item.api_base_url || '',
    } : {}),
    ...overrides,
  }
}

function refValue(ref) {
  return ref?.kind && (ref?.executor_id || ref?.id)
    ? `${ref.kind}::${ref.executor_id || ref.id}`
    : ''
}

function refFromValue(value) {
  const [kind, ...rest] = String(value || '').split('::')
  const executor_id = rest.join('::')
  return kind && executor_id ? {kind, executor_id} : null
}

function executorLabel(item) {
  return `${item.kind === 'api' ? 'API' : 'CLI'} · ${item.name}`
}

function routeConditionLabels(route) {
  const conditions = route.hard_conditions || {}
  return [
    conditions.worktree_access ? '需要访问项目文件夹' : '',
    conditions.min_aesthetic ? `审美 ≥ ${conditions.min_aesthetic}` : '',
    conditions.source_differs ? '来源不同于实现者' : '',
  ].filter(Boolean)
}

function modulePayload(module) {
  return {
    id: module.id,
    enabled: !!module.enabled,
    ...(module.id === 'visual_threshold' ? {min_score: Number(module.min_score) || 7} : {}),
    ...(module.kind === 'legacy' ? {text: module.text || ''} : {}),
  }
}

export function createMainAgentRules(React, glass, Choice) {
  const h = React.createElement
  const {useCallback, useEffect, useMemo, useState} = React
  const {Button} = glass

  function RuleCard({
    item,
    expanded,
    editing,
    draft,
    removing,
    testing,
    onExpand,
    onEdit,
    onDraft,
    onSave,
    onCancel,
    onToggle,
    onRemove,
    onTest,
    onCreatePreset,
    apiProfiles = [],
  }) {
    const changed = field => value => onDraft(field, value)
    const invocation = item.invocation || {}
    const scores = [
      `审美 ${item.aesthetic || '—'}`,
      `成本 ${item.cost || '—'}`,
      `智力 ${item.intelligence || '—'}`,
    ].join(' · ')
    return h('article', {
      className: `mar-card${item.enabled ? '' : ' disabled'}`,
      'data-kind': item.kind,
    },
      h('div', {className: 'mar-card-head'},
        h('div', {className: 'mar-identity'},
          h('span', {className: `mar-kind mar-kind-${item.kind}`}, item.kind === 'api' ? 'API' : 'CLI'),
          h('div', null,
            h('strong', null, item.name),
            h('small', null, item.kind === 'api'
              ? `${String(item.protocol || '').toUpperCase()} · ${item.models?.length || 0} 个模型`
              : item.is_preset
                ? `预设 · 基于 ${item.base_name || item.base_executor_id}${item.version ? ` · ${item.version}` : ''}`
                : `${item.custom ? '自定义 Harness' : '内置 Harness'}${item.version ? ` · ${item.version}` : ''}`))),
        h('div', {className: 'mar-head-actions'},
          h('span', {className: `mar-availability${item.available ? ' ready' : ''}`},
            item.available ? '可调用' : (item.reason || '未就绪')),
          h('button', {
            type: 'button',
            className: `mar-switch${item.enabled ? ' on' : ''}`,
            role: 'switch',
            'aria-checked': item.enabled,
            onClick: () => onToggle(item),
          }, h('i', null), item.enabled ? '允许担任' : '已停用'))),

      h('div', {className: 'mar-compact-meta'},
        h('span', null, `来源 ${item.source || '未标注'}`),
        h('span', {
          className: item.workspace_access?.ready ? 'ready' : 'pending',
          title: item.workspace_access?.reason || '',
        }, item.workspace_access?.label || '项目文件夹不可访问'),
        h('span', null, moneyLabel(item.billing)),
        h('span', null, item.main_mode === 'readonly' ? '只读' : '可写'),
        item.kind === 'cli' && h('span', null, `模型 ${item.selected_model || '跟随默认'}`),
        item.kind === 'cli' && (item.supports_reasoning_effort || item.reasoning_effort) && h('span', null, `思考 ${item.reasoning_effort ? effortLabel(item.reasoning_effort) : '跟随默认'}`),
        item.kind === 'cli' && apiModeSummary(item) && h('span', null, apiModeSummary(item)),
        h('span', null, scores)),

      expanded && !editing && h(React.Fragment, null,
        h('div', {className: 'mar-detail-grid'},
          h('div', null,
            h('span', null, '擅长'),
            h('p', null, item.strengths || '尚未填写，建议在实际试跑后补充。')),
          h('div', null,
            h('span', null, '不适合'),
            h('p', null, item.limitations || '尚未填写。'))),
        h('div', {className: 'mar-invocation'},
          h('div', null,
            h('span', {className: 'mar-invoke-label'}, '只读调用'),
            h('code', null, invocation.readonly || '未定义')),
          h('div', null,
            h('span', {className: 'mar-invoke-label'}, '可写调用'),
            h('code', null, invocation.write || '未定义'))),
        h('p', {className: 'mar-card-note'}, item.kind === 'cli'
          ? '参数来自实际 CLI 适配器；主 Agent 会按当前模式选择只读或可写参数。'
          : 'API 只负责推理；需要修改文件时，由主 Agent 把任务交给可写 Harness。')),

      !editing && h('div', {className: 'mar-card-foot'},
        h('div', {className: 'mar-card-tools'},
          h('button', {
            type: 'button',
            className: 'mar-text-button',
            onClick: () => onExpand(item),
            'aria-expanded': expanded,
          }, expanded ? '收起详情' : '展开详情'),
          h(Button, {type: 'button', size: 'sm', onClick: () => onEdit(item)}, '编辑规则'),
          item.kind === 'cli' && h(Button, {type: 'button', size: 'sm', onClick: () => onCreatePreset(item)}, '复制为新预设'),
          item.kind === 'cli' && expanded && h(Button, {
            type: 'button',
            size: 'sm',
            onClick: () => onTest(item),
            disabled: !item.available || testing,
          }, testing ? '试跑中…' : '试跑 CLI')),
        h('button', {
          type: 'button',
          className: 'mar-remove',
          onClick: () => onRemove(item),
          disabled: removing,
        }, removing ? '移除中…' : '移除规则')),

      editing && h('form', {
        className: 'mar-editor',
        onSubmit: event => {
          event.preventDefault()
          onSave(item, draft)
        },
      },
        item.kind === 'cli' && h('label', null, '显示名称', h('input', {type: 'text', maxLength: 120, value: draft.display_name || '', onChange: event => changed('display_name')(event.target.value), placeholder: '留空使用默认名称，例如 Codex · 强推理'})),
      item.kind === 'cli' && h('label', null, '模型（留空跟随 CLI / Magpie 默认）',
        h('input', {type: 'text', maxLength: 200, value: draft.model || '', onChange: event => changed('model')(event.target.value), placeholder: '留空跟随 CLI / Magpie 默认，可自由输入模型名或路由组'}),
        h('div', {className: 'mar-model-chips'}, ...(item.recommended_models || item.models || []).map(model => h('button', {key: model, type: 'button', onClick: () => changed('model')(model)}, model)), draft.model && h('button', {type: 'button', onClick: () => changed('model')('')}, '恢复默认'))),
      item.kind === 'cli' && h('label', null, '思考强度', item.supports_reasoning_effort
        ? h(Choice, {value: draft.reasoning_effort || '', items: effortItems(item.reasoning_efforts), onValueChange: changed('reasoning_effort')})
        : h('small', {className: 'mar-field-hint'}, '该 CLI 暂不支持命令行思考强度参数（将跟随 CLI / Magpie 默认）')),
      item.kind === 'cli' && item.supports_third_party_api && h('div', {className: 'mar-cli-api-box'},
        h('label', null, '认证 / API 来源', h(Choice, {value: draft.api_mode || 'official', items: API_MODE_ITEMS, onValueChange: changed('api_mode')})),
        draft.api_mode === 'provider' && h('label', null, '选择已保存的 API 渠道', h(Choice, {value: draft.api_profile_id || '', items: [{value: '', label: '请选择第三方 API 渠道'}, ...apiProfiles.map(profile => ({value: profile.id, label: `${profile.name} (${String(profile.protocol || '').toUpperCase()}${profile.available ? '' : ' · 未就绪'})`}))], onValueChange: changed('api_profile_id')})),
        draft.api_mode === 'custom' && h(React.Fragment, null,
          h('label', null, '第三方 Base URL', h('input', {type: 'text', maxLength: 500, value: draft.api_base_url || '', onChange: event => changed('api_base_url')(event.target.value), placeholder: '例如：https://api.example.com/v1 或 http://127.0.0.1:3425/v1'})),
          h('label', null, '第三方 API Key', h('input', {type: 'password', maxLength: 500, value: draft.api_key || '', onChange: event => { changed('api_key')(event.target.value); if (event.target.value) changed('clear_api_key')(false) }, placeholder: item.has_api_key && !draft.clear_api_key ? `已加密保存（${item.api_key_hint || '***'}），留空保持不变` : '输入第三方 API Key（本地加密存储）'}),
            item.has_api_key && !draft.clear_api_key && h('button', {type: 'button', className: 'mar-inline-clear', onClick: () => { changed('clear_api_key')(true); changed('api_key')('') }}, '清除已存密钥'),
            draft.clear_api_key && h('small', {className: 'mar-field-hint'}, '保存后将清除已存储的 API Key'))),
        h('small', {className: 'mar-field-hint'}, `${Object.values(item.api_env_map || {}).join(' / ')} 将在运行该 CLI 时注入环境变量；保持“官方登录 / 本机默认”则不注入。`)),
      h('div', {className: 'mar-editor-grid'},
          h('label', null, '计费方式',
            h(Choice, {
              value: draft.billing || 'unknown',
              items: BILLING_ITEMS,
              onValueChange: changed('billing'),
              'aria-label': `${item.name} 计费方式`,
            })),
          h('label', null, '工作区权限',
            h(Choice, {
              value: draft.main_mode || 'code',
              items: MODE_ITEMS,
              onValueChange: changed('main_mode'),
              'aria-label': `${item.name} 主 Agent 模式`,
            }))),
        h('label', null, '来源',
          h('input', {
            type: 'text',
            value: draft.source || '',
            maxLength: 60,
            onChange: event => changed('source')(event.target.value),
            placeholder: '例如 OpenAI、Anthropic、Google、DeepSeek（走 Magpie 跨厂商时填实际模型厂商）',
          })),
        h('div', {className: 'mar-editor-two'},
          h('label', null, '擅长',
            h('textarea', {
              rows: 2,
              value: draft.strengths || '',
              onChange: event => changed('strengths')(event.target.value),
              placeholder: '例如：复杂重构、边界条件排查',
            })),
          h('label', null, '不适合',
            h('textarea', {
              rows: 2,
              value: draft.limitations || '',
              onChange: event => changed('limitations')(event.target.value),
              placeholder: '例如：不擅长视觉还原、容易忽略回归',
            }))),
        h('div', {className: 'mar-score-editor'},
          ...['aesthetic', 'cost', 'intelligence'].map((field, index) =>
            h('label', {key: field},
              ['审美', '成本', '智力'][index],
              h('input', {
                type: 'number',
                min: 1,
                max: 10,
                value: draft[field] ?? '',
                onChange: event => {
                  const value = event.target.value
                  changed(field)(value === '' ? null : Math.max(1, Math.min(10, Number(value))))
                },
                placeholder: '1–10',
              })))),
        h('div', {className: 'mar-editor-actions'},
          h('span', null, '子任务归属由“任务路由”决定；这里只描述能力、来源、权限和评分。'),
          h('div', null,
            h(Button, {type: 'button', size: 'sm', onClick: onCancel}, '取消'),
            h(Button, {type: 'submit', size: 'sm', variant: 'filled'}, '保存规则')))))
  }

  function TaskRouteCard({
    route,
    executors,
    editing,
    draft,
    onEdit,
    onDraft,
    onAddFallback,
    onRemoveFallback,
    onSave,
    onCancel,
  }) {
    const changed = field => value => onDraft(field, value)
    const conditions = routeConditionLabels(route)
    const preferred = route.preferred_detail
    const fallbackItems = route.fallback_details || []
    const executorItems = [
      {value: '', label: '不指定'},
      ...executors.map(item => ({value: `${item.kind}::${item.id}`, label: executorLabel(item)})),
    ]
    const used = new Set([
      draft.preferredValue || '',
      ...(draft.fallbacks || []).map(refValue),
    ].filter(Boolean))
    const fallbackOptions = [
      {value: '', label: '添加备选执行器…'},
      ...executors
        .filter(item => !used.has(`${item.kind}::${item.id}`))
        .map(item => ({value: `${item.kind}::${item.id}`, label: executorLabel(item)})),
    ]
    return h('article', {className: `mar-route-card${editing ? ' editing' : ''}`},
      h('div', {className: 'mar-route-main'},
        h('div', {className: 'mar-route-title'},
          h('div', null,
            h('strong', null, route.title),
            h('p', null, route.description)),
          h('span', {className: `mar-route-permission ${route.permission}`},
            PERMISSION_LABELS[route.permission] || route.permission)),
        h('div', {className: 'mar-route-columns'},
          h('div', null,
            h('span', {className: 'mar-route-label'}, '首选'),
            h('strong', null, preferred?.name || '未配置'),
            preferred && h('small', null, [preferred.source, preferred.selected_model ? (preferred.route_model ? `路由模型:${preferred.route_model}` : preferred.selected_model) : '', preferred.reasoning_effort ? `思考:${preferred.reasoning_effort}` : '', preferred.available ? '可用' : preferred.reason].filter(Boolean).join(' · '))),
          h('div', null,
            h('span', {className: 'mar-route-label'}, '备选顺序'),
            fallbackItems.length
              ? h('div', {className: 'mar-route-fallbacks'},
                  ...fallbackItems.map((item, index) =>
                    h('span', {key: `${item.kind}:${item.id}`}, `${index + 1}. ${item.name}`)))
              : h('strong', {className: 'muted'}, '无')),
          h('div', null,
            h('span', {className: 'mar-route-label'}, '硬条件'),
            conditions.length
              ? h('div', {className: 'mar-route-conditions'},
                  ...conditions.map(item => h('span', {key: item}, item)))
              : h('strong', {className: 'muted'}, '无额外条件'))),
        h('div', {className: 'mar-route-foot'},
          h('span', null,
            '范围 ', h('strong', null, route.scope_hint || '按任务说明'),
            ' · 产物 ', h('strong', null, route.expected_output)),
          !editing && h('div', {className: 'mar-card-tools'},
            h(Button, {type: 'button', size: 'sm', onClick: () => onEdit(route)}, '编辑路由')))),

      editing && h('form', {
        className: 'mar-route-editor',
        onSubmit: event => {
          event.preventDefault()
          onSave(route, draft)
        },
      },
        h('div', {className: 'mar-editor-two'},
          h('label', null, '权限',
            h(Choice, {
              value: draft.permission || 'readonly',
              items: PERMISSION_ITEMS,
              onValueChange: changed('permission'),
              'aria-label': `${route.title} 权限`,
            })),
          h('label', null, '首选执行器',
            h(Choice, {
              value: draft.preferredValue || '',
              items: executorItems,
              onValueChange: changed('preferredValue'),
              'aria-label': `${route.title} 首选执行器`,
            }))),
        h('div', {className: 'mar-route-fallback-editor'},
          h('span', {className: 'mar-route-label'}, '备选顺序'),
          (draft.fallbacks || []).length > 0 && h('div', {className: 'mar-route-fallback-list'},
            ...(draft.fallbacks || []).map((ref, index) => {
              const item = executors.find(executor => `${executor.kind}::${executor.id}` === refValue(ref))
              return h('div', {key: refValue(ref)},
                h('b', null, index + 1),
                h('span', null, item?.name || ref.executor_id),
                h('button', {
                  type: 'button',
                  onClick: () => onRemoveFallback(refValue(ref)),
                  'aria-label': `移除备选 ${item?.name || ref.executor_id}`,
                }, '×'))
            })),
          fallbackOptions.length > 1 && h(Choice, {
            value: '',
            items: fallbackOptions,
            onValueChange: value => {
              if (value) onAddFallback(value)
            },
            'aria-label': `${route.title} 添加备选执行器`,
          })),
        h('div', {className: 'mar-route-hard-fields'},
          h('label', {className: 'mar-check'},
            h('input', {
              type: 'checkbox',
              checked: !!draft.worktree_access,
              onChange: event => changed('worktree_access')(event.target.checked),
            }),
            '需要访问绑定的项目文件夹'),
          h('label', {className: 'mar-check'},
            h('input', {
              type: 'checkbox',
              checked: !!draft.source_differs,
              onChange: event => changed('source_differs')(event.target.checked),
            }),
            '来源必须不同于当前实现者'),
          h('label', null, '最低审美分（可留空）',
            h('input', {
              type: 'number',
              min: 1,
              max: 10,
              value: draft.min_aesthetic ?? '',
              onChange: event => {
                const value = event.target.value
                changed('min_aesthetic')(value === '' ? null : Math.max(1, Math.min(10, Number(value))))
              },
              placeholder: '不限制',
            }))),
        h('label', null, '预期产物',
          h('input', {
            type: 'text',
            maxLength: 120,
            value: draft.expected_output || '',
            onChange: event => changed('expected_output')(event.target.value),
            placeholder: '例如：方案与任务拆分',
          })),
        h('div', {className: 'mar-editor-actions'},
          h('span', null, '用户指定优先，默认按首选和备选顺序。未指定候选时自动评分。'),
          h('div', null,
            h(Button, {type: 'button', size: 'sm', onClick: onCancel}, '取消'),
            h(Button, {type: 'submit', size: 'sm', variant: 'filled'}, '保存任务路由')))))
  }

  function TaskRoutes({
    routes,
    executors,
    editing,
    draft,
    onEdit,
    onDraft,
    onAddFallback,
    onRemoveFallback,
    onSave,
    onCancel,
  }) {
    const editingRoute = routes.find(route => route.task_type === editing)
    return h('section', {className: 'mar-routes-panel'},
      h('div', {className: 'mar-section-head'},
        h('div', null,
          h('h2', null, '子任务路由表'),
          h('p', null, '主 Agent 派发子任务时，按六类子任务的权限、项目文件夹访问、来源和审美硬条件筛选，再按配置顺序或动态能力分选择子 Agent。')),
        h('span', null, `${routes.length} 类任务`)),
      h('div', {className: 'mar-route-list'},
        ...routes.map(route => h(TaskRouteRow, {
          key: route.task_type,
          route,
          onEdit,
        }))),
      editingRoute && h(RouteEditorDrawer, {
        route: editingRoute,
        executors,
        draft,
        onDraft,
        onAddFallback,
        onRemoveFallback,
        onSave,
        onCancel,
      }))
  }

  function TaskRouteRow({route, onEdit}) {
    const conditions = routeConditionLabels(route)
    const preferred = route.preferred_detail
    const fallbackItems = route.fallback_details || []
    return h('article', {className: 'mar-route-row'},
      h('div', {className: 'mar-route-row-main'},
        h('div', {className: 'mar-route-summary'},
          h('div', {className: 'mar-route-summary-head'},
            h('strong', null, route.title),
            h('span', {className: `mar-route-permission ${route.permission}`},
              PERMISSION_LABELS[route.permission] || route.permission)),
          h('p', null, route.description)),
        h('div', {className: 'mar-route-cell'},
          h('span', {className: 'mar-route-label'}, '首选执行器'),
          h('strong', {className: preferred ? '' : 'muted'}, preferred?.name || '未配置'),
          preferred && h('small', null, [preferred.source, preferred.selected_model ? (preferred.route_model ? `路由模型:${preferred.route_model}` : preferred.selected_model) : '', preferred.reasoning_effort ? `思考:${preferred.reasoning_effort}` : '', preferred.available ? '可用' : preferred.reason].filter(Boolean).join(' · '))),
        h('div', {className: 'mar-route-cell'},
          h('span', {className: 'mar-route-label'}, '备选顺序'),
          fallbackItems.length
            ? h('div', {className: 'mar-route-fallbacks'},
                ...fallbackItems.map((item, index) =>
                  h('span', {key: `${item.kind}:${item.id}`}, `${index + 1}. ${item.name}`)))
            : h('strong', {className: 'muted'}, '无备选')),
        h('div', {className: 'mar-route-cell'},
          h('span', {className: 'mar-route-label'}, '硬条件'),
          conditions.length
            ? h('div', {className: 'mar-route-conditions'},
                ...conditions.map(item => h('span', {key: item}, item)))
            : h('strong', {className: 'muted'}, '无额外条件')),
        h('div', {className: 'mar-route-action'},
          h(Button, {type: 'button', size: 'sm', onClick: () => onEdit(route)}, '编辑路由'))),
      h('div', {className: 'mar-route-row-foot'},
        h('details', {className: 'mar-rating'},
          h('summary', null,
            route.hard_conditions?.adaptive || (!preferred && !fallbackItems.length) ? '动态评分' : '固定顺序',
            ' · 查看能力分'),
          h('p', null, '任务能力占 60%，同类任务最近 20 次的完成率占 40%，新模型从中性值起算。派发时先过滤权限、可用性和硬条件。'),
          !route.ratings?.length && h('p', null, '请先在执行器能力页添加候选。'),
          ...(route.ratings || []).map((item, i) => h('div', {key: i},
            h('strong', null, item.score + ' 分'),
            h('span', null, [item.name, item.model, !item.available && '暂不可用'].filter(Boolean).join(' · ')),
            h('span', null, item.total ? '完成 ' + item.wins + '/' + item.total : '暂无记录')))),

        h('span', null, '允许范围 · ', h('strong', null, route.scope_hint || '按任务说明')),
        h('span', null, '预期产物 · ', h('strong', null, route.expected_output))))
  }

  function RouteEditorDrawer({
    route,
    executors,
    draft,
    onDraft,
    onAddFallback,
    onRemoveFallback,
    onSave,
    onCancel,
  }) {
    useEffect(() => {
      const closeOnEscape = event => {
        if (event.key === 'Escape') onCancel()
      }
      window.addEventListener('keydown', closeOnEscape)
      return () => window.removeEventListener('keydown', closeOnEscape)
    }, [onCancel])

    const changed = field => value => onDraft(field, value)
    const preferredExecutor = executors.find(item => `${item.kind}::${item.id}` === (draft.preferredValue || ''))
    const executorItems = [
      {value: '', label: '不指定'},
      ...executors.map(item => ({value: `${item.kind}::${item.id}`, label: executorLabel(item)})),
    ]
    const used = new Set([
      draft.preferredValue || '',
      ...(draft.fallbacks || []).map(refValue),
    ].filter(Boolean))
    const fallbackOptions = [
      {value: '', label: '选择一个执行器加入备选…'},
      ...executors
        .filter(item => !used.has(`${item.kind}::${item.id}`))
        .map(item => ({value: `${item.kind}::${item.id}`, label: executorLabel(item)})),
    ]
    return h('div', {
      className: 'mar-route-drawer-backdrop',
      onMouseDown: event => {
        if (event.target === event.currentTarget) onCancel()
      },
    },
      h('aside', {
        className: 'mar-route-drawer',
        role: 'dialog',
        'aria-modal': 'true',
        'aria-label': `编辑${route.title}`,
      },
        h('header', {className: 'mar-route-drawer-head'},
          h('div', null,
            h('span', {className: 'mar-eyebrow'}, 'TASK ROUTE'),
            h('h2', null, route.title),
            h('p', null, route.description)),
          h('button', {
            type: 'button',
            className: 'mar-picker-close',
            onClick: onCancel,
            'aria-label': '关闭路由编辑',
          }, '×')),
        h('form', {
          className: 'mar-route-drawer-form',
          onSubmit: event => {
            event.preventDefault()
            onSave(route, draft)
          },
        },
          h('div', {className: 'mar-route-drawer-body'},
            h('section', {className: 'mar-drawer-section'},
              h('div', {className: 'mar-drawer-section-head'},
                h('b', null, '01'),
                h('div', null,
                  h('h3', null, '权限与首选'),
                  h('p', null, '权限先过滤执行器能力，再尝试首选执行器。'))),
              h('div', {className: 'mar-drawer-field-grid'},
                h('label', {className: 'mar-drawer-field'},
                  h('span', null, '任务权限'),
                  h(Choice, {
                    value: draft.permission || 'readonly',
                    items: PERMISSION_ITEMS,
                    onValueChange: changed('permission'),
                    'aria-label': `${route.title} 权限`,
                  })),
                h('label', {className: 'mar-drawer-field'},
                  h('span', null, '首选执行器'),
                  h(Choice, {
                    value: draft.preferredValue || '',
                    items: executorItems,
                    onValueChange: changed('preferredValue'),
                    'aria-label': `${route.title} 首选执行器`,
                  })))),
              preferredExecutor && h('div', {className: 'mar-route-model-box'},
                preferredExecutor.kind === 'cli' && h(React.Fragment, null,
                  h('label', {className: 'mar-drawer-field'}, '首选模型（可留空，覆盖执行器默认）', h('input', {type: 'text', value: draft.preferredModel || '', onChange: event => changed('preferredModel')(event.target.value), placeholder: `留空跟随执行器默认（${preferredExecutor.selected_model || 'CLI / Magpie 默认'}）`} ),
                    h('div', {className: 'mar-model-chips'}, ...(preferredExecutor.recommended_models || preferredExecutor.models || []).map(model => h('button', {key: model, type: 'button', onClick: () => changed('preferredModel')(model)}, model)), draft.preferredModel && h('button', {type: 'button', onClick: () => changed('preferredModel')('')}, '恢复跟随默认'))),
                  preferredExecutor.supports_reasoning_effort && h('label', {className: 'mar-drawer-field'}, '首选思考强度（可留空）', h(Choice, {value: draft.preferredEffort || '', items: [{value: '', label: `跟随执行器默认（${preferredExecutor.reasoning_effort ? effortLabel(preferredExecutor.reasoning_effort) : 'CLI 默认'}）`}, ...(preferredExecutor.reasoning_efforts || []).map(value => ({value, label: effortLabel(value)}))], onValueChange: changed('preferredEffort')})),
                  h('small', {className: 'mar-field-hint'}, '同一 CLI 可在不同子任务路由中分别指定不同模型与思考强度。')),
                preferredExecutor.kind === 'api' && h('label', {className: 'mar-drawer-field'}, '首选模型（可留空）', h(Choice, {value: draft.preferredModel || '', items: [{value: '', label: `跟随执行器默认（${preferredExecutor.selected_model || preferredExecutor.models?.[0] || '默认'}）`}, ...(preferredExecutor.models || []).map(model => ({value: model, label: model}))], onValueChange: changed('preferredModel')}))),

            h('section', {className: 'mar-drawer-section'},
              h('div', {className: 'mar-drawer-section-head'},
                h('b', null, '02'),
                h('div', null,
                  h('h3', null, '备选顺序'),
                  h('p', null, '首选不可用或不满足硬条件时，按这里的顺序依次尝试。'))),
              (draft.fallbacks || []).length
                ? h('div', {className: 'mar-route-fallback-list'},
                    ...(draft.fallbacks || []).map((ref, index) => {
                      const item = executors.find(executor => `${executor.kind}::${executor.id}` === refValue(ref))
                      return h('div', {key: refValue(ref)},
                        h('b', null, index + 1),
                        h('div', null,
                          h('strong', null, item?.name || ref.executor_id),
                          h('small', null, item?.source || '未标注来源')),
                        h('button', {
                          type: 'button',
                          onClick: () => onRemoveFallback(refValue(ref)),
                          'aria-label': `移除备选 ${item?.name || ref.executor_id}`,
                        }, '×'))
                    }))
                : h('div', {className: 'mar-drawer-empty'}, '还没有备选执行器。'),
              fallbackOptions.length > 1 && h(Choice, {
                value: '',
                items: fallbackOptions,
                onValueChange: value => {
                  if (value) onAddFallback(value)
                },
                'aria-label': `${route.title} 添加备选执行器`,
              })),

            h('section', {className: 'mar-drawer-section'},
              h('div', {className: 'mar-drawer-section-head'},
                h('b', null, '03'),
                h('div', null,
                  h('h3', null, '硬条件'),
                  h('p', null, '任何一项不满足，该执行器都不会被选中，也不会被悄悄替换。'))),
              h('div', {className: 'mar-condition-list'},
                h('label', {className: `mar-condition-card${draft.adaptive ? ' on' : ''}`},
                  h('input', {type: 'checkbox', checked: !!draft.adaptive,
                    onChange: event => changed('adaptive')(event.target.checked)}),
                  h('i', null), h('span', null, h('strong', null, '动态能力评分'),
                    h('small', null, '在首选和备选中按任务类型和近期表现择优，同分按原顺序。'))),
                h('label', {className: `mar-condition-card${draft.worktree_access ? ' on' : ''}`},
                  h('input', {
                    type: 'checkbox',
                    checked: !!draft.worktree_access,
                    onChange: event => changed('worktree_access')(event.target.checked),
                  }),
                  h('i', null),
                  h('span', null,
                    h('strong', null, '需要访问绑定的项目文件夹'),
                    h('small', null, 'CLI 当前可用；API 等待统一项目文件夹工具。'))),
                h('label', {className: `mar-condition-card${draft.source_differs ? ' on' : ''}`},
                  h('input', {
                    type: 'checkbox',
                    checked: !!draft.source_differs,
                    onChange: event => changed('source_differs')(event.target.checked),
                  }),
                  h('i', null),
                  h('span', null,
                    h('strong', null, '来源不同于当前实现者'),
                    h('small', null, '例如实现为 OpenAI 时，审查不能继续选 OpenAI。')))),
              h('label', {className: 'mar-drawer-field mar-drawer-number'},
                h('span', null, '最低审美分'),
                h('input', {
                  type: 'number',
                  min: 1,
                  max: 10,
                  value: draft.min_aesthetic ?? '',
                  onChange: event => {
                    const value = event.target.value
                    changed('min_aesthetic')(value === '' ? null : Math.max(1, Math.min(10, Number(value))))
                  },
                  placeholder: '不限',
                }),
                h('small', null, '留空表示不设置审美门槛。'))),

            h('section', {className: 'mar-drawer-section'},
              h('div', {className: 'mar-drawer-section-head'},
                h('b', null, '04'),
                h('div', null,
                  h('h3', null, '预期产物'),
                  h('p', null, '执行器必须返回什么，才能算完成这项任务。'))),
              h('label', {className: 'mar-drawer-field'},
                h('span', null, '交付内容'),
                h('input', {
                  type: 'text',
                  maxLength: 120,
                  value: draft.expected_output || '',
                  onChange: event => changed('expected_output')(event.target.value),
                  placeholder: '例如：方案与任务拆分',
                }))),

            h('div', {className: 'mar-drawer-rule-note'},
              h('strong', null, '选择顺序'),
              h('span', null, '用户指定优先，默认按首选和备选顺序。未指定候选时自动评分。'))),

          h('footer', {className: 'mar-route-drawer-foot'},
            h('span', null, '修改会在下一次发送主 Agent 消息时生效。'),
            h('div', null,
              h(Button, {type: 'button', onClick: onCancel}, '取消'),
              h(Button, {type: 'submit', variant: 'filled'}, '保存任务路由'))))))
  }

  function ProjectTools({tools}) {
    if (!tools.length) {
      return h('div', {className: 'mar-loading'}, '当前没有登记项目工具。')
    }
    return h(React.Fragment, null,
      ...tools.map(tool => h('section', {className: 'mar-tools-panel', key: tool.id},
        h('div', {className: 'mar-section-head'},
          h('div', null,
            h('h2', null, tool.name),
            h('p', null, tool.summary)),
          h('span', {className: `mar-tool-status ${tool.status}`}, tool.status_label || tool.status)),
        h('div', {className: 'mar-tool-why'},
          h('strong', null, '为什么 API 现在不能直接访问'),
          h('p', null, tool.why)),
        h('div', {className: 'mar-tool-access'},
          ...(tool.current_access || []).map(item => h('article', {
            className: item.ready ? 'ready' : 'pending',
            key: item.kind,
          },
            h('span', {className: `mar-kind mar-kind-${item.kind}`},
              item.kind === 'api' ? 'API' : 'CLI'),
            h('div', null,
              h('strong', null, `${item.label} · ${item.status}`),
              h('p', null, item.detail))))),
        h('div', {className: 'mar-tool-sections'},
          h('div', null,
            h('span', {className: 'mar-route-label'}, '计划提供的操作'),
            h('div', {className: 'mar-tool-chips'},
              ...(tool.operations || []).map(item => h('code', {key: item}, item)))),
          h('div', null,
            h('span', {className: 'mar-route-label'}, '接入前必须补齐'),
            h('div', {className: 'mar-tool-requirements'},
              ...(tool.requirements || []).map(item => h('article', {key: item.id},
                h('strong', null, item.title),
                h('p', null, item.detail)))))),
        h('div', {className: 'mar-tool-placeholder'},
          h('strong', null, '当前只登记接口需求，工具实现为空'),
          h('span', null, '在工具完成前，API 仍不能读写项目文件夹；CLI 继续使用自身原生目录访问。')))))
  }

  function CliPresetModal({open, baseClis, apiProfiles = [], initial, saving, onClose, onSubmit}) {
    const [values, setValues] = useState({base_executor_id: '', display_name: '', model: '', reasoning_effort: '', source: '', main_mode: 'code', billing: 'unknown', aesthetic: null, cost: null, intelligence: null, api_mode: 'official', api_profile_id: '', api_base_url: '', api_key: ''})
    useEffect(() => {
      if (open) setValues({base_executor_id: initial?.base_executor_id || initial?.id || baseClis[0]?.id || '', display_name: '', model: initial?.selected_model || '', reasoning_effort: initial?.reasoning_effort || '', source: initial?.source || '', main_mode: initial?.main_mode || 'code', billing: initial?.billing || 'unknown', aesthetic: initial?.aesthetic ?? null, cost: initial?.cost ?? null, intelligence: initial?.intelligence ?? null, api_mode: 'official', api_profile_id: '', api_base_url: '', api_key: ''})
    }, [open, initial, baseClis])
    useEffect(() => {
      if (!open) return undefined
      const close = event => { if (event.key === 'Escape') onClose() }
      window.addEventListener('keydown', close)
      return () => window.removeEventListener('keydown', close)
    }, [open, onClose])
    if (!open) return null
    const change = field => value => setValues(current => ({...current, [field]: value}))
    const currentBase = baseClis.find(item => item.id === values.base_executor_id) || baseClis[0]
    const models = currentBase?.recommended_models || currentBase?.models || []
    const apiFields = currentBase?.supports_third_party_api ? h('div', {className: 'mar-cli-api-box'},
      h('label', null, '认证 / API 来源', h(Choice, {value: values.api_mode || 'official', items: API_MODE_ITEMS, onValueChange: change('api_mode')})),
      values.api_mode === 'provider' && h('label', null, '选择已保存的 API 渠道', h(Choice, {value: values.api_profile_id || '', items: [{value: '', label: '请选择第三方 API 渠道'}, ...apiProfiles.map(profile => ({value: profile.id, label: `${profile.name} (${String(profile.protocol || '').toUpperCase()}${profile.available ? '' : ' · 未就绪'})`}))], onValueChange: change('api_profile_id')})),
      values.api_mode === 'custom' && h(React.Fragment, null,
        h('label', null, '第三方 Base URL', h('input', {type: 'text', maxLength: 500, value: values.api_base_url || '', onChange: event => change('api_base_url')(event.target.value), placeholder: '例如：https://api.example.com/v1 或 http://127.0.0.1:3425/v1'})),
        h('label', null, '第三方 API Key', h('input', {type: 'password', maxLength: 500, value: values.api_key || '', onChange: event => change('api_key')(event.target.value), placeholder: '输入第三方 API Key（本地加密存储）'}))),
      h('small', {className: 'mar-field-hint'}, `${Object.values(currentBase.api_env_map || {}).join(' / ')} 将在运行该 CLI 时注入环境变量；保持官方登录 / 本机默认则不注入。`)) : null
    return h('div', {className: 'mar-picker-backdrop', onMouseDown: event => {if (event.target === event.currentTarget) onClose()}},
      h('section', {className: 'mar-preset-modal', role: 'dialog', 'aria-modal': 'true', 'aria-label': '新建 CLI 预设'},
        h('header', {className: 'mar-picker-head'}, h('div', null, h('h2', null, '新建 CLI 预设'), h('p', null, '基于现有 CLI 创建独立的模型与思考强度配置。')), h('button', {type: 'button', className: 'mar-picker-close', onClick: onClose, 'aria-label': '关闭'}, '×')),
        h('form', {className: 'mar-preset-form', onSubmit: event => {event.preventDefault(); onSubmit(values)}},
          h('label', null, '底层 CLI', h(Choice, {value: values.base_executor_id, items: baseClis.map(c => ({value: c.id, label: `${c.name}${c.available ? '' : '（未就绪）'}`})), onValueChange: change('base_executor_id')})),
          apiFields,
          h('label', null, '预设名称（必填）', h('input', {type: 'text', maxLength: 120, required: true, value: values.display_name, onChange: event => change('display_name')(event.target.value), placeholder: '例如 Codex · 强推理 或 Claude via Magpie · DeepSeek'})),
          h('label', null, '模型（可选）', h('input', {type: 'text', maxLength: 200, value: values.model, onChange: event => change('model')(event.target.value), placeholder: '留空跟随 CLI / Magpie 默认，可自由输入模型名或路由组'}), h('div', {className: 'mar-model-chips'}, ...models.map(model => h('button', {key: model, type: 'button', onClick: () => change('model')(model)}, model)))),
          h('label', null, '思考强度', currentBase?.supports_reasoning_effort ? h(Choice, {value: values.reasoning_effort, items: effortItems(currentBase.reasoning_efforts), onValueChange: change('reasoning_effort')}) : h('small', {className: 'mar-field-hint'}, '该 CLI 暂不支持命令行思考强度参数（将跟随 CLI / Magpie 默认）')),
          h('label', null, '来源', h('input', {type: 'text', maxLength: 60, value: values.source, onChange: event => change('source')(event.target.value), placeholder: '例如 OpenAI、Anthropic、DeepSeek'})),
          h('div', {className: 'mar-editor-grid'}, h('label', null, '工作区权限', h(Choice, {value: values.main_mode, items: MODE_ITEMS, onValueChange: change('main_mode')})), h('label', null, '计费方式', h(Choice, {value: values.billing, items: BILLING_ITEMS, onValueChange: change('billing')}))),
          h('div', {className: 'mar-score-editor'}, ...['aesthetic', 'cost', 'intelligence'].map((field, i) => h('label', {key: field}, ['审美', '成本', '智力'][i], h('input', {type: 'number', min: 1, max: 10, value: values[field] ?? '', placeholder: '可选 1–10', onChange: event => change(field)(event.target.value === '' ? null : Math.max(1, Math.min(10, Number(event.target.value))))})))),
          h('footer', {className: 'mar-editor-actions'}, h('span', null, ''), h('div', null, h(Button, {type: 'button', size: 'sm', onClick: onClose}, '取消'), h(Button, {type: 'submit', size: 'sm', variant: 'filled', disabled: saving}, saving ? '创建中…' : '创建预设'))))))
  }

  function ExecutorPicker({open, catalog, adding, onClose, onAdd, onCreatePreset}) {
    useEffect(() => {
      if (!open) return undefined
      const closeOnEscape = event => {
        if (event.key === 'Escape') onClose()
      }
      window.addEventListener('keydown', closeOnEscape)
      return () => window.removeEventListener('keydown', closeOnEscape)
    }, [open, onClose])

    if (!open) return null
    const groups = [
      {kind: 'api', title: '模型 API', description: '已配置的推理入口'},
      {kind: 'cli', title: 'Harness CLI', description: '本机检测到的执行工具'},
    ]
    return h('div', {
      className: 'mar-picker-backdrop',
      onMouseDown: event => {
        if (event.target === event.currentTarget) onClose()
      },
    },
      h('aside', {
        className: 'mar-picker',
        role: 'dialog',
        'aria-modal': 'true',
        'aria-label': '手动添加执行器',
      },
        h('header', {className: 'mar-picker-head'},
          h('div', null,
            h('span', {className: 'mar-eyebrow'}, 'EXECUTOR CANDIDATES'),
            h('h2', null, '手动添加执行器'),
            h('p', null, '这里只展示已配置或已安装的候选项。加入规则表后，它们才会出现在主 Agent 的选择区。')),
          h('button', {
            type: 'button',
            className: 'mar-picker-close',
            onClick: onClose,
            'aria-label': '关闭',
          }, '×')),
        h('div', {className: 'mar-picker-body'},
          ...groups.map(group => h('section', {className: 'mar-candidate-group', key: group.kind},
            h('div', {className: 'mar-candidate-head'},
              h('strong', null, group.title),
              h('span', null, group.description)),
            (group.kind === 'cli' ? (catalog[group.kind] || []).filter(item => !item.is_preset) : (catalog[group.kind] || [])).length
              ? (group.kind === 'cli' ? (catalog[group.kind] || []).filter(item => !item.is_preset) : catalog[group.kind]).map(item => {
                  const detail = item.kind === 'api'
                    ? `${String(item.protocol || '').toUpperCase()} · ${item.models?.length || 0} 个模型`
                    : (item.description || `${item.custom ? '自定义' : '内置'} Harness`)
                  return h('div', {
                    className: `mar-candidate${item.added ? ' added' : ''}`,
                    key: keyOf(item),
                  },
                    h('span', {className: `mar-kind mar-kind-${item.kind}`},
                      item.kind === 'api' ? 'API' : 'CLI'),
                    h('div', {className: 'mar-candidate-copy'},
                      h('strong', null, item.name),
                      h('small', null, detail),
                      h('em', {className: item.available ? 'ready' : ''},
                        item.available ? '本机可调用' : (item.reason || '当前未就绪'))),
                    item.kind === 'cli' && h('div', {className: 'mar-candidate-actions'}, h(Button, {type: 'button', size: 'sm', onClick: () => onCreatePreset(item)}, '＋ 新建预设')) ,
                    item.added
                      ? h('span', {className: 'mar-added'}, '已加入')
                      : h(Button, {
                          type: 'button',
                          size: 'sm',
                          variant: 'filled',
                          disabled: !!adding,
                          onClick: () => onAdd(item),
                        }, adding === keyOf(item) ? '添加中…' : '加入规则表'))
                })
              : h('p', {className: 'mar-candidate-empty'}, '当前没有检测到可添加的项。'))))))
  }

  function DelegationModules({modules, saving, dirty, onToggle, onScore, onRemoveLegacy, onSave}) {
    return h('section', {className: 'mar-modules-panel'},
      h('div', {className: 'mar-section-head'},
        h('div', null,
          h('h2', null, '全局硬约束'),
          h('p', null, '只保留跨任务的安全与质量约束；具体任务归谁由上方路由表决定，这些模块不再承担任务分配。')),
        h('span', null, '路由确定后附加')),
      h('div', {className: 'mar-module-grid'},
        ...modules.map(module => h('article', {
          className: `mar-module${module.enabled ? '' : ' disabled'}${module.kind === 'legacy' ? ' legacy' : ''}`,
          key: module.id,
        },
          h('button', {
            type: 'button',
            className: `mar-module-toggle${module.enabled ? ' on' : ''}`,
            role: 'switch',
            'aria-checked': !!module.enabled,
            'aria-label': `${module.enabled ? '停用' : '启用'}${module.title}`,
            onClick: () => onToggle(module),
          }, h('i', null)),
          h('div', {className: 'mar-module-copy'},
            h('strong', null, module.title),
            h('p', null, module.description)),
          module.kind === 'configurable' && module.enabled && h('div', {className: 'mar-module-score'},
            h('span', null, '最低分'),
            h(Choice, {
              value: String(module.min_score || 7),
              items: SCORE_ITEMS,
              onValueChange: value => onScore(module, Number(value)),
              'aria-label': '用户可见页面的最低审美分',
            })),
          module.kind === 'legacy' && h('button', {
            type: 'button',
            className: 'mar-remove',
            onClick: () => onRemoveLegacy(module),
          }, '移除')))),
      h('div', {className: 'mar-modules-foot'},
        h('span', null, '未开启的约束不会进入主 Agent 上下文。'),
        h(Button, {
          type: 'button',
          variant: 'filled',
          onClick: onSave,
          disabled: saving || !dirty,
        }, saving ? '保存中…' : '保存全局约束')))
  }

  return function MainAgentRules({onOpenMainAgents} = {}) {
    const [data, setData] = useState({
      api: [],
      cli: [],
      candidates: EMPTY_CANDIDATES,
      routes: [],
      tools: [],
      settings: {modules: []},
    })
    const [modules, setModules] = useState([])
    const [loading, setLoading] = useState(true)
    const [tab, setTab] = useState('capabilities')
    const [savingModules, setSavingModules] = useState(false)
    const [pickerOpen, setPickerOpen] = useState(false)
    const [presetBase, setPresetBase] = useState(null)
    const [savingPreset, setSavingPreset] = useState(false)
    const [adding, setAdding] = useState('')
    const [removing, setRemoving] = useState('')
    const [expanded, setExpanded] = useState('')
    const [editing, setEditing] = useState('')
    const [draft, setDraft] = useState({})
    const [editingRoute, setEditingRoute] = useState('')
    const [routeDraft, setRouteDraft] = useState({})
    const [testing, setTesting] = useState('')
    const [error, setError] = useState('')
    const [notice, setNotice] = useState('')

    const load = useCallback(async (silent = false) => {
      if (!silent) setLoading(true)
      try {
        const next = await request('/main-agent-rules')
        const nextModules = Array.isArray(next?.settings?.modules) ? next.settings.modules : []
        setData({
          api: Array.isArray(next?.api) ? next.api : [],
          cli: Array.isArray(next?.cli) ? next.cli : [],
          candidates: next?.candidates || EMPTY_CANDIDATES,
          routes: Array.isArray(next?.routes) ? next.routes : [],
          tools: Array.isArray(next?.tools) ? next.tools : [],
          settings: {...(next?.settings || {}), modules: nextModules},
        })
        setModules(nextModules)
        setError('')
      } catch (problem) {
        if (!silent) setError(problem.message || String(problem))
      } finally {
        if (!silent) setLoading(false)
      }
    }, [])

    useEffect(() => { load() }, [load])

    const all = useMemo(() => [...data.api, ...data.cli], [data.api, data.cli])
    const stats = useMemo(() => ({
      api: data.api.length,
      cli: data.cli.length,
      allowed: all.filter(item => item.enabled).length,
    }), [all, data.api.length, data.cli.length])
    const modulesDirty = useMemo(() => (
      JSON.stringify(modules.map(modulePayload))
      !== JSON.stringify((data.settings.modules || []).map(modulePayload))
    ), [modules, data.settings.modules])

    function createPreset(item) { setPresetBase(item) }

    async function submitPreset(values) {
      setSavingPreset(true); setError('')
      try { await request('/main-agent-rules/cli-presets', {method: 'POST', body: JSON.stringify(values)}); setPresetBase(null); setNotice(`已创建 CLI 预设“${values.display_name}”。`); await load(true) }
      catch (problem) { setError(problem.message || String(problem)) }
      finally { setSavingPreset(false) }
    }

    function beginEdit(item) {
      setEditing(keyOf(item))
      setExpanded(keyOf(item))
      setDraft({
        enabled: item.enabled,
        display_name: item.display_name || '',
        model: item.selected_model || '',
        reasoning_effort: item.reasoning_effort || '',
        source: item.source || '',
        billing: item.billing || (item.kind === 'api' ? 'api' : 'unknown'),
        strengths: item.strengths || '',
        limitations: item.limitations || '',
        aesthetic: item.aesthetic,
        cost: item.cost,
        intelligence: item.intelligence,
        main_mode: item.main_mode || 'code',
        api_mode: item.api_mode || 'official',
        api_profile_id: item.api_profile_id || '',
        api_base_url: item.api_base_url || '',
        api_key: '',
        clear_api_key: false,
      })
    }

    function updateDraft(field, value) {
      setDraft(current => ({...current, [field]: value}))
    }

    async function saveItem(item, values) {
      setEditing(keyOf(item))
      setError('')
      try {
        await request(`/main-agent-rules/${item.kind}/${encodeURIComponent(item.id)}`, {
          method: 'PUT',
          body: JSON.stringify(itemPayload(item, {
            display_name: values.display_name || '',
            model: values.model || '',
            reasoning_effort: values.reasoning_effort || '',
            source: values.source || '',
            billing: values.billing || '',
            strengths: values.strengths || '',
            limitations: values.limitations || '',
            aesthetic: values.aesthetic,
            cost: values.cost,
            intelligence: values.intelligence,
            main_mode: values.main_mode || 'code',
            ...(item.kind === 'cli' ? {
              api_mode: values.api_mode || 'official',
              api_profile_id: values.api_profile_id || '',
              api_base_url: values.api_base_url || '',
              api_key: values.api_key ? values.api_key : null,
              clear_api_key: !!values.clear_api_key,
            } : {}),
          })),
        })
        setNotice(`已保存 ${item.name} 的主 Agent 规则。`)
        setEditing('')
        await load(true)
      } catch (problem) {
        setError(problem.message || String(problem))
      }
    }

    async function toggleItem(item) {
      setError('')
      try {
        await request(`/main-agent-rules/${item.kind}/${encodeURIComponent(item.id)}`, {
          method: 'PUT',
          body: JSON.stringify(itemPayload(item, {enabled: !item.enabled})),
        })
        setNotice(`${item.name} 已${item.enabled ? '停止' : '允许'}担任主 Agent。`)
        await load(true)
      } catch (problem) {
        setError(problem.message || String(problem))
      }
    }

    async function addItem(item) {
      setAdding(keyOf(item))
      setError('')
      try {
        await request(`/main-agent-rules/${item.kind}/${encodeURIComponent(item.id)}`, {
          method: 'PUT',
          body: JSON.stringify(itemPayload(item, {enabled: true})),
        })
        setNotice(`${item.name} 已加入规则表。`)
        await load(true)
      } catch (problem) {
        setError(problem.message || String(problem))
      } finally {
        setAdding('')
      }
    }

    async function removeItem(item) {
      if (!window.confirm(`只移除“${item.name}”在主 Agent 中的规则，不会删除底层 API 配置或本机 CLI。继续吗？`)) {
        return
      }
      setRemoving(keyOf(item))
      setError('')
      try {
        await request(`/main-agent-rules/${item.kind}/${encodeURIComponent(item.id)}`, {
          method: 'DELETE',
        })
        setNotice(`${item.name} 已移出规则表。`)
        if (keyOf(item) === editing) setEditing('')
        if (keyOf(item) === expanded) setExpanded('')
        await load(true)
      } catch (problem) {
        setError(problem.message || String(problem))
      } finally {
        setRemoving('')
      }
    }

    async function testCli(item) {
      setTesting(keyOf(item))
      setError('')
      try {
        const result = await request(`/main-agent-rules/cli/${encodeURIComponent(item.id)}/test`, {
          method: 'POST',
        })
        if (result?.ok) setNotice(`${item.name} 无头试跑通过，耗时 ${result.elapsed_ms || 0} ms。`)
        else setError(`${item.name} 试跑未通过：${result?.error || '未知错误'}`)
      } catch (problem) {
        setError(problem.message || String(problem))
      } finally {
        setTesting('')
      }
    }

    function toggleModule(module) {
      setModules(current => current.map(item => (
        item.id === module.id ? {...item, enabled: !item.enabled} : item
      )))
    }

    function setModuleScore(module, score) {
      setModules(current => current.map(item => (
        item.id === module.id ? {...item, min_score: score} : item
      )))
    }

    function removeLegacyModule(module) {
      setModules(current => current.filter(item => item.id !== module.id))
    }

    async function saveModules() {
      setSavingModules(true)
      setError('')
      try {
        const settings = await request('/main-agent-rules/settings', {
          method: 'PUT',
          body: JSON.stringify({modules: modules.map(modulePayload)}),
        })
        const nextModules = Array.isArray(settings?.modules) ? settings.modules : []
        setModules(nextModules)
        setData(current => ({...current, settings}))
        setNotice('全局硬约束已保存；下一次发送主 Agent 消息时生效。')
      } catch (problem) {
        setError(problem.message || String(problem))
      } finally {
        setSavingModules(false)
      }
    }

    function beginEditRoute(route) {
      setEditingRoute(route.task_type)
      setRouteDraft({
        permission: route.permission || 'readonly',
        preferredValue: refValue(route.preferred),
        preferredModel: route.preferred?.model || '',
        preferredEffort: route.preferred?.reasoning_effort || '',
        fallbacks: (route.fallbacks || []).map(ref => ({
          kind: ref.kind,
          executor_id: ref.executor_id,
        })),
        worktree_access: !!route.hard_conditions?.worktree_access,
        source_differs: !!route.hard_conditions?.source_differs,
        adaptive: !!route.hard_conditions?.adaptive,
        min_aesthetic: route.hard_conditions?.min_aesthetic ?? null,
        expected_output: route.expected_output || '',
      })
    }

    function updateRouteDraft(field, value) {
      setRouteDraft(current => {
        if (field !== 'preferredValue') return {...current, [field]: value}
        return {
          ...current,
          preferredValue: value,
          preferredModel: '',
          preferredEffort: '',
          fallbacks: (current.fallbacks || []).filter(ref => refValue(ref) !== value),
        }
      })
    }

    function addRouteFallback(value) {
      const ref = refFromValue(value)
      if (!ref) return
      setRouteDraft(current => {
        if (refValue(ref) === current.preferredValue) return current
        if ((current.fallbacks || []).some(item => refValue(item) === refValue(ref))) return current
        return {...current, fallbacks: [...(current.fallbacks || []), ref]}
      })
    }

    function removeRouteFallback(value) {
      setRouteDraft(current => ({
        ...current,
        fallbacks: (current.fallbacks || []).filter(item => refValue(item) !== value),
      }))
    }

    async function saveRoute(route, values) {
      setEditingRoute(route.task_type)
      setError('')
      try {
        await request(`/main-agent-routes/${encodeURIComponent(route.task_type)}`, {
          method: 'PUT',
          body: JSON.stringify({
            permission: values.permission || 'readonly',
            preferred: (() => { const base = refFromValue(values.preferredValue); return base ? {...base, model: (values.preferredModel || '').trim(), reasoning_effort: (values.preferredEffort || '').trim()} : null })(),
            fallbacks: values.fallbacks || [],
            hard_conditions: {
              worktree_access: !!values.worktree_access,
              source_differs: !!values.source_differs,
              adaptive: !!values.adaptive,
              min_aesthetic: values.min_aesthetic ?? null,
            },
            expected_output: values.expected_output || '',
          }),
        })
        setNotice(`${route.title} 的任务路由已保存。`)
        await load(true)
        setEditingRoute('')
      } catch (problem) {
        setError(problem.message || String(problem))
      }
    }

    const renderGroup = (title, subtitle, items) => items.length
      ? h('section', {className: 'mar-section'},
          h('div', {className: 'mar-section-head'},
            h('div', null,
              h('h2', null, title),
              h('p', null, subtitle)),
            h('span', null, items.length, ' 项')),
          h('div', {className: 'mar-grid'},
            ...items.map(item => h(RuleCard, {
              key: keyOf(item),
              item,
              expanded: expanded === keyOf(item),
              editing: editing === keyOf(item),
              draft,
              removing: removing === keyOf(item),
              testing: testing === keyOf(item),
              onExpand: current => setExpanded(key => key === keyOf(current) ? '' : keyOf(current)),
              onEdit: beginEdit,
              onDraft: updateDraft,
              onSave: saveItem,
              onCancel: () => setEditing(''),
              onToggle: toggleItem,
              onRemove: removeItem,
              onTest: testCli,
              onCreatePreset: createPreset,
              apiProfiles: data.candidates?.api || [],
            }))))
      : null

    return h('section', {className: 'mar-page'},
      h('header', {className: 'mar-hero'},
        h('div', null,
          h('span', {className: 'mar-eyebrow'}, 'MAIN AGENT RULEBOOK'),
          h('h1', null, '主 Agent 规则'),
          h('p', null, '执行器能力只描述“它是什么、能做什么”；具体任务由独立任务路由表决定。未加入规则表的执行器不会被选择，也不会进入路由候选。')),
        h('div', {className: 'mar-hero-actions'},
          tab === 'capabilities'
            ? h(Button, {
                type: 'button',
                variant: 'filled',
                onClick: () => setPickerOpen(true),
              }, '＋ 手动添加执行器')
            : h(Button, {type: 'button', onClick: () => setTab('capabilities')}, '管理执行器能力'),
          onOpenMainAgents && h(Button, {type: 'button', onClick: onOpenMainAgents}, '打开主 Agent 会话'))),

      error && h('div', {className: 'mar-notice error', role: 'alert'},
        h('span', null, error), h('button', {type: 'button', onClick: () => setError('')}, '×')),
      notice && h('div', {className: 'mar-notice success', role: 'status'},
        h('span', null, notice), h('button', {type: 'button', onClick: () => setNotice('')}, '×')),

      h('div', {className: 'mar-tabs', role: 'tablist', 'aria-label': '主 Agent 规则分层'},
        h('button', {
          type: 'button',
          role: 'tab',
          className: tab === 'capabilities' ? 'active' : '',
          'aria-selected': tab === 'capabilities',
          onClick: () => setTab('capabilities'),
        },
          h('strong', null, '执行器能力'),
          h('span', null, '来源、权限、评分与调用方式')),
        h('button', {
          type: 'button',
          role: 'tab',
          className: tab === 'routes' ? 'active' : '',
          'aria-selected': tab === 'routes',
          onClick: () => setTab('routes'),
        },
          h('strong', null, '子任务路由'),
          h('span', null, '六类子任务的首选、备选与硬条件')),
        h('button', {
          type: 'button',
          role: 'tab',
          className: tab === 'tools' ? 'active' : '',
          'aria-selected': tab === 'tools',
          onClick: () => setTab('tools'),
        },
          h('strong', null, '项目工具'),
          h('span', null, '统一文件夹访问 · 待实现'))),

      tab === 'capabilities'
        ? h(React.Fragment, null,
            h('div', {className: 'mar-counts'},
              h('span', null, '规则表 ', h('strong', null, all.length), ' 项'),
              h('span', null, 'API ', h('strong', null, stats.api)),
              h('span', null, 'CLI ', h('strong', null, stats.cli)),
              h('span', null, '允许担任主 Agent ', h('strong', null, stats.allowed))),
            loading
              ? h('div', {className: 'mar-loading'}, '正在读取已加入的 API 与 CLI 能力…')
              : h(React.Fragment, null,
                  !all.length && h('section', {className: 'mar-empty'},
                    h('span', {className: 'mar-empty-mark'}, '＋'),
                    h('div', null,
                      h('strong', null, '规则表还是空的'),
                      h('p', null, '点击“手动添加执行器”，只把这次团队要用的 API 或 CLI 加进来。')),
                    h(Button, {
                      type: 'button',
                      variant: 'filled',
                      onClick: () => setPickerOpen(true),
                    }, '选择执行器')),
                  renderGroup('模型 API', '推理、规划与文本审查能力；不能直接访问 Worktree。', data.api),
                  renderGroup('Harness CLI', '能够读取、修改和运行命令；任务归属由“任务路由”页决定。', data.cli)))
        : tab === 'routes'
          ? h(React.Fragment, null,
            loading
              ? h('div', {className: 'mar-loading'}, '正在读取任务路由表…')
              : h(TaskRoutes, {
                  routes: data.routes,
                  executors: all,
                  editing: editingRoute,
                  draft: routeDraft,
                  onEdit: beginEditRoute,
                  onDraft: updateRouteDraft,
                  onAddFallback: addRouteFallback,
                  onRemoveFallback: removeRouteFallback,
                  onSave: saveRoute,
                  onCancel: () => setEditingRoute(''),
                }),
            h(DelegationModules, {
              modules,
              saving: savingModules,
              dirty: modulesDirty,
              onToggle: toggleModule,
              onScore: setModuleScore,
              onRemoveLegacy: removeLegacyModule,
              onSave: saveModules,
            }))
          : h(ProjectTools, {tools: data.tools}),

      h(ExecutorPicker, {
        open: pickerOpen,
        catalog: data.candidates || EMPTY_CANDIDATES,
        adding,
        onClose: () => setPickerOpen(false),
        onAdd: addItem,
        onCreatePreset: createPreset,
      }),
      h(CliPresetModal, {open: !!presetBase, baseClis: (data.candidates?.cli || []).filter(item => !item.is_preset), apiProfiles: data.candidates?.api || [], initial: presetBase, saving: savingPreset, onClose: () => setPresetBase(null), onSubmit: submitPreset}))
  }
}
