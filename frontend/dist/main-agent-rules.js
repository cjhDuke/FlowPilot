import {createCliModelField} from './cli-model-field.js'
import {createConfirmDialog, createConfirmController} from './confirm-dialog.js'
import {request} from './main-agents.js'
import {animateClothOpen, animateClothClose, createJellyCollapse, getLastOriginRect, useAnimatedPresence} from './sheet-motion.js'

const BILLING_LABELS = {
  membership: '会员订阅',
  api: 'API 按量',
  free: '免费',
  none: '未付费 / 不可用',
  unknown: '未确认',
}

const BILLING_ITEMS = Object.entries(BILLING_LABELS).map(([value, label]) => ({value, label}))
const EFFORT_LABELS = {'': '跟随 CLI 默认', off: '关闭 (off)', low: '低 (low)', medium: '中 (medium)', high: '高 (high)', xhigh: '极高 (xhigh)', max: '最高 (max)'}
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
  {value: 'official', label: '官方登录 / 本机默认'},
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

function routeRefKey(ref) {
  return [
    refValue(ref),
    String(ref?.model || '').trim(),
    String(ref?.reasoning_effort || '').trim(),
  ].join('::')
}

function executorLabel(item) {
  const model = item.effective_model || item.selected_model || '跟随 CLI 默认'
  return `${item.kind === 'api' ? 'API' : 'CLI'} · ${item.name} · ${model}`
}

function routeExecutorLabel(item) {
  return `${item.kind === 'api' ? 'API' : 'CLI'} · ${item.name}`
}

function routeModelOptions(item) {
  return Array.isArray(item?.route_models) ? item.route_models : (item?.models || [])
}

