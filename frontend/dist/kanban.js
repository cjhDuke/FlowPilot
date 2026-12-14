import {
  COLUMNS, PRIORITIES, PRIORITY_LABELS, STATUS_LABELS,
  moveCard, sortCards, visibleCards,
} from './kanban-model.js'

const STATUS_ITEMS = COLUMNS.map(item => ({value: item.id, label: item.label}))

function emptyForm(status = 'backlog') {
  return {title: '', detail: '', status, priority: 'medium', assignee: '', tags: ''}
}

function fromCard(card) {
  return {
    id: card.id,
    title: card.title,
    detail: card.detail || '',
    status: card.status,
    priority: card.priority,
    assignee: card.assignee || '',
    tags: (card.tags || []).join('，'),
  }
}

export function createKanban(React, glass, request, Choice) {
  const {createElement: h, useEffect, useMemo, useRef, useState} = React
  const {Button, Input, Modal, SearchField} = glass
  const glyph = path => h('svg', {viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor',
    strokeWidth: 1.7, strokeLinecap: 'round', strokeLinejoin: 'round', 'aria-hidden': true},
  h('path', {d: path}))
  const icons = {
    plus: glyph('M12 4v16M4 12h16'),
    arrowLeft: glyph('M15 5l-7 7 7 7'),
    arrowRight: glyph('M9 5l7 7-7 7'),
    edit: glyph('M4 20h4L19 9l-4-4L4 16ZM14 6l4 4'),
  }
  const btn = (label, onClick, props = {}) => h(Button, {type: 'button', onClick, ...props}, label)

  function Card({card, onEdit, onMove, onDragStart, onDragOver, onDrop, dragging, dropBefore}) {
    return h('article', {
      className: 'kanban-card' + (dragging ? ' dragging' : '') + (dropBefore ? ' drop-before' : ''),
      draggable: true, tabIndex: 0, role: 'button',
      'aria-label': `编辑需求 ${card.title}`,
      onClick: () => onEdit(card),
      onKeyDown: event => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault()
          onEdit(card)
        }
      },
      onDragStart: event => onDragStart(event, card),
      onDragOver: event => onDragOver(event, card),
      onDrop: event => onDrop(event, card.status, card.id),
    },
    h('div', {className: 'kanban-card-top'},
      h('span', {className: `kanban-priority ${card.priority}`}, PRIORITY_LABELS[card.priority] || '中'),
      h('span', {className: 'kanban-updated'}, new Date(card.updated).toLocaleDateString('zh-CN',
        {month: '2-digit', day: '2-digit'}))),
    h('strong', {className: 'kanban-card-title'}, card.title),
    card.detail && h('p', {className: 'kanban-card-detail'}, card.detail),
    card.tags?.length > 0 && h('div', {className: 'kanban-tags'},
      ...card.tags.map(tag => h('span', {key: tag}, tag))),
    h('div', {className: 'kanban-card-foot'},
      h('span', {className: 'kanban-assignee', title: card.assignee || '未指派'},
        card.assignee ? card.assignee.slice(0, 1).toLocaleUpperCase() : '·',
        h('small', null, card.assignee || '未指派')),
      h('span', {className: 'kanban-move'},
        h('button', {type: 'button', title: '移到上一列', 'aria-label': '移到上一列',
          onClick: event => { event.stopPropagation(); onMove(card, -1) }}, icons.arrowLeft),
        h('button', {type: 'button', title: '移到下一列', 'aria-label': '移到下一列',
          onClick: event => { event.stopPropagation(); onMove(card, 1) }}, icons.arrowRight))))
  }

  return function Kanban() {
    const [cards, setCards] = useState(null)
    const [query, setQuery] = useState('')
    const [editing, setEditing] = useState(null)
    const [confirm, setConfirm] = useState(null)
    const [busy, setBusy] = useState(false)
    const [error, setError] = useState('')
    const [dragging, setDragging] = useState('')
    const [drop, setDrop] = useState(null)
    const drag = useRef(null)
    const ignoreClick = useRef(false)

    useEffect(() => {
      let live = true
      request('/kanban').then(items => {
        if (live) setCards(sortCards(items))
      }).catch(problem => {
        if (live) { setCards([]); setError(String(problem)) }
      })
      return () => { live = false }
    }, [])

    const filtered = useMemo(() => visibleCards(cards || [], query), [cards, query])
    const grouped = useMemo(() => Object.fromEntries(
      COLUMNS.map(column => [column.id, filtered.filter(card => card.status === column.id)])
    ), [filtered])
    const counts = useMemo(() => Object.fromEntries(
      COLUMNS.map(column => [column.id, (cards || []).filter(card => card.status === column.id).length])
    ), [cards])

    function openNew(status = 'backlog') {
      setEditing(emptyForm(status))
      setError('')
    }

    function openEdit(card) {
      if (ignoreClick.current) return
      setEditing(fromCard(card))
      setError('')
    }

    function close() {
      if (!busy) { setEditing(null); setError('') }
    }

    function payload() {
      return {
        title: editing.title.trim(),
        detail: editing.detail.trim(),
        status: editing.status,
        priority: editing.priority,
        assignee: editing.assignee.trim(),
        tags: [...new Set(editing.tags.split(/[,，]/).map(tag => tag.trim()).filter(Boolean))].slice(0, 10),
      }
    }

    async function save(event) {
      event.preventDefault()
      if (!editing || busy || !editing.title.trim()) return
      setBusy(true)
      setError('')
      try {
        const saved = editing.id
          ? await request('/kanban/' + editing.id, 'PATCH', payload())
          : await request('/kanban', 'POST', payload())
        setCards(items => sortCards(editing.id
          ? items.map(item => item.id === saved.id ? saved : item)
          : [...items, saved]))
        setEditing(null)
      } catch (problem) {
        setError(String(problem))
      } finally {
        setBusy(false)
      }
    }

    async function remove() {
      if (!confirm || busy) return
      setBusy(true)
      setError('')
      try {
        await request('/kanban/' + confirm.id, 'DELETE')
        setCards(items => items.filter(item => item.id !== confirm.id))
        setConfirm(null)
        setEditing(null)
      } catch (problem) {
        setError(String(problem))
      } finally {
        setBusy(false)
      }
    }

    function moveTo(card, status, beforeId = null) {
      const result = moveCard(cards, card.id, status, beforeId)
      if (!result.patch) return
      const previous = cards
      setCards(result.cards)
      setError('')
      request('/kanban/' + card.id, 'PATCH', result.patch).then(saved => {
        setCards(items => sortCards(items.map(item => item.id === saved.id ? saved : item)))
      }).catch(problem => {
        setCards(previous)
        setError(String(problem))
      })
    }

    function shift(card, direction) {
      const index = COLUMNS.findIndex(column => column.id === card.status)
      const next = COLUMNS[index + direction]
      if (next) moveTo(card, next.id, null)
    }

    function onDragStart(event, card) {
      drag.current = card
      ignoreClick.current = true
      event.dataTransfer.effectAllowed = 'move'
      event.dataTransfer.setData('text/plain', card.id)
      setDragging(card.id)
    }

    function onCardDragOver(event, card) {
      event.preventDefault()
      event.stopPropagation()
      setDrop({status: card.status, before: card.id})
    }

    function onColumnDragOver(event, status) {
      event.preventDefault()
      setDrop(current => current?.status === status && !current.before ? current : {status, before: null})
    }

    function onDrop(event, status, before = null) {
      event.preventDefault()
      event.stopPropagation()
      const card = drag.current
      drag.current = null
      setDragging('')
      setDrop(null)
      if (card) moveTo(card, status, before)
      window.setTimeout(() => { ignoreClick.current = false }, 180)
    }

    const dialogTitle = editing?.id ? '编辑需求' : '新建需求'
    return h('section', {className: 'kanban-view'},
      h('div', {className: 'kanban-toolbar'},
        h('div', {className: 'kanban-summary'},
          h('strong', null, cards ? `${cards.length} 条需求` : '正在读取…'),
          h('span', null, '拖动卡片调整阶段，数据保存在本机。')),
        h(SearchField, {className: 'kanban-search', value: query, onValueChange: setQuery,
          placeholder: '搜索需求、负责人或标签…', 'aria-label': '搜索需求'}),
        btn('新建需求', () => openNew(), {variant: 'filled', icon: icons.plus, disabled: !cards})),
      error && !editing && h('p', {className: 'kanban-error', role: 'alert'}, error),
      h('div', {className: 'kanban-board'},
        ...COLUMNS.map(column => h('section', {key: column.id,
          className: 'kanban-column' + (drop?.status === column.id ? ' over' : ''),
          'data-status': column.id,
          onDragOver: event => onColumnDragOver(event, column.id),
          onDrop: event => onDrop(event, column.id)},
        h('header', {className: 'kanban-column-head'},
          h('span', {className: 'kanban-dot ' + column.id}),
          h('strong', null, column.label),
          h('small', null, counts[column.id] ?? 0),
          h('span', {className: 'kanban-column-hint'}, column.hint),
          btn(null, () => openNew(column.id), {size: 'sm', icon: icons.plus,
            'aria-label': `在${column.label}中新建需求`, title: `在${column.label}中新建需求`})),
        h('div', {className: 'kanban-cards'},
          grouped[column.id].map(card => h(Card, {key: card.id, card,
            onEdit: openEdit, onMove: shift, onDragStart, onDragOver: onCardDragOver,
            onDrop: (event, status, before) => onDrop(event, status, before),
            dragging: dragging === card.id,
            dropBefore: drop?.before === card.id})),
          !grouped[column.id].length && h('p', {className: 'kanban-empty'},
            query ? '没有匹配的需求' : '暂无需求，点击 + 新建'))))),
      h(Modal, {className: 'fp-dialog kanban-dialog', open: !!editing, title: dialogTitle,
        closeButton: false, dismissible: !busy,
        onOpenChange: open => { if (!open) close() },
        footer: h(React.Fragment, null,
          editing?.id && btn('删除', () => setConfirm(editing), {className: 'kanban-danger', disabled: busy}),
          btn('取消', close, {disabled: busy}),
          h(Button, {type: 'submit', form: 'kanban-form', variant: 'filled', loading: busy,
            disabled: !editing?.title?.trim()}, '保存'))},
      h('form', {id: 'kanban-form', className: 'kanban-form', onSubmit: save},
        h('label', null, '标题',
          h(Input, {value: editing?.title || '', maxLength: 200,
            onValueChange: value => setEditing({...editing, title: value}),
            placeholder: '例如：补充分支拓扑的上游状态', 'aria-label': '需求标题'})),
        h('label', null, '说明',
          h('textarea', {className: 'kanban-textarea', value: editing?.detail || '', maxLength: 5000,
            onChange: event => setEditing({...editing, detail: event.target.value}),
            placeholder: '补充验收标准、边界条件或实现提示。'})),
        h('div', {className: 'kanban-form-grid'},
          h('label', null, '状态',
            h(Choice, {items: STATUS_ITEMS, value: editing?.status || 'backlog',
              onValueChange: value => setEditing({...editing, status: value}), 'aria-label': '需求状态'})),
          h('label', null, '优先级',
            h(Choice, {items: PRIORITIES, value: editing?.priority || 'medium',
              onValueChange: value => setEditing({...editing, priority: value}), 'aria-label': '需求优先级'}))),
        h('label', null, '负责人',
          h(Input, {value: editing?.assignee || '', maxLength: 80,
            onValueChange: value => setEditing({...editing, assignee: value}),
            placeholder: '例如：Codex、Claude Code、DeepSeek', 'aria-label': '负责人'})),
        h('label', null, '标签',
          h(Input, {value: editing?.tags || '', maxLength: 300,
            onValueChange: value => setEditing({...editing, tags: value}),
            placeholder: '用逗号分隔，例如：UI、Git、评审', 'aria-label': '需求标签'})),
        error && h('p', {className: 'kanban-error', role: 'alert'}, error))),
      h(Modal, {className: 'fp-dialog kanban-dialog', open: !!confirm, title: '删除这条需求？',
        closeButton: false, dismissible: !busy,
        onOpenChange: open => { if (!open) setConfirm(null) },
        footer: h(React.Fragment, null,
          btn('取消', () => setConfirm(null), {disabled: busy}),
          btn('确认删除', remove, {variant: 'filled', loading: busy, className: 'kanban-danger-fill'}))},
      h('p', null, confirm ? `「${confirm.title}」删除后不会进入归档，也无法恢复。` : '')))
  }
}