function routeExecutorModel(item) {
  return item?.route_model || item?.effective_model || item?.selected_model || '跟随 CLI 默认'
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
  const {useCallback, useEffect, useMemo, useRef, useState} = React
  const {Button, SegmentedControl} = glass
  const ConfirmDialog = createConfirmDialog(React, glass)
  const useConfirmDialog = createConfirmController(React, ConfirmDialog)
  const JellyCollapse = createJellyCollapse(React)
  const overlayStack = []

  function useOverlayFocus({open = true, ref, onClose}) {
    const closeRef = useRef(onClose)
    closeRef.current = onClose
    useEffect(() => {
      if (!open) return undefined
      const root = ref.current
      if (!root) return undefined
      const token = {}
      overlayStack.push(token)
      const previous = document.activeElement
      const focusable = () => Array.from(root.querySelectorAll(
        'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), textarea:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])'
      )).filter(node => node.getClientRects().length > 0 && getComputedStyle(node).visibility !== 'hidden')
      root.focus({preventScroll: true})
      const onKeyDown = event => {
        if (overlayStack[overlayStack.length - 1] !== token) return
        if (event.key === 'Escape') {
          if (event.defaultPrevented) return
          event.preventDefault()
          event.stopPropagation()
          event.stopImmediatePropagation()
          if (closeRef.current) closeRef.current()
          return
        }
        if (event.key !== 'Tab') return
        const items = focusable()
        if (!items.length) {
          event.preventDefault()
          root.focus({preventScroll: true})
          return
        }
        const index = items.indexOf(document.activeElement)
        if (event.shiftKey) {
          if (index <= 0) {
            event.preventDefault()
            items[items.length - 1].focus()
          }
        } else if (index === -1 || index === items.length - 1) {
          event.preventDefault()
          items[0].focus()
        }
      }
      window.addEventListener('keydown', onKeyDown)
      return () => {
        window.removeEventListener('keydown', onKeyDown)
        const index = overlayStack.indexOf(token)
        if (index >= 0) overlayStack.splice(index, 1)
        if (previous instanceof HTMLElement && document.contains(previous)) previous.focus({preventScroll: true})
      }
    }, [open, ref])
  }

  const CliModelField = createCliModelField(React)
  function RuleDialog({open = true, name, onCancel, children}) {
    const ref = useRef(null)
    const [present, setPresent] = useState(Boolean(open))
    const [exiting, setExiting] = useState(false)
    const originRectRef = useRef(null)
    const seqRef = useRef(0)
    const lastContentRef = useRef({name, children})
    if (open) {
      lastContentRef.current = {name, children}
      if (!present) {
        originRectRef.current = getLastOriginRect()
        setPresent(true)
        setExiting(false)
      }
    }
    const viewName = open ? name : lastContentRef.current.name
    const viewChildren = open ? children : lastContentRef.current.children

    React.useLayoutEffect(() => {
      const seq = ++seqRef.current
      const dialog = ref.current
      if (open) {
        setExiting(false)
        if (!present) {
          originRectRef.current = getLastOriginRect()
          setPresent(true)
          return undefined
        }
        if (dialog && !dialog.open) {
          dialog.showModal()
          animateClothOpen(dialog, {mode: 'cloth', originRect: originRectRef.current})
        }
        return undefined
      }
      if (!present) return undefined
      setExiting(true)
      if (!dialog || !dialog.open || typeof dialog.animate !== 'function') {
        if (dialog?.open) dialog.close()
        setPresent(false)
        setExiting(false)
        return undefined
      }
      animateClothClose(dialog, {
        mode: 'cloth',
        originRect: originRectRef.current,
        fill: 'forwards',
      }).then(() => {
        if (seqRef.current !== seq) return
        if (dialog.open) dialog.close()
        setPresent(false)
        setExiting(false)
      })
      return undefined
    }, [open, present])

    useEffect(() => () => {
      seqRef.current += 1
      if (ref.current?.open) ref.current.close()
    }, [])

    if (!present) return null
    return h('dialog', {
      ref,
      className:'mar-dialog',
      style: exiting ? {pointerEvents: 'none'} : undefined,
      'aria-label':`编辑 ${viewName} 规则`,
      onCancel: event => { event.preventDefault(); if (!exiting) onCancel() },
    },
      h('header', {className:'mar-picker-head'},
        h('h2', null, `编辑规则 · ${viewName}`),
        h('button', {type:'button', className:'mar-picker-close', 'aria-label':'关闭', onClick:onCancel}, '×')),
      viewChildren)
  }

  function cliModels(item, draft, profiles) {
    const provider = draft.api_mode === 'provider' && profiles.find(p => p.id === draft.api_profile_id)
    return [...new Set([...(provider?.models || []), ...(item?.models || [])])]
  }

  function RuleCard({
    error,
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
    const cli = item.kind === 'cli'
    const apiModels = item.models || []
    const stateText = item.available ? '可用' : item.enabled ? (item.reason || '未就绪') : '已停用'
    const fact = (label, value, title) => h('div', null, h('dt', null, label), h('dd', {title:title || value}, value))
    return h('article', {
      className: `mar-card${item.enabled || editing ? '' : ' disabled'}`,
      'data-kind': item.kind,
    },
      h('div', {className:'mar-line'},
        h('button', {type:'button', className:'mar-ident', onClick:()=>onExpand(item), 'aria-expanded':expanded},
          h('strong', {title: item.name}, item.name),
          h('span', {className:'mar-caret', 'aria-hidden':true}, expanded ? '⌃' : '⌄')),
        h('span', {className:'mar-default-model',title:cli ? (item.effective_model || '跟随 CLI 默认') : apiModels.join('、')},
          cli ? (item.effective_model || '跟随 CLI 默认') : apiModels[0] || '未配置'),
        h('span', {className:'mar-access'}, h('span', null, item.main_mode === 'readonly' ? '只读' : '可读写')),
        h('span', {className:`mar-state${item.available ? ' ready' : item.enabled ? ' warn' : ''}`, title:stateText},
          h('span', {className:'mar-state-text'}, stateText)),
        h('button', {type:'button', role:'switch', className:'mar-enable', 'aria-checked':!!item.enabled,
          'aria-label':`允许 ${item.name} 担任主 Agent`, onClick:()=>onToggle(item)},
          h('i', null), h('span',null, item.enabled ? '已启用' : '已停用')),
        h('div', {className:'mar-row-actions'},
          h(Button, {type:'button', size:'md', className:'mar-edit-btn', onClick:()=>onEdit(item)}, '编辑规则'))),
      h(JellyCollapse, {open: expanded},
        h('div', {className:'mar-more'},
      h('p', {className:'mar-extra-title'}, cli
        ? [item.is_preset ? `基于 ${item.base_name || item.base_executor_id} 的预设` : item.custom ? '自定义 Harness' : '内置 Harness',item.version].filter(Boolean).join(' · ')
        : `${String(item.protocol || '').toUpperCase()} · ${apiModels.length} 个模型`),
      h('dl', {className:'mar-facts'},
        fact('来源', item.source || '未标注'),
        fact('计费方式', moneyLabel(item.billing)),
        fact('工作区权限', item.main_mode === 'readonly' ? '只读检查' : '可修改 Worktree'),
        fact('文件访问', item.workspace_access?.label || '项目文件夹不可访问', item.workspace_access?.reason),
        fact('子任务协作', item.collaboration_capability || (item.can_delegate ? '通过 MCP 调用 FlowPilot 子任务路由' : '不支持 MCP 协作工具')),
        fact('模型', cli ? (item.selected_model || (item.effective_model ? `${item.effective_model}（CLI 当前默认）` : '跟随 CLI 默认')) : apiModels.join('、') || '未配置'),
        cli && (item.supports_reasoning_effort || item.reasoning_effort) && fact('思考强度', effortLabel(item.reasoning_effort) || '跟随默认'),
        cli && apiModeSummary(item) && fact('认证渠道', apiModeSummary(item))),
      h('div', {className:'mar-scores'},
        ...[['审美',item.aesthetic],['成本',item.cost],['智力',item.intelligence]].map(([label,score]) =>
          h('div', {key:label}, label, h('strong', null, score || '—'),
            h('span', {'aria-hidden':true}, h('i', {style:{width:`${(score || 0)*10}%`}}))))),

      h(React.Fragment, null,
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
            h('code', null, invocation.write || '未定义')))),

      h('div', {className: 'mar-card-foot'},
        h('div', {className: 'mar-card-tools'},
          item.kind === 'cli' && h(Button, {type: 'button', size: 'md', onClick: () => onCreatePreset(item)}, '复制为新预设'),
          item.kind === 'cli' && expanded && h(Button, {
            type: 'button',
            size: 'md',
            onClick: () => onTest(item),
            disabled: !item.available || testing,
          }, testing ? '试跑中…' : '试跑 CLI')),
        h('button', {
          type: 'button',
          className: 'mar-remove',
          onClick: () => onRemove(item),
          disabled: removing,
        }, removing ? '移除中…' : '移除规则')))),

      h(RuleDialog, {open: editing, name:item.name, onCancel}, h('form', {
        className: 'mar-editor',
        onSubmit: event => {
          event.preventDefault()
          onSave(item, draft)
        },
      },
        h('div', {className:'mar-editor-body'},
          item.kind === 'cli' && h('label', null, '显示名称', h('input', {type: 'text', maxLength: 120, value: draft.display_name || '', onChange: event => changed('display_name')(event.target.value), placeholder: '留空使用默认名称，例如 Codex · 强推理'})),
          item.kind === 'cli' && h(CliModelField, {models:cliModels(item, draft, apiProfiles), value:draft.model, onChange:changed('model'), maxLength:200, placeholder:`留空跟随 CLI 当前模型（${item.effective_model || '读取 CLI 配置'}）`}),
          item.kind === 'cli' && h('label', null, '思考强度', item.supports_reasoning_effort
            ? h(Choice, {value: draft.reasoning_effort || '', items: effortItems(item.reasoning_efforts), onValueChange: changed('reasoning_effort')})
            : h('small', {className: 'mar-field-hint'}, '该 CLI 暂不支持命令行思考强度参数（将跟随 CLI 默认）')),
          item.kind === 'cli' && item.supports_third_party_api && h('div', {className: 'mar-cli-api-box'},
            h('label', null, '认证 / API 来源', h(Choice, {value: draft.api_mode || 'official', items: API_MODE_ITEMS, onValueChange: changed('api_mode')})),
            draft.api_mode === 'provider' && h('label', null, '选择已保存的 API 渠道', h(Choice, {value: draft.api_profile_id || '', items: [{value: '', label: '请选择第三方 API 渠道'}, ...apiProfiles.map(profile => ({value: profile.id, label: `${profile.name} (${String(profile.protocol || '').toUpperCase()}${profile.available ? '' : ' · 未就绪'})`}))], onValueChange: changed('api_profile_id')})),
            draft.api_mode === 'custom' && h(React.Fragment, null,
              h('label', null, '第三方 Base URL', h('input', {type: 'text', maxLength: 500, value: draft.api_base_url || '', onChange: event => changed('api_base_url')(event.target.value), placeholder: '例如：https://api.example.com/v1 或 http://127.0.0.1:3425/v1'})),
              h('label', null, '第三方 API Key', h('input', {type: 'password', maxLength: 500, value: draft.api_key || '', onChange: event => { changed('api_key')(event.target.value); if (event.target.value) changed('clear_api_key')(false) }, placeholder: item.has_api_key && !draft.clear_api_key ? `已加密保存（${item.api_key_hint || '***'}），留空保持不变` : '输入第三方 API Key（本地加密存储）'}),
                item.has_api_key && !draft.clear_api_key && h('button', {type: 'button', className: 'mar-inline-clear', onClick: () => { changed('clear_api_key')(true); changed('api_key')('') }}, '清除已存密钥'),
                draft.clear_api_key && h('small', {className: 'mar-field-hint'}, '保存后将清除已存储的 API Key'))),
            draft.api_mode !== 'official' && h('small', {className: 'mar-field-hint'}, `${Object.values(item.api_env_map || {}).join(' / ')} 运行时自动注入；留空沿用本机默认。`)),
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
              placeholder: '填写实际模型厂商，如 OpenAI、DeepSeek',
            })),
          h('details', {className:'mar-advanced'},
            h('summary', null, '能力描述与评分（选填）'),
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
                }))))),
          ),
        h('div', {className: 'mar-editor-actions'},
          error && h('span', {className:'mar-save-error', role:'alert'}, error),
          h('div', null,
            h(Button, {type: 'button', size: 'md', onClick: onCancel}, '取消'),
            h(Button, {type: 'submit', size: 'md', variant: 'filled'}, '保存规则'))))))
  }

  function TaskRoutes({
    routes,
    onEdit,
  }) {
    return h('section', {className: 'mar-routes-panel'},
      h('div', {className:'mar-route-overview mar-columns','aria-hidden':true},
        ...['子任务','权限','首选执行器','备选','操作'].map(text=>h('span',{key:text},text))),
      h('div', {className: 'mar-route-list'},
        ...routes.map(route => h(TaskRouteRow, {
          key: route.task_type,
          route,
          onEdit,
        }))))
  }

  function TaskRouteRow({route, onEdit}) {
    const conditions = routeConditionLabels(route)
    const preferred = route.preferred_detail
    const fallbackItems = route.fallback_details || []
    const [open,setOpen] = useState(false)
    return h('article', {className:'mar-route-row'},
      h('div', {className:'mar-route-overview'},
        h('button', {type:'button', className:'mar-route-name', 'aria-expanded':open, onClick:()=>setOpen(!open)},
          h('span', {className:'mar-route-name-text', title:route.title}, route.title),
          h('span', {className:'mar-route-name-caret', 'aria-hidden':true}, open ? '⌃' : '⌄')),
        h('span', {className:'mar-access'}, h('span', null, PERMISSION_LABELS[route.permission] || route.permission)),
        preferred
          ? h('span', {className:'mar-route-choice'},
              h('strong', null, preferred.name),
              h('small', null, [preferred.source, routeExecutorModel(preferred)].filter(Boolean).join(' · ')))
          : h('span', {className:'mar-route-choice'}, '自动选择'),
        h('span', {className:'mar-route-backup'}, fallbackItems.length ? fallbackItems.map(item=>`${item.name} · ${routeExecutorModel(item)}`).join(' → ') : '—'),
        h('div', {className:'mar-row-actions'},
          h(Button, {type:'button', size:'md', className:'mar-edit-btn', onClick:()=>onEdit(route)}, '编辑路由'))),
      h(JellyCollapse, {open},
        h('div', {className:'mar-route-info'},
        h('p', {className:'mar-route-desc'}, route.description),
        h('p', {className:'mar-route-meta'}, '硬条件 · ', conditions.join('、') || '无额外条件'),
        h('details', {className: 'mar-rating'},
          h('summary', null,
            route.hard_conditions?.adaptive || (!preferred && !fallbackItems.length) ? '动态评分' : '固定顺序',
            ' · 查看能力分'),
          h('p', null, '能力占 60% · 近期完成率占 40%，按权限与硬条件过滤。'),
          !route.ratings?.length && h('p', null, '请先添加执行器。'),
          ...(route.ratings || []).map((item, i) => h('div', {key: i},
            h('strong', null, item.score + ' 分'),
            h('span', null, [item.name, item.model, !item.available && '暂不可用'].filter(Boolean).join(' · ')),
            h('span', null, item.total ? '完成 ' + item.wins + '/' + item.total : '暂无记录')))),
        h('div', {className:'mar-route-meta'},
          h('span', null, '允许范围 · ', h('strong', null, route.scope_hint || '按任务说明')),
          h('span', null, '预期产物 · ', h('strong', null, route.expected_output))))))
  }

  function RouteEditorDrawer({
    open,
    route,
    executors,
    draft,
    onDraft,
    onAddFallback,
    onRemoveFallback,
    onSave,
    onCancel,
  }) {
    const lastRouteRef = useRef(route)
    if (route) lastRouteRef.current = route
    const activeRoute = route || lastRouteRef.current
    const isOpen = Boolean(open && route)
    const {present, exiting, ref: panelRef, backdropRef} = useAnimatedPresence(React, isOpen, {mode: 'drawer-right'})
    useOverlayFocus({open: isOpen, ref: panelRef, onClose: onCancel})

    if (!present || !activeRoute) return null
    const changed = field => value => onDraft(field, value)
    const updateFallback = (index, patch) => onDraft(
      'fallbacks',
      (draft.fallbacks || []).map((item, itemIndex) => (
        itemIndex === index ? {...item, ...patch} : item
      )),
    )
    const preferredExecutor = executors.find(item => `${item.kind}::${item.id}` === (draft.preferredValue || ''))
    const executorItems = [
      {value: '', label: '不指定'},
      ...executors.map(item => ({value: `${item.kind}::${item.id}`, label: routeExecutorLabel(item)})),
    ]
    const preferredRef = {
      ...(refFromValue(draft.preferredValue) || {}),
      model: draft.preferredModel || '',
      reasoning_effort: draft.preferredEffort || '',
    }
    const used = new Set([
      preferredRef,
      ...(draft.fallbacks || []),
    ].filter(ref => refValue(ref)).map(routeRefKey))
    const fallbackOptions = [
      {value: '', label: '选择一个执行器加入备选…'},
      ...executors
        .filter(item => !used.has(routeRefKey({
          kind: item.kind,
          executor_id: item.id,
          model: '',
          reasoning_effort: '',
        })))
        .map(item => ({value: `${item.kind}::${item.id}`, label: routeExecutorLabel(item)})),
    ]
    return h('div', {
      ref: backdropRef,
      className: 'mar-route-drawer-backdrop',
      'data-fp-overlay': '',
      style: exiting ? {pointerEvents: 'none'} : undefined,
      onMouseDown: event => {
        if (event.target === event.currentTarget) onCancel()
      },
    },
      h('aside', {
        ref: panelRef,
        tabIndex: -1,
        className: 'mar-route-drawer',
        role: 'dialog',
        'aria-modal': 'true',
        'aria-label': `编辑${activeRoute.title}`,
      },
        h('header', {className: 'mar-route-drawer-head'},
          h('div', null,
            h('h2', null, activeRoute.title),
            h('p', null, activeRoute.description)),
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
            onSave(activeRoute, draft)
          },
        },
          h('div', {className: 'mar-route-drawer-body'},
            h('section', {className: 'mar-drawer-section'},
              h('div', {className: 'mar-drawer-section-head'},
                h('b', null, '01'),
                h('div', null,
                  h('h3', null, '权限与首选'))),
              h('div', {className: 'mar-drawer-field-grid'},
                h('label', {className: 'mar-drawer-field'},
                  h('span', null, '任务权限'),
                  h(Choice, {
                    value: draft.permission || 'readonly',
                    items: PERMISSION_ITEMS,
                    onValueChange: changed('permission'),
                    'aria-label': `${activeRoute.title} 权限`,
                  })),
                h('label', {className: 'mar-drawer-field'},
                  h('span', null, '首选执行器'),
                  h(Choice, {
                    value: draft.preferredValue || '',
                    items: executorItems,
                    onValueChange: changed('preferredValue'),
                    'aria-label': `${activeRoute.title} 首选执行器`,
                  })))),
              preferredExecutor && h('div', {className: 'mar-route-model-box'},
                preferredExecutor.kind === 'cli' && h(React.Fragment, null,
                  h(CliModelField, {label:'首选模型', models:routeModelOptions(preferredExecutor), value:draft.preferredModel,
                    onChange:changed('preferredModel'), placeholder:`留空跟随执行器默认（${preferredExecutor.effective_model || 'CLI 当前默认'}）`}),
                  preferredExecutor.supports_reasoning_effort && h('label', {className: 'mar-drawer-field'}, '首选思考强度（可留空）', h(Choice, {value: draft.preferredEffort || '', items: [{value: '', label: `跟随执行器默认（${preferredExecutor.reasoning_effort ? effortLabel(preferredExecutor.reasoning_effort) : 'CLI 默认'}）`}, ...(preferredExecutor.reasoning_efforts || []).map(value => ({value, label: effortLabel(value)}))], onValueChange: changed('preferredEffort')})),
                  h('small', {className: 'mar-field-hint'}, '执行器与模型独立配置；模型不受主 Agent 当前模型限制，可输入列表外的模型标识。')),
                preferredExecutor.kind === 'api' && h('label', {className: 'mar-drawer-field'}, '首选模型（可留空）', h(Choice, {value: draft.preferredModel || '', items: [{value: '', label: `跟随执行器默认（${preferredExecutor.selected_model || preferredExecutor.models?.[0] || '默认'}）`}, ...(preferredExecutor.models || []).map(model => ({value: model, label: model}))], onValueChange: changed('preferredModel')}))),

            h('section', {className: 'mar-drawer-section'},
              h('div', {className: 'mar-drawer-section-head'},
                h('b', null, '02'),
                h('div', null,
                  h('h3', null, '备选顺序'))),
              (draft.fallbacks || []).length
                ? h('div', {className: 'mar-route-fallback-list'},
                    ...(draft.fallbacks || []).map((ref, index) => {
                      const item = executors.find(executor => `${executor.kind}::${executor.id}` === refValue(ref))
                      const model = String(ref.model || '').trim() || routeExecutorModel(item)
                      return h('div', {key: `${routeRefKey(ref)}::${index}`, className: 'mar-route-fallback-item'},
                        h('div', {className: 'mar-route-fallback-head'},
                          h('b', null, index + 1),
                          h('div', null,
                            h('strong', null, item?.name || ref.executor_id),
                            h('small', null, item ? [item.source || '未标注来源', model].filter(Boolean).join(' · ') : '模型未知')),
                          h('button', {
                            type: 'button',
                            className: 'mar-route-fallback-remove',
                            onClick: () => onRemoveFallback(index),
                            'aria-label': `移除备选 ${item?.name || ref.executor_id}`,
                          }, '×')),
                        item && h('div', {className: 'mar-route-fallback-config'},
                          item.kind === 'cli' && h(React.Fragment, null,
                            h(CliModelField, {
                              label: '备用模型',
                              models: routeModelOptions(item),
                              value: ref.model || '',
                              onChange: value => updateFallback(index, {model: value}),
                              maxLength: 200,
                              placeholder: `留空跟随执行器默认（${item.effective_model || 'CLI 当前默认'}）`,
                            }),
                            item.supports_reasoning_effort && h('label', {className: 'mar-drawer-field'},
                              h('span', null, '备用思考强度（可留空）'),
                              h(Choice, {
                                value: ref.reasoning_effort || '',
                                items: [{value: '', label: `跟随执行器默认（${item.reasoning_effort ? effortLabel(item.reasoning_effort) : 'CLI 默认'}）`},
                                  ...(item.reasoning_efforts || []).map(value => ({value, label: effortLabel(value)}))],
                                onValueChange: value => updateFallback(index, {reasoning_effort: value}),
                              }))),
                          item.kind === 'api' && h('label', {className: 'mar-drawer-field'},
                            h('span', null, '备用模型（可留空）'),
                            h(Choice, {
                              value: ref.model || '',
                              items: [{value: '', label: `跟随执行器默认（${item.selected_model || item.models?.[0] || '默认'}）`},
                                ...(item.models || []).map(value => ({value, label: value}))],
                              onValueChange: value => updateFallback(index, {model: value}),
                            }))))
                    }))
                : h('div', {className: 'mar-drawer-empty'}, '还没有备选执行器。'),
              fallbackOptions.length > 1 && h(Choice, {
                value: '',
                items: fallbackOptions,
                onValueChange: value => {
                  if (value) onAddFallback(value)
                },
                'aria-label': `${activeRoute.title} 添加备选执行器`,
              })),

            h('section', {className: 'mar-drawer-section'},
              h('div', {className: 'mar-drawer-section-head'},
                h('b', null, '03'),
                h('div', null,
                  h('h3', null, '筛选条件与评分'))),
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
                    h('strong', null, '需要访问当前工作区'))),
                h('label', {className: `mar-condition-card${draft.source_differs ? ' on' : ''}`},
                  h('input', {
                    type: 'checkbox',
                    checked: !!draft.source_differs,
                    onChange: event => changed('source_differs')(event.target.checked),
                  }),
                  h('i', null),
                  h('span', null,
                    h('strong', null, '与当前实现者使用不同来源')))),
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
                  h('h3', null, '预期产物'))),
              h('label', {className: 'mar-drawer-field'},
                h('span', null, '交付内容'),
                h('input', {
                  type: 'text',
                  maxLength: 120,
                  value: draft.expected_output || '',
                  onChange: event => changed('expected_output')(event.target.value),
                  placeholder: '例如：方案与任务拆分',
                })))),

          h('footer', {className: 'mar-route-drawer-foot'},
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
          h('h2', null, tool.name),
          h('span', {className: `mar-tool-status ${tool.status}`, title: tool.status_label || tool.status},
            h('span', null, tool.status_label || tool.status))),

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
            h('span', {className: 'mar-route-label'}, '工具操作'),
            h('div', {className: 'mar-tool-chips'},
              ...(tool.operations || []).map(item => h('code', {key: item}, item)))),
          h('details', {className:'mar-advanced'},
            h('summary', null, '权限与运行条件'),
            h('p', null, tool.summary), h('p', null, tool.why),
            h('div', {className: 'mar-tool-requirements'},
              ...(tool.requirements || []).map(item => h('article', {key: item.id},
                h('strong', null, item.title),
                h('p', null, item.detail)))))))))
  }

  function CliPresetModal({open, baseClis, apiProfiles = [], initial, saving, onClose, onSubmit}) {
    const [values, setValues] = useState({base_executor_id: '', display_name: '', model: '', reasoning_effort: '', source: '', main_mode: 'code', billing: 'unknown', aesthetic: null, cost: null, intelligence: null, api_mode: 'official', api_profile_id: '', api_base_url: '', api_key: ''})
    const {present, exiting, ref: panelRef, backdropRef} = useAnimatedPresence(React, open, {mode: 'cloth'})
    useEffect(() => {
      if (open) setValues({base_executor_id: initial?.base_executor_id || initial?.id || baseClis[0]?.id || '', display_name: '', model: initial?.selected_model || '', reasoning_effort: initial?.reasoning_effort || '', source: initial?.source || '', main_mode: initial?.main_mode || 'code', billing: initial?.billing || 'unknown', aesthetic: initial?.aesthetic ?? null, cost: initial?.cost ?? null, intelligence: initial?.intelligence ?? null, api_mode: 'official', api_profile_id: '', api_base_url: '', api_key: ''})
    }, [open, initial, baseClis])
    useOverlayFocus({open, ref: panelRef, onClose})
    if (!present) return null
    const change = field => value => setValues(current => ({...current, [field]: value}))
    const currentBase = baseClis.find(item => item.id === values.base_executor_id) || baseClis[0]
    const models = cliModels(currentBase, values, apiProfiles)
    const apiFields = currentBase?.supports_third_party_api ? h('div', {className: 'mar-cli-api-box'},
      h('label', null, '认证 / API 来源', h(Choice, {value: values.api_mode || 'official', items: API_MODE_ITEMS, onValueChange: change('api_mode')})),
      values.api_mode === 'provider' && h('label', null, '选择已保存的 API 渠道', h(Choice, {value: values.api_profile_id || '', items: [{value: '', label: '请选择第三方 API 渠道'}, ...apiProfiles.map(profile => ({value: profile.id, label: `${profile.name} (${String(profile.protocol || '').toUpperCase()}${profile.available ? '' : ' · 未就绪'})`}))], onValueChange: change('api_profile_id')})),
      values.api_mode === 'custom' && h(React.Fragment, null,
        h('label', null, '第三方 Base URL', h('input', {type: 'text', maxLength: 500, value: values.api_base_url || '', onChange: event => change('api_base_url')(event.target.value), placeholder: '例如：https://api.example.com/v1 或 http://127.0.0.1:3425/v1'})),
        h('label', null, '第三方 API Key', h('input', {type: 'password', maxLength: 500, value: values.api_key || '', onChange: event => change('api_key')(event.target.value), placeholder: '输入第三方 API Key（本地加密存储）'}))),
      h('small', {className: 'mar-field-hint'}, `${Object.values(currentBase.api_env_map || {}).join(' / ')} 运行时自动注入；留空沿用本机默认。`)) : null
    return h('div', {ref: backdropRef, className: 'mar-picker-backdrop', 'data-fp-overlay': '', style: exiting ? {pointerEvents: 'none'} : undefined, onMouseDown: event => {if (event.target === event.currentTarget) onClose()}},
      h('section', {ref: panelRef, tabIndex: -1, className: 'mar-preset-modal', role: 'dialog', 'aria-modal': 'true', 'aria-label': '新建 CLI 预设'},
        h('header', {className: 'mar-picker-head'}, h('div', null, h('h2', null, '新建 CLI 预设'), h('p', null, '基于现有 CLI 创建独立的模型与思考强度配置。')), h('button', {type: 'button', className: 'mar-picker-close', onClick: onClose, 'aria-label': '关闭'}, '×')),
        h('form', {className: 'mar-preset-form', onSubmit: event => {event.preventDefault(); onSubmit(values)}},
          h('label', null, '底层 CLI', h(Choice, {value: values.base_executor_id, items: baseClis.map(c => ({value: c.id, label: `${c.name}${c.effective_model ? ` · ${c.effective_model}` : ''}${c.available ? '' : '（未就绪）'}`})), onValueChange: change('base_executor_id')})),
          apiFields,
          h('label', null, '预设名称（必填）', h('input', {type: 'text', maxLength: 120, required: true, value: values.display_name, onChange: event => change('display_name')(event.target.value), placeholder: '例如 Codex · 强推理 或 Claude · DeepSeek'})),
          h(CliModelField, {label:'模型（可选）', models, value:values.model, onChange:change('model'), maxLength:200,
            placeholder:`留空跟随 CLI 当前模型（${currentBase?.effective_model || '读取 CLI 配置'}）`}),
          h('label', null, '思考强度', currentBase?.supports_reasoning_effort ? h(Choice, {value: values.reasoning_effort, items: effortItems(currentBase.reasoning_efforts), onValueChange: change('reasoning_effort')}) : h('small', {className: 'mar-field-hint'}, '该 CLI 暂不支持命令行思考强度参数（将跟随 CLI 默认）')),
          h('label', null, '来源', h('input', {type: 'text', maxLength: 60, value: values.source, onChange: event => change('source')(event.target.value), placeholder: '例如 OpenAI、Anthropic、DeepSeek'})),
          h('div', {className: 'mar-editor-grid'}, h('label', null, '工作区权限', h(Choice, {value: values.main_mode, items: MODE_ITEMS, onValueChange: change('main_mode')})), h('label', null, '计费方式', h(Choice, {value: values.billing, items: BILLING_ITEMS, onValueChange: change('billing')}))),
          h('div', {className: 'mar-score-editor'}, ...['aesthetic', 'cost', 'intelligence'].map((field, i) => h('label', {key: field}, ['审美', '成本', '智力'][i], h('input', {type: 'number', min: 1, max: 10, value: values[field] ?? '', placeholder: '可选 1–10', onChange: event => change(field)(event.target.value === '' ? null : Math.max(1, Math.min(10, Number(event.target.value))))})))),
          h('footer', {className: 'mar-editor-actions'}, h('div', null, h(Button, {type: 'button', size: 'md', onClick: onClose}, '取消'), h(Button, {type: 'submit', size: 'md', variant: 'filled', disabled: saving}, saving ? '创建中…' : '创建预设'))))))
  }

  function ExecutorPicker({open, catalog, adding, onClose, onAdd, onCreatePreset}) {
    const {present, exiting, ref: panelRef, backdropRef} = useAnimatedPresence(React, open, {mode: 'cloth'})
    useOverlayFocus({open, ref: panelRef, onClose})

    if (!present) return null
    const groups = [
      {kind: 'cli', title: 'CLI 执行器', description: '可读取、修改并验证项目文件的本机执行工具'},
    ]
    return h('div', {
      ref: backdropRef,
      className: 'mar-picker-backdrop',
      'data-fp-overlay': '',
      style: exiting ? {pointerEvents: 'none'} : undefined,
      onMouseDown: event => {
        if (event.target === event.currentTarget) onClose()
      },
    },
      h('aside', {
        ref: panelRef,
        tabIndex: -1,
        className: 'mar-picker',
        role: 'dialog',
        'aria-modal': 'true',
        'aria-label': '手动添加 CLI 执行器',
      },
        h('header', {className: 'mar-picker-head'},
          h('div', null,
            h('h2', null, '手动添加 CLI 执行器'),
            h('p', null, '加入规则表后即可配置权限与评分；未就绪的执行器需先完成安装或认证。')),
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
                    : [item.description || `${item.custom ? '自定义' : '内置'} Harness`, item.collaboration_capability || (item.can_delegate ? '支持 FlowPilot 协作工具' : '不支持 MCP 协作工具'), `当前模型：${item.effective_model || '跟随 CLI 默认'}`].join(' · ')
                  return h('div', {
                    className: `mar-candidate${item.added ? ' added' : ''}`,
                    key: keyOf(item),
                  },
                    h('span', {className: `mar-kind mar-kind-${item.kind}`},
                      item.kind === 'api' ? 'API' : 'CLI'),
                    h('div', {className: 'mar-candidate-copy'},
                      h('div', {className: 'mar-candidate-title'},
                        h('strong', null, item.name),
                        item.added && h('span', {className: 'mar-added'}, '已加入')),
                      h('small', null, detail),
                      h('em', {className: item.available ? 'ready' : ''},
                        item.available ? '本机可调用' : (item.reason || '当前未就绪'))),
                    h('div', {className: 'mar-candidate-actions'},
                      item.kind === 'cli' && h('button', {
                        type: 'button',
                        className: 'mar-btn-ghost',
                        onClick: () => onCreatePreset(item),
                      }, '＋ 新建预设'),
                      !item.added && h('button', {
                        type: 'button',
                        className: 'mar-btn-outline',
                        disabled: !!adding,
                        onClick: () => onAdd(item),
                      }, adding === keyOf(item) ? '添加中…' : '加入规则表')))
                })
              : h('p', {className: 'mar-candidate-empty'}, '当前没有检测到可添加的项。'))))))
  }

  function DelegationModules({modules, maxUnfinished, saving, dirty, onToggle, onScore, onRemoveLegacy, onMaxUnfinished, onSave}) {
    return h('section', {className: 'mar-modules-panel'},
      h('div', {className: 'mar-section-head'},
        h('h2', null, '全局硬约束'),
        h('span', {className:'mar-section-note'}, '对所有子任务生效')),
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
      h('div', {className: 'mar-module mar-capacity-module'},
        h('div', {className: 'mar-module-copy'},
          h('strong', null, '未完成子任务上限'),
          h('p', null, '每个主 Agent 会话执行中与排队中合计；满额时先等待再继续派发，任务结束后自动释放。')),
        h('label', {className: 'mar-capacity-input'},
          h('input', {
            type: 'number',
            min: 1,
            max: 64,
            step: 1,
            value: maxUnfinished,
            disabled: saving,
            'aria-label': '未完成子任务上限',
            onChange: event => onMaxUnfinished(event.target.value),
          }),
          h('span', null, '个'))),
      h('div', {className: 'mar-modules-foot'},
        h(Button, {
          type: 'button',
          variant: 'filled',
          onClick: onSave,
          disabled: saving || !dirty,
        }, saving ? '保存中…' : '保存全局约束')))
  }

  return function MainAgentRules({onOpenMainAgents} = {}) {
    const [confirm, confirmDialog] = useConfirmDialog()
    const [data, setData] = useState({
      api: [],
      cli: [],
      apiProfiles: [],
      candidates: EMPTY_CANDIDATES,
      routes: [],
      tools: [],
      settings: {modules: [], max_unfinished_tasks: 16},
    })
    const [modules, setModules] = useState([])
    const [maxUnfinished, setMaxUnfinished] = useState('16')
    const [loading, setLoading] = useState(true)
    const [tab, setTab] = useState('capabilities')
    const [savingModules, setSavingModules] = useState(false)
    const [pickerOpen, setPickerOpen] = useState(false)
    const [presetBase, setPresetBase] = useState(null)
    const [savingPreset, setSavingPreset] = useState(false)
    const [refreshing, setRefreshing] = useState(false)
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
          cli: Array.isArray(next?.cli) ? next.cli : [],
          apiProfiles: Array.isArray(next?.api_profiles) ? next.api_profiles : [],
          candidates: next?.candidates || EMPTY_CANDIDATES,
          routes: Array.isArray(next?.routes) ? next.routes : [],
          tools: Array.isArray(next?.tools) ? next.tools : [],
          settings: {...(next?.settings || {}), modules: nextModules},
        })
        setModules(nextModules)
        const nextLimit = Number(next?.settings?.max_unfinished_tasks)
        setMaxUnfinished(String(Number.isInteger(nextLimit) && nextLimit >= 1 && nextLimit <= 64 ? nextLimit : 16))
        setError('')
      } catch (problem) {
        if (!silent) setError(problem.message || String(problem))
      } finally {
        if (!silent) setLoading(false)
      }
    }, [])

    useEffect(() => { load() }, [load])
    useEffect(() => {
      if (!notice) return
      const timer = setTimeout(() => setNotice(''), 3500)
      return () => clearTimeout(timer)
    }, [notice])

    const all = useMemo(() => [...(data.cli || [])], [data.cli])
    const allowedCount = all.filter(item => item.enabled).length
    const modulesDirty = useMemo(() => {
      const limit = Number(maxUnfinished)
      const validLimit = Number.isInteger(limit) && limit >= 1 && limit <= 64
      return JSON.stringify(modules.map(modulePayload))
        !== JSON.stringify((data.settings.modules || []).map(modulePayload))
        || !validLimit
        || limit !== Number(data.settings.max_unfinished_tasks || 16)
    }, [modules, data.settings, maxUnfinished])

    async function refreshModels() {
      setRefreshing(true)
      try {
        const next = await request('/main-agent-rules/cli/refresh-models', {method: 'POST', body: '{}'})
        setData(current => ({
          ...current,
          cli: Array.isArray(next?.cli) ? next.cli : current.cli,
          apiProfiles: Array.isArray(next?.api_profiles) ? next.api_profiles : current.apiProfiles,
          candidates: next?.candidates || current.candidates,
          routes: Array.isArray(next?.routes) ? next.routes : current.routes,
        }))
        setError('')
        setNotice('已刷新 CLI 模型列表。')
      } catch (problem) {
        setError(problem.message)
      } finally {
        setRefreshing(false)
      }
    }

    function createPreset(item) { setPresetBase(item) }

    async function submitPreset(values) {
      setSavingPreset(true); setError('')
      try { await request('/main-agent-rules/cli-presets', {method: 'POST', body: JSON.stringify(values)}); setPresetBase(null); setNotice(`已创建 CLI 预设“${values.display_name}”。`); await load(true) }
      catch (problem) { setError(problem.message || String(problem)) }
      finally { setSavingPreset(false) }
    }

    function beginEdit(item) {
      setEditing(keyOf(item))
      setError('')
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
      const ok = await confirm({
        title: '移除规则',
        message: `将移除“${item.name}”在主 Agent 中的规则，不会删除底层 API 配置或本机 CLI。`,
        confirmLabel: '移除',
        cancelLabel: '取消',
        danger: true,
      })
      if (!ok) return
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
      const limit = Number(maxUnfinished)
      if (!Number.isInteger(limit) || limit < 1 || limit > 64) {
        setError('未完成子任务上限需为 1–64 的整数。')
        return
      }
      setSavingModules(true)
      setError('')
      try {
        const settings = await request('/main-agent-rules/settings', {
          method: 'PUT',
          body: JSON.stringify({
            modules: modules.map(modulePayload),
            max_unfinished_tasks: limit,
          }),
        })
        const nextModules = Array.isArray(settings?.modules) ? settings.modules : []
        const nextLimit = Number(settings?.max_unfinished_tasks)
        setModules(nextModules)
        setMaxUnfinished(String(Number.isInteger(nextLimit) && nextLimit >= 1 && nextLimit <= 64 ? nextLimit : 16))
        setData(current => ({...current, settings}))
        setNotice('全局硬约束与未完成子任务上限已保存；后续派发生效。')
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
          model: ref.model || '',
          reasoning_effort: ref.reasoning_effort || '',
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
          fallbacks: (current.fallbacks || []).filter(ref => (
            routeRefKey(ref) !== routeRefKey({
              ...(refFromValue(value) || {}),
              model: '',
              reasoning_effort: '',
            })
          )),
        }
      })
    }

    function addRouteFallback(value) {
      const ref = refFromValue(value)
      if (!ref) return
      setRouteDraft(current => {
        const candidate = {...ref, model: '', reasoning_effort: ''}
        const preferred = {
          ...(refFromValue(current.preferredValue) || {}),
          model: current.preferredModel || '',
          reasoning_effort: current.preferredEffort || '',
        }
        if (preferred && routeRefKey(preferred) === routeRefKey(candidate)) return current
        if ((current.fallbacks || []).some(item => routeRefKey(item) === routeRefKey(candidate))) return current
        return {...current, fallbacks: [...(current.fallbacks || []), candidate]}
      })
    }

    function removeRouteFallback(target) {
      setRouteDraft(current => {
        const fallbacks = current.fallbacks || []
        if (typeof target === 'number') {
          return {...current, fallbacks: fallbacks.filter((_, index) => index !== target)}
        }
        return {...current, fallbacks: fallbacks.filter(item => refValue(item) !== target)}
      })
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
            fallbacks: (values.fallbacks || []).map(ref => ({
              kind: ref.kind,
              executor_id: ref.executor_id,
              model: String(ref.model || '').trim(),
              reasoning_effort: String(ref.reasoning_effort || '').trim(),
            })),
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

    const renderExecutors = items => h('section', {className:'mar-directory'},
          h('div', {className:'mar-directory-head'},
            h('h2', null, '执行器列表'),
            h('span', null, `${allowedCount} / ${items.length} 已启用`),
            h('button', {type:'button', className:'mar-text-button', disabled:refreshing, onClick:refreshModels},
              refreshing ? '正在读取…' : '刷新 CLI 模型')),
          h('div', {className:'mar-line mar-columns', 'aria-hidden':true},
            ...['执行器','默认模型','工作区权限','调用状态','允许担任主 Agent','操作'].map(name=>h('span',{key:name}, name))),
            ...items.map(item => h(RuleCard, {
              key: keyOf(item),
              error, item,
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
              apiProfiles: data.apiProfiles,
            })))

    const routeBeingEdited = data.routes.find(route => route.task_type === editingRoute)

    return h('section', {className: 'mar-page'},
      h('header', {className: 'mar-hero'},
        h('div', null,
          h('h1', null, '主 Agent 规则'),
          h('p', null, {
            capabilities:'在这里启用执行器，进入主 Agent 会话后再选择具体模型。',
            routes:'为每类子任务选择执行器，未指定时按能力评分自动分派。',
            tools:'查看执行器可用的工作区操作和权限范围。',
          }[tab])),
        h('div', {className: 'mar-hero-actions'},
          tab === 'capabilities' && h(Button, {
            type: 'button',
            variant: 'filled',
            onClick: () => setPickerOpen(true),
          }, '＋ 添加执行器'),
          onOpenMainAgents && h(Button, {type: 'button', size: 'md', onClick: onOpenMainAgents}, '打开主 Agent'))),

      error && h('div', {className: 'mar-notice error', role: 'alert'},
        h('span', null, error), h('button', {type: 'button', onClick: () => setError('')}, '×')),
      notice && h('div', {className: 'mar-notice success', role: 'status'},
        h('span', null, notice), h('button', {type: 'button', onClick: () => setNotice('')}, '×')),

      h('div', {className:'mar-toolbar'},
        SegmentedControl
          ? h(SegmentedControl, {
              className: 'mar-tabs-segmented',
              size: 'md',
              'aria-label': '主 Agent 规则分层',
              value: tab,
              onValueChange: setTab,
              items: [
                {value: 'capabilities', label: '执行器'},
                {value: 'routes', label: '子任务路由'},
                {value: 'tools', label: '项目工具'},
              ],
            })
          : h('div', {className:'mar-tabs', role:'tablist', 'aria-label':'主 Agent 规则分层'},
              ...[['capabilities','执行器'],['routes','子任务路由'],['tools','项目工具']].map(([key,label]) =>
                h('button', {
                  key, type:'button', role:'tab', className:tab === key ? 'active' : '',
                  'aria-selected':tab === key, onClick:()=>setTab(key),
                }, label)))),

      tab === 'capabilities'
        ? h(React.Fragment, null,
            loading
              ? h('div', {className: 'mar-loading'}, '正在读取已加入的 CLI 执行器…')
              : h(React.Fragment, null,
                  !all.length && h('section', {className: 'mar-empty'},
                    h('span', {className: 'mar-empty-mark'}, '＋'),
                    h('div', null,
                      h('strong', null, '先添加一个 CLI 执行器'),
                      h('p', null, '模型 API 仍可在看板中用于需求拆解、命名等文本任务。'))),
                  !!all.length && renderExecutors(all)))
        : tab === 'routes'
          ? h(React.Fragment, null,
            loading
              ? h('div', {className: 'mar-loading'}, '正在读取任务路由表…')
              : h(TaskRoutes, {
                  routes: data.routes,
                  onEdit: beginEditRoute,
                }),
            h(DelegationModules, {
              modules,
              maxUnfinished,
              saving: savingModules,
              dirty: modulesDirty,
              onToggle: toggleModule,
              onScore: setModuleScore,
              onRemoveLegacy: removeLegacyModule,
              onMaxUnfinished: setMaxUnfinished,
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
      h(CliPresetModal, {open: !!presetBase, baseClis: (data.candidates?.cli || []).filter(item => !item.is_preset), apiProfiles: data.apiProfiles, initial: presetBase, saving: savingPreset, onClose: () => setPresetBase(null), onSubmit: submitPreset}),
      h(RouteEditorDrawer, {
        open: tab === 'routes' && !!routeBeingEdited,
        route: routeBeingEdited,
        executors: all,
        draft: routeDraft,
        onDraft: updateRouteDraft,
        onAddFallback: addRouteFallback,
        onRemoveFallback: removeRouteFallback,
        onSave: saveRoute,
        onCancel: () => setEditingRoute(''),
      }),
      confirmDialog)
  }
}
