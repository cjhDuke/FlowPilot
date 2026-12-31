import { test } from 'node:test'
import assert from 'node:assert/strict'
import { installPressMotion } from './dist/press.js'
import {
  installDisclosureMotion,
  installOriginTracker,
  installOutsideDismiss,
  getLastOriginRect,
  getElementOriginRect,
  animateClothOpen,
  animateClothClose,
  wrapAnimatedModal,
  useJellyCollapse,
  createJellyCollapse,
} from './dist/sheet-motion.js'

function createEmitter() {
  const listeners = new Map()
  return {
    addEventListener(type, fn, options) {
      const list = listeners.get(type) || []
      const entry = { fn, signal: options?.signal }
      list.push(entry)
      listeners.set(type, list)
      if (options?.signal) {
        options.signal.addEventListener(
          'abort',
          () => {
            const cur = listeners.get(type) || []
            listeners.set(type, cur.filter(item => item !== entry))
          },
          { once: true }
        )
      }
    },
    dispatch(type, event = {}) {
      for (const entry of listeners.get(type) || []) {
        entry.fn(event)
      }
    },
  }
}

function createEnv({ reducedMotion = false } = {}) {
  const root = createEmitter()
  const win = createEmitter()
  const media = createEmitter()
  media.matches = reducedMotion

  const origWindow = globalThis.window
  const origMatchMedia = globalThis.matchMedia
  const origGetComputedStyle = globalThis.getComputedStyle

  globalThis.window = win
  globalThis.matchMedia = () => media
  globalThis.getComputedStyle = el => ({
    scale: el._scale || '1',
    transform: el._transform || 'none',
  })

  const cleanup = installPressMotion(root)
  return {
    root,
    win,
    media,
    teardown() {
      cleanup()
      globalThis.window = origWindow
      globalThis.matchMedia = origMatchMedia
      globalThis.getComputedStyle = origGetComputedStyle
    },
  }
}

function makeButton({
  classes = [],
  attrs = {},
  disabled = false,
  rect = { width: 110, height: 34 },
  scale = '1',
  transform = 'none',
  tagName = 'BUTTON',
  role = '',
  hasAnimate = true,
  parent = null,
} = {}) {
  const calls = []
  const el = {
    tagName,
    disabled,
    isConnected: true,
    _scale: scale,
    _transform: transform,
    parent,
    calls,
    hasAttribute(name) {
      return Object.prototype.hasOwnProperty.call(attrs, name)
    },
    getAttribute(name) {
      return Object.prototype.hasOwnProperty.call(attrs, name) ? attrs[name] : null
    },
    getBoundingClientRect() {
      return rect
    },
    contains(other) {
      let cur = other
      while (cur) {
        if (cur === el) return true
        cur = cur.parent
      }
      return false
    },
    matches(query) {
      const parts = query.split(',').map(s => s.trim())
      return parts.some(part => {
        if (part === '[class*="lg-"]') return classes.some(c => c.includes('lg-'))
        if (part === 'button:enabled') return tagName === 'BUTTON' && !disabled
        if (part === '.lg-tab:not([aria-disabled="true"])') {
          return classes.includes('lg-tab') && attrs['aria-disabled'] !== 'true'
        }
        if (part === '[role="button"]:not([aria-disabled="true"]):not(:disabled)') {
          return role === 'button' && attrs['aria-disabled'] !== 'true' && !disabled
        }
        if (part === '.file-action:not(:has(:disabled))') {
          return classes.includes('file-action') && !disabled
        }
        if (part === '.report-link') return classes.includes('report-link')
        if (part === ':disabled') return disabled
        if (part === '[aria-disabled="true"]') return attrs['aria-disabled'] === 'true'
        if (part === '[data-morphing]') return Object.prototype.hasOwnProperty.call(attrs, 'data-morphing')
        if (part === '.lg-thumb') return classes.includes('lg-thumb')
        if (part === '.lg-segmented .lg-tab') {
          return classes.includes('lg-tab') && Boolean(el.closest('.lg-segmented'))
        }
        if (part === '.lg-button.lg-glass') {
          return classes.includes('lg-button') && classes.includes('lg-glass')
        }
        if (part === '.lg-glass[data-interactive]') {
          return classes.includes('lg-glass')
            && Object.prototype.hasOwnProperty.call(attrs, 'data-interactive')
        }
        if (part === '.main-nav .lg-sidebar-menu-button') {
          return classes.includes('lg-sidebar-menu-button') && Boolean(el.closest('.main-nav'))
        }
        if (part === '.mobile-nav .lg-tab') {
          return classes.includes('lg-tab') && Boolean(el.closest('.mobile-nav'))
        }
        if (part === '.lg-tab-bar .lg-tab') {
          return classes.includes('lg-tab') && Boolean(el.closest('.lg-tab-bar'))
        }
        if (part === '.lg-stepper button') {
          return tagName === 'BUTTON' && Boolean(el.closest('.lg-stepper'))
        }
        if (part === '.lg-toolbar-group button') {
          return tagName === 'BUTTON' && Boolean(el.closest('.lg-toolbar-group'))
        }
        if (part === '[data-no-jelly]') return Object.prototype.hasOwnProperty.call(attrs, 'data-no-jelly')
        if (part === 'input') return tagName === 'INPUT'
        if (part === 'textarea') return tagName === 'TEXTAREA'
        if (part.startsWith('.')) return classes.includes(part.slice(1))
        return false
      })
    },
    closest(query) {
      let cur = el
      while (cur) {
        if (cur.matches(query)) return cur
        cur = cur.parent
      }
      return null
    },
  }
  if (hasAnimate) {
    el.animate = (frames, options) => {
      const anim = { frames, options, cancelled: false, cancel() { this.cancelled = true } }
      calls.push(anim)
      return anim
    }
  }
  return el
}

test('Glisse .lg-button 交给自身按压，非导航 .lg-tab 保留 transform 通道', () => {
  const env = createEnv()
  try {
    const btn = makeButton({
      classes: ['lg-button', 'lg-glass'],
      rect: { width: 120, height: 34 },
      transform: 'translateX(10px)',
    })
    env.root.dispatch('pointerdown', { isPrimary: true, button: 0, pointerId: 1, target: btn })
    env.root.dispatch('click', { detail: 0, target: btn })
    assert.equal(btn.calls.length, 0)

    const tab = makeButton({
      classes: ['lg-tab'],
      rect: { width: 120, height: 34 },
      transform: 'translateX(10px)',
    })
    env.root.dispatch('pointerdown', { isPrimary: true, button: 0, pointerId: 1, target: tab })
    assert.equal(tab.calls.length, 1)
    assert.equal(tab.calls[0].frames[1].transform, 'translateX(10px) scale(1.04, 0.9)')
    assert.equal(tab.calls[0].frames[1].scale, undefined)

    // 模拟按压动画期间 computed transform 已包含挤压，release 仍不得叠乘
    tab._transform = 'translateX(10px) scale(1.04, 0.9)'
    env.win.dispatch('pointerup', { pointerId: 1 })
    assert.equal(tab.calls.length, 2)
    assert.equal(tab.calls[1].options.duration, 240)
    assert.equal(tab.calls[1].frames[1].transform, 'translateX(10px) scale(1.04, 0.9)')
    assert.equal(tab.calls[1].frames[2].transform, 'translateX(10px) scale(0.988, 1.012)')
    assert.equal(tab.calls[1].frames.at(-1).transform, 'translateX(10px)')
    assert.equal(tab.calls[1].frames.every(f => f.scale === undefined), true)
  } finally {
    env.teardown()
  }
})

test('原生普通按钮继续走独立 scale 通道', () => {
  const env = createEnv()
  try {
    const btn = makeButton({ rect: { width: 100, height: 36 }, transform: 'translateY(-50%)' })
    env.root.dispatch('pointerdown', { isPrimary: true, button: 0, pointerId: 2, target: btn })
    assert.equal(btn.calls.length, 1)
    assert.equal(btn.calls[0].frames[1].scale, '1.04 0.9')
    assert.equal(btn.calls[0].frames[1].transform, undefined)

    btn._scale = '1.04 0.9'
    env.win.dispatch('pointerup', { pointerId: 2 })
    assert.equal(btn.calls.length, 2)
    assert.equal(btn.calls[1].options.duration, 240)
    assert.equal(btn.calls[1].frames[2].scale, '0.988 1.012')
    assert.equal(btn.calls[1].frames.at(-1).scale, '1')
  } finally {
    env.teardown()
  }
})

test('小图标按钮与长行按钮使用各自果冻曲线', () => {
  const env = createEnv()
  try {
    const iconBtn = makeButton({ rect: { width: 34, height: 34 } })
    env.root.dispatch('pointerdown', { isPrimary: true, button: 0, pointerId: 3, target: iconBtn })
    env.win.dispatch('pointerup', { pointerId: 3 })
    assert.equal(iconBtn.calls[0].frames[1].scale, '1.05 0.89')
    assert.equal(iconBtn.calls[1].options.duration, 260)
    assert.equal(iconBtn.calls[1].frames[2].scale, '0.982 1.02')

    const wideRow = makeButton({
      classes: ['fp-row'],
      rect: { width: 260, height: 40 },
    })
    env.root.dispatch('pointerdown', { isPrimary: true, button: 0, pointerId: 4, target: wideRow })
    env.win.dispatch('pointerup', { pointerId: 4 })
    assert.equal(wideRow.calls[0].frames[1].scale, '1.012 0.955')
    assert.equal(wideRow.calls[1].options.duration, 200)
    assert.equal(wideRow.calls[1].frames[2].scale, '0.996 1.004')

    const wideButton = makeButton({ rect: { width: 260, height: 40 } })
    env.root.dispatch('pointerdown', { isPrimary: true, button: 0, pointerId: 41, target: wideButton })
    env.win.dispatch('pointerup', { pointerId: 41 })
    assert.equal(wideButton.calls[1].options.duration, 240)

    const denseButton = makeButton({
      classes: ['kanban-card-title-btn'],
      rect: { width: 260, height: 40 },
    })
    env.root.dispatch('pointerdown', { isPrimary: true, button: 0, pointerId: 42, target: denseButton })
    env.win.dispatch('pointerup', { pointerId: 42 })
    assert.equal(denseButton.calls[0].frames[1].scale, '1.018 0.96')
    assert.equal(denseButton.calls[1].options.duration, 140)
    assert.equal(denseButton.calls[1].frames.length, 3)
    assert.equal(denseButton.calls[1].frames[2].scale, '1')
  } finally {
    env.teardown()
  }
})

test('禁用、data-morphing、.lg-thumb 和 prefers-reduced-motion 均不触发动画', () => {
  const env = createEnv()
  try {
    const disabledBtn = makeButton({ classes: ['lg-button'], disabled: true })
    const morphBtn = makeButton({ classes: ['lg-button'], attrs: { 'data-morphing': '' } })
    const thumb = makeButton({ classes: ['lg-thumb'], role: 'button' })
    const noJelly = makeButton({ attrs: { 'data-no-jelly': '' } })
    const segmented = makeButton({ classes: ['lg-segmented'] })
    const segmentedTab = makeButton({ classes: ['lg-tab'], parent: segmented })
    const glisseButton = makeButton({ classes: ['lg-button', 'lg-glass'] })
    const interactiveGlass = makeButton({
      classes: ['lg-glass'],
      attrs: { 'data-interactive': '' },
    })
    const mainNav = makeButton({ classes: ['main-nav'] })
    const navRow = makeButton({
      classes: ['lg-sidebar-menu-button'],
      parent: mainNav,
    })
    const mobileNav = makeButton({ classes: ['mobile-nav'] })
    const mobileTab = makeButton({ classes: ['lg-tab'], parent: mobileNav })
    const tabBar = makeButton({ classes: ['lg-tab-bar'] })
    const tab = makeButton({ classes: ['lg-tab'], parent: tabBar })
    const stepper = makeButton({ classes: ['lg-stepper', 'lg-glass'] })
    const stepperButton = makeButton({ parent: stepper })
    const toolbarGroup = makeButton({ classes: ['lg-toolbar-group', 'lg-glass'] })
    const toolbarButton = makeButton({ parent: toolbarGroup })
    for (const el of [
      disabledBtn, morphBtn, thumb, noJelly, segmentedTab, glisseButton,
      interactiveGlass, navRow, mobileTab, tab, stepperButton, toolbarButton,
    ]) {
      env.root.dispatch('pointerdown', { isPrimary: true, button: 0, pointerId: 5, target: el })
      env.root.dispatch('click', { detail: 0, target: el })
      assert.equal(el.calls.length, 0)
    }

    const heldBtn = makeButton({ rect: { width: 100, height: 36 } })
    env.root.dispatch('pointerdown', { isPrimary: true, button: 0, pointerId: 51, target: heldBtn })
    assert.equal(heldBtn.calls.length, 1)
    env.win.dispatch('pagehide')
    assert.equal(heldBtn.calls[0].cancelled, true)

    env.media.matches = true
    const normalBtn = makeButton({ classes: ['lg-button'] })
    env.root.dispatch('pointerdown', { isPrimary: true, button: 0, pointerId: 6, target: normalBtn })
    env.root.dispatch('click', { detail: 0, target: normalBtn })
    assert.equal(normalBtn.calls.length, 0)
  } finally {
    env.teardown()
  }
})

test('缺失 el.animate 时安全返回，键盘触发可播放回弹', () => {
  const env = createEnv()
  try {
    const noAnimateBtn = makeButton({ hasAnimate: false })
    env.root.dispatch('pointerdown', { isPrimary: true, button: 0, pointerId: 7, target: noAnimateBtn })
    env.win.dispatch('pointerup', { pointerId: 7 })
    assert.equal(noAnimateBtn.calls.length, 0)

    const kbBtn = makeButton({ classes: ['lg-tab'] })
    env.root.dispatch('click', { detail: 0, target: kbBtn })
    assert.equal(kbBtn.calls.length, 1)
    assert.equal(kbBtn.calls[0].options.duration, 240)
    assert.equal(kbBtn.calls[0].frames[2].transform, 'scale(0.988, 1.012)')
  } finally {
    env.teardown()
  }
})

function makeSheetElement(rect = { left: 200, top: 150, width: 600, height: 400 }, { hasAnimate = true } = {}) {
  const calls = []
  const el = {
    calls,
    getBoundingClientRect() {
      return rect
    },
  }
  if (hasAnimate) {
    el.animate = (frames, options) => {
      let resolveFinished
      const finished = new Promise(resolve => { resolveFinished = resolve })
      const anim = {
        frames,
        options,
        finished,
        cancelled: false,
        finish() { resolveFinished() },
        cancel() {
          this.cancelled = true
          resolveFinished()
        },
      }
      calls.push(anim)
      return anim
    }
  }
  return el
}

test('installOriginTracker 记录按钮矩形、空白点击回退 24x24 且清理函数幂等', () => {
  const doc = createEmitter()
  const cleanup1 = installOriginTracker(doc)
  const cleanup2 = installOriginTracker(doc)
  try {
    const btn = {
      closest(sel) {
        return sel.includes('button') ? btn : null
      },
      getBoundingClientRect() {
        return { left: 40, top: 60, width: 120, height: 36 }
      },
    }
    doc.dispatch('pointerdown', { type: 'pointerdown', target: btn, clientX: 80, clientY: 70 })
    const r1 = getLastOriginRect(2000)
    assert.deepEqual(r1, { left: 40, top: 60, width: 120, height: 36, right: 160, bottom: 96 })
    // 返回克隆值，外部修改不得污染内部状态
    r1.left = 999
    assert.equal(getLastOriginRect(2000).left, 40)

    // 大容器（宽 > 340 或高 > 120）在 pointerdown 时回退为鼠标真实坐标 24x24 锚点
    const largeCard = {
      closest(sel) {
        return sel.includes('.kb-card') ? largeCard : null
      },
      getBoundingClientRect() {
        return { left: 100, top: 80, width: 520, height: 180 }
      },
    }
    doc.dispatch('pointerdown', { type: 'pointerdown', target: largeCard, clientX: 460, clientY: 140 })
    assert.deepEqual(getLastOriginRect(2500), { left: 448, top: 128, width: 24, height: 24, right: 472, bottom: 152 })

    // 空白区域右键/左键回退为 24x24
    doc.dispatch('pointerdown', { type: 'pointerdown', target: { closest: () => null }, clientX: 300, clientY: 200 })
    assert.deepEqual(getLastOriginRect(2500), { left: 288, top: 188, width: 24, height: 24, right: 312, bottom: 212 })

    // 键盘 Enter / Space 也记录触发源
    doc.dispatch('keydown', { type: 'keydown', key: 'Enter', target: btn })
    assert.equal(getLastOriginRect(2000).left, 40)

    // 幂等清理 + 引用计数
    cleanup1()
    cleanup1() // 重复调用不应再次减计数
    doc.dispatch('pointerdown', { type: 'pointerdown', target: { closest: () => null }, clientX: 500, clientY: 400 })
    assert.equal(getLastOriginRect(2000).left, 488)

    cleanup2() // 引用计数归零后停止监听
    doc.dispatch('pointerdown', { type: 'pointerdown', target: { closest: () => null }, clientX: 100, clientY: 100 })
    assert.equal(getLastOriginRect(2000).left, 488)

    // 过期后返回 null
    assert.equal(getLastOriginRect(-1), null)
    assert.deepEqual(getElementOriginRect(btn), { left: 40, top: 60, width: 120, height: 36, right: 160, bottom: 96 })
    assert.equal(getElementOriginRect(null), null)
  } finally {
    cleanup1()
    cleanup2()
  }
})

test('animateClothOpen/Close 支持 cloth、popover、drawer-right 模式与背景同步', async () => {
  const origMatchMedia = globalThis.matchMedia
  globalThis.matchMedia = () => ({ matches: false })
  try {
    const card = makeSheetElement({ left: 200, top: 100, width: 600, height: 400 })
    const backdrop = makeSheetElement({ left: 0, top: 0, width: 1000, height: 700 })
    const originRect = { left: 100, top: 80, width: 120, height: 40 }

    const openPromise = animateClothOpen(card, { mode: 'cloth', originRect, backdropEl: backdrop })
    assert.equal(card.calls.length, 1)
    assert.equal(card.calls[0].options.id, 'fp-sheet-open')
    assert.equal(card.calls[0].options.duration, 220)
    assert.equal(card.calls[0].options.easing, 'cubic-bezier(.22, 1, .36, 1)')
    assert.equal(card.calls[0].frames.length, 2)
    assert.equal(card.calls[0].frames[0].opacity, 0)
    assert.equal(card.calls[0].frames[0].borderRadius, undefined)
    assert.equal(card.calls[0].frames[0].transform, 'translate3d(0, 10px, 0) scale(0.975, 0.965)')
    assert.equal(card.calls[0].frames.at(-1).transform, 'none')
    assert.equal(backdrop.calls.length, 1)
    assert.equal(backdrop.calls[0].options.id, 'fp-backdrop-open')
    assert.equal(backdrop.calls[0].options.duration, 160)
    card.calls[0].finish()
    backdrop.calls[0].finish()
    await openPromise

    const closePromise = animateClothClose(card, { mode: 'cloth', originRect, backdropEl: backdrop, fill: 'forwards' })
    assert.equal(card.calls.length, 2)
    assert.equal(card.calls[1].options.id, 'fp-sheet-close')
    assert.equal(card.calls[1].options.duration, 170)
    assert.equal(card.calls[1].options.easing, 'cubic-bezier(.4, 0, 1, 1)')
    assert.equal(card.calls[1].options.fill, 'forwards')
    assert.equal(card.calls[1].frames.length, 2)
    assert.equal(card.calls[1].frames[0].transform, 'none')
    assert.equal(card.calls[1].frames.at(-1).opacity, 0)
    assert.equal(backdrop.calls.length, 2)
    assert.equal(backdrop.calls[1].options.id, 'fp-backdrop-close')
    assert.equal(backdrop.calls[1].options.duration, 160)
    card.calls[1].finish()
    backdrop.calls[1].finish()
    await closePromise

    // popover 模式
    const pop = makeSheetElement({ left: 200, top: 200, width: 220, height: 180 })
    const popOpen = animateClothOpen(pop, { mode: 'popover', originRect })
    assert.equal(pop.calls[0].options.duration, 180)
    assert.equal(pop.calls[0].options.easing, 'cubic-bezier(.22, 1, .36, 1)')
    assert.equal(pop.calls[0].frames.length, 2)
    assert.equal(pop.calls[0].frames[0].transform, 'translate3d(0, 6px, 0) scale(0.97, 0.95)')
    pop.calls[0].finish()
    await popOpen
    const popClose = animateClothClose(pop, { mode: 'popover', originRect })
    assert.equal(pop.calls[1].options.duration, 150)
    assert.equal(pop.calls[1].options.easing, 'cubic-bezier(.4, 0, 1, 1)')
    assert.equal(pop.calls[1].frames.at(-1).transform, 'translate3d(0, 4px, 0) scale(0.985, 0.975)')
    pop.calls[1].finish()
    await popClose

    // drawer-right 模式
    const drawer = makeSheetElement({ left: 600, top: 0, width: 400, height: 700 })
    const drawerOpen = animateClothOpen(drawer, { mode: 'drawer-right' })
    assert.equal(drawer.calls[0].options.duration, 200)
    assert.equal(drawer.calls[0].frames.length, 2)
    assert.equal(drawer.calls[0].frames[0].transform, 'translateX(18px)')
    drawer.calls[0].finish()
    await drawerOpen
    const drawerClose = animateClothClose(drawer, { mode: 'drawer-right' })
    assert.equal(drawer.calls[1].options.duration, 170)
    drawer.calls[1].finish()
    await drawerClose

    const blurBackdrop = makeSheetElement({ left: 0, top: 0, width: 1000, height: 700 })
    const origGetComputedStyle = globalThis.getComputedStyle
    globalThis.getComputedStyle = () => ({ backdropFilter: 'blur(18px)' })
    try {
      const blurOpen = animateClothOpen(card, { mode: 'cloth', backdropEl: blurBackdrop })
      assert.equal(blurBackdrop.calls.length, 0)
      card.calls.at(-1).finish()
      await blurOpen
    } finally {
      globalThis.getComputedStyle = origGetComputedStyle
    }
  } finally {
    globalThis.matchMedia = origMatchMedia
  }
})

test('快速重开会取消旧动画，reduced-motion 与缺失 animate 直接 resolve', async () => {
  const origMatchMedia = globalThis.matchMedia
  globalThis.matchMedia = () => ({ matches: false })
  try {
    const card = makeSheetElement()
    const first = animateClothOpen(card, { mode: 'cloth' })
    const second = animateClothClose(card, { mode: 'cloth' })
    assert.equal(card.calls.length, 2)
    assert.equal(card.calls[0].cancelled, true)
    card.calls[1].finish()
    await Promise.all([first, second])

    // 无 WAAPI
    const noAnim = makeSheetElement(undefined, { hasAnimate: false })
    await animateClothOpen(noAnim, { mode: 'cloth' })
    await animateClothClose(noAnim, { mode: 'cloth' })

    // prefers-reduced-motion: reduce
    globalThis.matchMedia = () => ({ matches: true })
    const reducedCard = makeSheetElement()
    await animateClothOpen(reducedCard, { mode: 'cloth' })
    await animateClothClose(reducedCard, { mode: 'cloth' })
    assert.equal(reducedCard.calls.length, 0)
  } finally {
    globalThis.matchMedia = origMatchMedia
  }
})

test('WAAPI 开窗尾段保持单调收敛，最终回到单位变换', async () => {
  const origMatchMedia = globalThis.matchMedia
  globalThis.matchMedia = () => ({ matches: false })
  const scales = frames => frames.map(frame => {
    if (frame.transform === 'none') return [1, 1]
    const match = /scale\(([^,]+),\s*([^)]+)\)/.exec(frame.transform)
    return match ? [Number(match[1]), Number(match[2])] : [1, 1]
  })
  const assertLightweightFrames = frames => {
    const allowed = new Set(['transform', 'opacity', 'offset', 'easing'])
    for (const frame of frames) {
      assert.ok(Object.keys(frame).every(key => allowed.has(key)))
      assert.doesNotMatch(String(frame.transform || ''), /perspective|rotate|skew/i)
      assert.equal(frame.clipPath, undefined)
      assert.equal(frame.borderRadius, undefined)
    }
  }
  try {
    const originRect = { left: 100, top: 80, width: 120, height: 40 }
    const cloth = makeSheetElement({ left: 200, top: 100, width: 600, height: 400 })
    const clothOpen = animateClothOpen(cloth, { mode: 'cloth', originRect })
    assertLightweightFrames(cloth.calls[0].frames)
    const clothScales = scales(cloth.calls[0].frames)
    for (let index = 1; index < clothScales.length; index += 1) {
      assert.ok(clothScales[index][0] >= clothScales[index - 1][0])
      assert.ok(clothScales[index][1] >= clothScales[index - 1][1])
    }
    assert.equal(cloth.calls[0].frames.at(-1).transform, 'none')
    cloth.calls[0].finish()
    await clothOpen

    const popover = makeSheetElement({ left: 200, top: 200, width: 220, height: 180 })
    const popoverOpen = animateClothOpen(popover, { mode: 'popover', originRect })
    assertLightweightFrames(popover.calls[0].frames)
    const popoverScales = scales(popover.calls[0].frames)
    for (let index = 1; index < popoverScales.length; index += 1) {
      assert.ok(popoverScales[index][0] >= popoverScales[index - 1][0])
      assert.ok(popoverScales[index][1] >= popoverScales[index - 1][1])
    }
    assert.equal(popover.calls[0].frames.at(-1).transform, 'none')
    popover.calls[0].finish()
    await popoverOpen

    const drawer = makeSheetElement({ left: 600, top: 0, width: 400, height: 700 })
    const drawerOpen = animateClothOpen(drawer, { mode: 'drawer-right' })
    assertLightweightFrames(drawer.calls[0].frames)
    assert.equal(drawer.calls[0].frames.length, 2)
    assert.equal(drawer.calls[0].frames[0].transform, 'translateX(18px)')
    assert.equal(drawer.calls[0].frames.at(-1).transform, 'none')
    drawer.calls[0].finish()
    await drawerOpen
  } finally {
    globalThis.matchMedia = origMatchMedia
  }
})

function createMiniHookRuntime() {
  const states = []
  const refs = []
  let layoutEffects = []
  let effects = []
  let stateIdx = 0
  let refIdx = 0
  let layoutIdx = 0
  let effectIdx = 0

  const React = {
    createElement(type, props, ...children) {
      return { type, props: { ...(props || {}), children } }
    },
    useState(init) {
      const i = stateIdx++
      if (!(i in states)) states[i] = typeof init === 'function' ? init() : init
      const setState = next => {
        states[i] = typeof next === 'function' ? next(states[i]) : next
      }
      return [states[i], setState]
    },
    useRef(init) {
      const i = refIdx++
      if (!(i in refs)) refs[i] = { current: init }
      return refs[i]
    },
    useLayoutEffect(fn, deps) {
      const i = layoutIdx++
      layoutEffects[i] = { fn, deps }
    },
    useEffect(fn, deps) {
      const i = effectIdx++
      effects[i] = { fn, deps }
    },
  }

  function render(Comp, props) {
    stateIdx = 0
    refIdx = 0
    layoutIdx = 0
    effectIdx = 0
    layoutEffects = []
    effects = []
    const el = Comp(props)
    return el
  }

  function flushLayout() {
    for (const item of layoutEffects) {
      if (item && typeof item.fn === 'function') item.fn()
    }
  }

  return { React, render, flushLayout }
}

test('wrapAnimatedModal 兼容无 forwardRef/useId 的精简 React 且同步触发开/关动画 id', async () => {
  const origDocument = globalThis.document
  const origMatchMedia = globalThis.matchMedia
  globalThis.matchMedia = () => ({ matches: false })

  const card = makeSheetElement({ left: 200, top: 120, width: 600, height: 420 })
  card.closest = () => null
  card.querySelector = () => null
  const scrim = makeSheetElement({ left: 0, top: 0, width: 1000, height: 700 })
  card.previousElementSibling = {
    ...scrim,
    matches(sel) { return sel.includes('.lg-dialog-scrim') },
  }

  let latestMarker = ''
  const doc = createEmitter()
  doc.querySelector = sel => {
    if (!latestMarker || !sel.includes(latestMarker)) return null
    return {
      open: true,
      querySelectorAll() { return [card] },
      querySelector() { return card.previousElementSibling },
    }
  }
  globalThis.document = doc
  const cleanupOrigin = installOriginTracker(doc)

  try {
    doc.dispatch('pointerdown', {
      type: 'pointerdown',
      target: { closest: () => null },
      clientX: 120,
      clientY: 90,
    })

    const BaseModal = Object.assign(function BaseModal() { return null }, { displayTag: 'glisse-modal' })
    const runtime = createMiniHookRuntime()
    // 故意不包含 forwardRef 和 useId
    const Wrapped = wrapAnimatedModal(runtime.React, BaseModal)
    assert.notEqual(Wrapped, BaseModal)
    assert.equal(Wrapped.displayTag, 'glisse-modal')

    // 首次挂载即为 open: true，应生成 fp-m-* 类名并同步触发 fp-sheet-open
    const openEl = runtime.render(Wrapped, { open: true, className: 'unified-settings-dialog' })
    const match = openEl.props.className.match(/\bfp-m-\d+\b/)
    assert.ok(match, `expected fp-m-<n> marker class, got: ${openEl.props.className}`)
    latestMarker = match[0]
    assert.equal(openEl.props.open, true)
    assert.equal('ref' in openEl.props, false)

    runtime.flushLayout()
    assert.equal(card.calls.length, 1)
    assert.equal(card.calls[0].options.id, 'fp-sheet-open')
    assert.equal(card.previousElementSibling.calls.length, 1)
    assert.equal(card.previousElementSibling.calls[0].options.id, 'fp-backdrop-open')
    card.calls[0].finish()
    card.previousElementSibling.calls[0].finish()

    // 关闭时应先播放 fp-sheet-close 且保持 BaseModal open: true
    const closingEl = runtime.render(Wrapped, { open: false, className: 'unified-settings-dialog' })
    assert.equal(closingEl.props.open, true)
    runtime.flushLayout()
    assert.equal(card.calls.length, 2)
    assert.equal(card.calls[1].options.id, 'fp-sheet-close')
    assert.equal(card.previousElementSibling.calls.length, 2)
    assert.equal(card.previousElementSibling.calls[1].options.id, 'fp-backdrop-close')

    card.calls[1].finish()
    card.previousElementSibling.calls[1].finish()
    await new Promise(resolve => setImmediate(resolve))

    const closedEl = runtime.render(Wrapped, { open: false, className: 'unified-settings-dialog' })
    assert.equal(closedEl.props.open, false)
  } finally {
    cleanupOrigin()
    globalThis.document = origDocument
    globalThis.matchMedia = origMatchMedia
  }
})

function makeFunnelDom({ inDialog = false, backgroundColor = 'rgba(255, 255, 255, 0.8)' } = {}) {
  const created = []
  function createEl(tag) {
    const classSet = new Set()
    const attrs = new Map()
    const props = new Map()
    const children = []
    const el = {
      tagName: tag.toUpperCase(),
      isConnected: true,
      parentNode: null,
      children,
      dataset: {},
      style: {
        clipPath: '',
        transform: '',
        opacity: '',
        backgroundColor: '',
        width: '',
        height: '',
        willChange: '',
        getPropertyValue(k) { return props.get(k) || '' },
        getPropertyPriority() { return '' },
        setProperty(k, v) { props.set(k, String(v)) },
        removeProperty(k) { props.delete(k) },
      },
      classList: {
        add(...cs) { cs.forEach(c => classSet.add(c)) },
        remove(...cs) { cs.forEach(c => classSet.delete(c)) },
        contains(c) { return classSet.has(c) },
      },
      get className() { return [...classSet].join(' ') },
      set className(v) {
        classSet.clear()
        String(v || '').split(/\s+/).filter(Boolean).forEach(c => classSet.add(c))
      },
      setAttribute(k, v) { attrs.set(k, String(v)) },
      getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null },
      removeAttribute(k) { attrs.delete(k) },
      append(...nodes) {
        for (const n of nodes) {
          n.parentNode = el
          children.push(n)
        }
      },
      remove() {
        if (!el.parentNode) return
        const idx = el.parentNode.children.indexOf(el)
        if (idx >= 0) el.parentNode.children.splice(idx, 1)
        el.parentNode = null
      },
      querySelectorAll(sel) {
        if (sel === '*') {
          const all = []
          const walk = node => {
            for (const c of node.children || []) {
              all.push(c)
              walk(c)
            }
          }
          walk(el)
          return all
        }
        return []
      },
      cloneNode() {
        const clone = createEl(tag)
        clone.className = el.className
        for (const [k, v] of attrs.entries()) clone.setAttribute(k, v)
        for (const child of el.children) clone.append(child.cloneNode(true))
        return clone
      },
    }
    created.push(el)
    return el
  }

  const body = createEl('body')
  const dialog = inDialog ? createEl('dialog') : null
  const card = createEl('div')
  card.className = inDialog ? 'lg-modal-card' : 'ma-side-chat-panel'
  card.setAttribute('data-rim', 'true')
  card.setAttribute('id', 'orig-card')
  card.setAttribute('name', 'orig-name')
  card.setAttribute('tabindex', '0')
  card.getBoundingClientRect = () => ({ left: 200, top: 100, width: 520, height: 380, right: 720, bottom: 480 })
  card.closest = sel => (inDialog && sel === 'dialog' ? dialog : null)

  const inputChild = createEl('input')
  inputChild.setAttribute('id', 'inner-id')
  inputChild.setAttribute('name', 'inner-name')
  inputChild.setAttribute('tabindex', '2')
  card.append(inputChild)

  if (dialog) dialog.append(card)
  else body.append(card)

  const scrim = createEl('div')
  scrim.className = inDialog ? 'lg-dialog-scrim' : 'custom-backdrop'
  scrim.matches = sel => inDialog && sel.includes('.lg-dialog-scrim')

  let rafSeq = 0
  const rafQueue = new Map()
  const origDoc = globalThis.document
  const origRaf = globalThis.requestAnimationFrame
  const origCancelRaf = globalThis.cancelAnimationFrame
  const origGetCS = globalThis.getComputedStyle
  const origMatchMedia = globalThis.matchMedia

  let now = 1000
  const origPerf = globalThis.performance
  globalThis.performance = { now: () => now }
  globalThis.document = { body, createElement: createEl }
  globalThis.getComputedStyle = () => ({ backgroundColor })
  globalThis.matchMedia = () => ({ matches: false })
  globalThis.requestAnimationFrame = cb => {
    const id = ++rafSeq
    rafQueue.set(id, cb)
    return id
  }
  globalThis.cancelAnimationFrame = id => { rafQueue.delete(id) }

  function step(deltaMs) {
    now += deltaMs
    const pending = [...rafQueue.entries()]
    rafQueue.clear()
    for (const [, cb] of pending) cb(now)
  }

  return {
    body,
    dialog,
    card,
    scrim,
    step,
    teardown() {
      globalThis.document = origDoc
      globalThis.requestAnimationFrame = origRaf
      globalThis.cancelAnimationFrame = origCancelRaf
      globalThis.getComputedStyle = origGetCS
      globalThis.matchMedia = origMatchMedia
      globalThis.performance = origPerf
    },
  }
}

test('funnel 引擎生成 16 段 polygon、剥离克隆属性、并在结束后清理浮层', async () => {
  const dom = makeFunnelDom({ inDialog: true })
  try {
    const originRect = { left: 40, top: 680, width: 96, height: 34 }
    const progressValues = []
    const promise = animateClothOpen(dom.card, {
      mode: 'cloth',
      originRect,
      backdropEl: dom.scrim,
      useFunnel: true,
      onProgress: v => progressValues.push(v),
    })

    const overlay = dom.dialog.children.find(c => c.classList.contains('fp-reveal-sheet'))
    assert.ok(overlay, 'expected .fp-reveal-sheet mounted inside <dialog>')
    assert.equal(overlay.classList.contains('fp-reveal-sheet-fixed'), false)
    assert.equal(overlay.inert, true)
    assert.equal(overlay.getAttribute('aria-hidden'), 'true')

    const surface = overlay.children[0]
    assert.equal(surface.className, 'fp-reveal-surface')
    assert.match(surface.style.clipPath, /^polygon\(/)
    // 17 points left + 17 points right = 34 vertices
    const vertices = surface.style.clipPath.slice('polygon('.length, -1).split(',')
    assert.equal(vertices.length, 34)

    const copy = surface.children[0]
    assert.equal(copy.classList.contains('fp-reveal-copy'), true)
    assert.equal(copy.getAttribute('data-rim'), null)
    assert.equal(copy.getAttribute('id'), null)
    assert.equal(copy.getAttribute('name'), null)
    assert.equal(copy.getAttribute('tabindex'), null)
    assert.equal(copy.children[0].getAttribute('id'), null)
    assert.equal(copy.children[0].getAttribute('name'), null)
    assert.equal(copy.children[0].getAttribute('tabindex'), null)
    assert.equal(copy.style.width, '520px')
    assert.equal(copy.style.height, '380px')

    // 推进到中段应有 clip-path 与 copy transform
    dom.step(200)
    assert.match(surface.style.clipPath, /^polygon\(/)
    assert.match(copy.style.transform, /^translate3d\(/)
    assert.ok(Number(dom.scrim.style.getPropertyValue('--fp-reveal-scrim')) > 0)

    // 推进到完成应移除 .fp-reveal-sheet 并还原临时变量
    dom.step(400)
    await promise
    assert.equal(dom.dialog.children.some(c => c.classList.contains('fp-reveal-sheet')), false)
    assert.equal(progressValues.at(-1), 1)
  } finally {
    dom.teardown()
  }
})

test('非 dialog 浮窗挂载到 body 并使用 fixed 定位及透明背景回退', async () => {
  const dom = makeFunnelDom({ inDialog: false, backgroundColor: 'rgba(0, 0, 0, 0)' })
  try {
    const promise = animateClothOpen(dom.card, {
      mode: 'cloth',
      backdropEl: dom.scrim,
      useFunnel: true,
    })
    const overlay = dom.body.children.find(c => c.classList.contains('fp-reveal-sheet'))
    assert.ok(overlay, 'expected .fp-reveal-sheet mounted on document.body')
    assert.equal(overlay.classList.contains('fp-reveal-sheet-fixed'), true)
    assert.equal(overlay.children[0].style.backgroundColor, 'rgba(246, 250, 255, 0.92)')

    dom.step(280)
    assert.ok(Number(dom.scrim.style.opacity) > 0)

    dom.step(320)
    await promise
    assert.equal(dom.body.children.some(c => c.classList.contains('fp-reveal-sheet')), false)
  } finally {
    dom.teardown()
  }
})

test('funnel 支持展开中途平滑折返收回，且 reduced-motion 直接跳过', async () => {
  const dom = makeFunnelDom({ inDialog: true })
  try {
    let lastOpenProgress = 0
    const openPromise = animateClothOpen(dom.card, {
      mode: 'cloth',
      originRect: { left: 100, top: 650, width: 80, height: 32 },
      useFunnel: true,
      onProgress: v => { lastOpenProgress = v },
    })
    dom.step(280) // 约 50%
    assert.ok(lastOpenProgress > 0.4 && lastOpenProgress < 0.6)

    const closeProgress = []
    const closePromise = animateClothClose(dom.card, {
      mode: 'cloth',
      originRect: { left: 100, top: 650, width: 80, height: 32 },
      useFunnel: true,
      onProgress: v => closeProgress.push(v),
    })
    // 起始 progress 必须接续展开进度，不得跳回 1
    assert.equal(closeProgress[0], lastOpenProgress)
    dom.step(300)
    await Promise.all([openPromise, closePromise])
    assert.equal(closeProgress.at(-1), 0)
    assert.equal(dom.dialog.children.some(c => c.classList.contains('fp-reveal-sheet')), false)

    // reduced-motion 直接 resolve 且不创建浮层
    globalThis.matchMedia = () => ({ matches: true })
    await animateClothOpen(dom.card, { mode: 'cloth' })
    assert.equal(dom.dialog.children.some(c => c.classList.contains('fp-reveal-sheet')), false)
  } finally {
    dom.teardown()
  }
})

test('funnel 收尾先单调归位再淡出，不再越过目标后反向抖动', async () => {
  const dom = makeFunnelDom({ inDialog: true })
  try {
    const promise = animateClothOpen(dom.card, {
      mode: 'cloth',
      originRect: { left: 40, top: 680, width: 96, height: 34 },
      useFunnel: true,
    })
    const overlay = dom.dialog.children.find(c => c.classList.contains('fp-reveal-sheet'))
    const surface = overlay.children[0]
    const scaleX = () => {
      const value = dom.card.style.getPropertyValue('--fp-reveal-transform')
      if (value === 'none') return 1
      return Number(/scale\(([^,]+),/.exec(value)?.[1])
    }

    dom.step(308)
    const earlyScale = scaleX()
    dom.step(56)
    const settlingScale = scaleX()
    assert.ok(earlyScale > settlingScale && settlingScale > 1)

    dom.step(28)
    assert.equal(dom.card.style.getPropertyValue('--fp-reveal-transform'), 'none')
    assert.equal(surface.style.clipPath, 'none')
    const opacityAtHandoff = Number(overlay.style.opacity)
    assert.equal(opacityAtHandoff, 1)

    dom.step(28)
    assert.equal(dom.card.style.getPropertyValue('--fp-reveal-transform'), 'none')
    const opacityAfterHandoff = Number(overlay.style.opacity)
    assert.ok(opacityAfterHandoff > 0 && opacityAfterHandoff < opacityAtHandoff)

    dom.step(140)
    await promise
  } finally {
    dom.teardown()
  }
})

function makeDisclosure({
  open = false,
  classes = [],
  attrs = {},
  bodyClasses = [],
  summaryHeight = 40,
  openHeight = 200,
  borderTopWidth = 1,
  borderBottomWidth = 1,
} = {}) {
  const makeAnimHost = () => {
    const calls = []
    return {
      calls,
      animate(frames, options) {
        let resolveFinished
        const finished = new Promise(resolve => { resolveFinished = resolve })
        const anim = {
          frames,
          options,
          finished,
          cancelled: false,
          finish() { resolveFinished() },
          cancel() {
            this.cancelled = true
            resolveFinished()
          },
        }
        calls.push(anim)
        return anim
      },
    }
  }

  const classSet = new Set(classes)
  const detailsAnim = makeAnimHost()
  const bodyAnim = makeAnimHost()
  const details = {
    tagName: 'DETAILS',
    open,
    style: { overflow: 'visible' },
    calls: detailsAnim.calls,
    animate: detailsAnim.animate,
    classList: { contains: c => classSet.has(c) },
    hasAttribute: name => Object.prototype.hasOwnProperty.call(attrs, name),
    getBoundingClientRect() {
      return { height: details.open ? openHeight : summaryHeight + borderTopWidth + borderBottomWidth }
    },
    matches(sel) {
      return sel.split(',').map(s => s.trim()).some(part => {
        if (part.startsWith('.')) return classSet.has(part.slice(1))
        if (part.startsWith('[') && part.endsWith(']')) {
          return Object.prototype.hasOwnProperty.call(attrs, part.slice(1, -1))
        }
        return false
      })
    },
    _borderTopWidth: `${borderTopWidth}px`,
    _borderBottomWidth: `${borderBottomWidth}px`,
  }

  const summary = {
    tagName: 'SUMMARY',
    parentElement: details,
    offsetHeight: summaryHeight,
    getBoundingClientRect: () => ({ height: summaryHeight }),
    closest: sel => (sel === 'summary' ? summary : null),
    contains: node => node === summary || node === innerBtn,
  }

  const innerBtn = {
    tagName: 'BUTTON',
    parentElement: summary,
    closest: sel => {
      if (sel === 'summary') return summary
      if (sel.includes('button')) return innerBtn
      return null
    },
  }

  const bodyClassSet = new Set(bodyClasses)
  const body = {
    tagName: 'DIV',
    parentElement: details,
    style: { transformOrigin: '' },
    calls: bodyAnim.calls,
    animate: bodyAnim.animate,
    classList: { contains: c => bodyClassSet.has(c) },
    matches: sel => sel.split(',').map(s => s.trim()).some(part => part.startsWith('.') && bodyClassSet.has(part.slice(1))),
  }

  details.children = [summary, body]
  return { details, summary, innerBtn, body }
}

test('installDisclosureMotion 果冻展开/收起、快速反转与清理幂等', async () => {
  const doc = createEmitter()
  const origMatchMedia = globalThis.matchMedia
  const origRaf = globalThis.requestAnimationFrame
  const origGetCS = globalThis.getComputedStyle
  globalThis.matchMedia = () => ({ matches: false })
  globalThis.requestAnimationFrame = cb => setTimeout(cb, 0)
  globalThis.getComputedStyle = el => ({
    borderTopWidth: el._borderTopWidth || '0px',
    borderBottomWidth: el._borderBottomWidth || '0px',
  })

  const cleanup1 = installDisclosureMotion(doc)
  const cleanup2 = installDisclosureMotion(doc)
  try {
    const { details, summary, body } = makeDisclosure({ open: false, summaryHeight: 40, openHeight: 200 })

    // 展开
    let prevented = false
    doc.dispatch('click', {
      target: summary,
      defaultPrevented: false,
      preventDefault() { prevented = true },
    })
    assert.equal(prevented, true)
    assert.equal(details.open, true)
    assert.equal(details.style.overflow, 'hidden')
    assert.equal(details.calls.length, 1)
    assert.equal(details.calls[0].options.id, 'fp-disclosure-open')
    assert.equal(details.calls[0].options.duration, 440)
    assert.equal(details.calls[0].frames[0].height, '42px')
    assert.equal(details.calls[0].frames[1].height, '203.6px')
    assert.equal(details.calls[0].frames[2].height, '199.2px')
    assert.equal(details.calls[0].frames[3].height, '200px')
    assert.equal(body.style.transformOrigin, 'top center')
    assert.equal(body.calls.length, 1)
    assert.equal(body.calls[0].options.id, 'fp-disclosure-open')
    assert.equal(body.calls[0].frames[0].opacity, 0)
    assert.equal(body.calls[0].frames[1].transform, 'translate3d(0, 2px, 0) scale(1.012, 1.028)')

    details.calls[0].finish()
    body.calls[0].finish()
    await new Promise(resolve => setImmediate(resolve))
    assert.equal(details.style.overflow, 'visible')
    assert.equal(body.style.transformOrigin, '')

    // 收起
    prevented = false
    doc.dispatch('click', {
      target: summary,
      defaultPrevented: false,
      preventDefault() { prevented = true },
    })
    assert.equal(prevented, true)
    assert.equal(details.open, true)
    assert.equal(details.calls.length, 2)
    assert.equal(details.calls[1].options.id, 'fp-disclosure-close')
    assert.equal(details.calls[1].options.duration, 270)
    assert.equal(details.calls[1].frames[1].height, '201.6px')
    assert.equal(details.calls[1].frames[2].height, '42px')
    assert.equal(body.calls[1].options.id, 'fp-disclosure-close')

    details.calls[1].finish()
    body.calls[1].finish()
    await new Promise(resolve => setImmediate(resolve))
    assert.equal(details.open, false)
    assert.equal(details.style.overflow, 'visible')

    // 快速连点展开中途平滑反转
    doc.dispatch('click', { target: summary, defaultPrevented: false, preventDefault() {} })
    assert.equal(details.calls.length, 3)
    doc.dispatch('click', { target: summary, defaultPrevented: false, preventDefault() {} })
    assert.equal(details.calls[2].cancelled, true)
    assert.equal(details.calls.length, 4)
    assert.equal(details.calls[3].options.id, 'fp-disclosure-close')
    details.calls[3].finish()
    body.calls[3].finish()
    await new Promise(resolve => setImmediate(resolve))
    assert.equal(details.open, false)

    // 引用计数幂等清理
    cleanup1()
    cleanup1()
    doc.dispatch('click', { target: summary, defaultPrevented: false, preventDefault() {} })
    assert.equal(details.calls.length, 5)
    details.calls[4].finish()
    body.calls[4].finish()
    await new Promise(resolve => setImmediate(resolve))

    cleanup2()
    doc.dispatch('click', { target: summary, defaultPrevented: false, preventDefault() {} })
    assert.equal(details.calls.length, 5)
  } finally {
    cleanup1()
    cleanup2()
    globalThis.matchMedia = origMatchMedia
    globalThis.requestAnimationFrame = origRaf
    globalThis.getComputedStyle = origGetCS
  }
})

test('installDisclosureMotion 排除菜单型 details、嵌套按钮、defaultPrevented 与 reduced-motion', () => {
  const doc = createEmitter()
  const origMatchMedia = globalThis.matchMedia
  const origRaf = globalThis.requestAnimationFrame
  const origGetCS = globalThis.getComputedStyle
  const media = { matches: false }
  globalThis.matchMedia = () => media
  globalThis.requestAnimationFrame = cb => setTimeout(cb, 0)
  globalThis.getComputedStyle = () => ({ borderTopWidth: '0px', borderBottomWidth: '0px' })

  const cleanup = installDisclosureMotion(doc)
  try {
    const excludedCases = [
      makeDisclosure({ classes: ['ma-roster-more'] }),
      makeDisclosure({ classes: ['ma-head-more'] }),
      makeDisclosure({ classes: ['ma-list-actions'] }),
      makeDisclosure({ classes: ['gt-worktree-more'] }),
      makeDisclosure({ attrs: { 'data-no-disclosure-motion': '' } }),
      makeDisclosure({ bodyClasses: ['ma-head-more-menu'] }),
      makeDisclosure({ bodyClasses: ['ma-agent-actions'] }),
    ]
    for (const { details, summary } of excludedCases) {
      let prevented = false
      doc.dispatch('click', {
        target: summary,
        defaultPrevented: false,
        preventDefault() { prevented = true },
      })
      assert.equal(prevented, false)
      assert.equal(details.calls.length, 0)
    }

    // 嵌套按钮 & defaultPrevented
    const normal = makeDisclosure()
    let prevented = false
    doc.dispatch('click', {
      target: normal.innerBtn,
      defaultPrevented: false,
      preventDefault() { prevented = true },
    })
    assert.equal(prevented, false)
    assert.equal(normal.details.calls.length, 0)

    doc.dispatch('click', {
      target: normal.summary,
      defaultPrevented: true,
      preventDefault() { prevented = true },
    })
    assert.equal(normal.details.calls.length, 0)

    // prefers-reduced-motion: reduce
    media.matches = true
    doc.dispatch('click', {
      target: normal.summary,
      defaultPrevented: false,
      preventDefault() { prevented = true },
    })
    assert.equal(prevented, false)
    assert.equal(normal.details.calls.length, 0)
  } finally {
    cleanup()
    globalThis.matchMedia = origMatchMedia
    globalThis.requestAnimationFrame = origRaf
    globalThis.getComputedStyle = origGetCS
  }
})

test('installDisclosureMotion 懒挂载 details 会等待 rAF 子节点渲染后再播放展开动画', async () => {
  const doc = createEmitter()
  const origMatchMedia = globalThis.matchMedia
  const origRaf = globalThis.requestAnimationFrame
  const origCancelRaf = globalThis.cancelAnimationFrame
  const origGetCS = globalThis.getComputedStyle
  globalThis.matchMedia = () => ({ matches: false })
  globalThis.getComputedStyle = () => ({ borderTopWidth: '0px', borderBottomWidth: '0px' })

  const rafQueue = []
  let rafSeq = 0
  globalThis.requestAnimationFrame = cb => {
    const id = ++rafSeq
    rafQueue.push({ id, cb })
    return id
  }
  globalThis.cancelAnimationFrame = id => {
    const idx = rafQueue.findIndex(item => item.id === id)
    if (idx >= 0) rafQueue.splice(idx, 1)
  }

  const cleanup = installDisclosureMotion(doc)
  try {
    const { details, summary, body } = makeDisclosure({ open: false, summaryHeight: 40, openHeight: 220 })
    let mounted = false
    details.children = [summary]
    details.getBoundingClientRect = () => ({ height: mounted ? 220 : 40 })

    let prevented = false
    doc.dispatch('click', {
      target: summary,
      defaultPrevented: false,
      preventDefault() { prevented = true },
    })
    assert.equal(prevented, true)
    assert.equal(details.open, true)
    // 同步测量高度未增长，暂未启动动画，但已预约 rAF
    assert.equal(details.calls.length, 0)
    assert.equal(rafQueue.length, 1)

    // 模拟 React onToggle 异步挂载子节点
    mounted = true
    details.children = [summary, body]
    const frame = rafQueue.shift()
    frame.cb(16)

    assert.equal(details.calls.length, 1)
    assert.equal(details.calls[0].options.id, 'fp-disclosure-open')
    assert.equal(details.calls[0].options.duration, 440)
    assert.equal(details.calls[0].frames[0].height, '40px')
    assert.equal(details.calls[0].frames[1].height, '223.96px')
    assert.equal(body.calls.length, 1)
    assert.equal(body.calls[0].options.id, 'fp-disclosure-open')

    details.calls[0].finish()
    body.calls[0].finish()
    await new Promise(resolve => setImmediate(resolve))
    assert.equal(details.style.overflow, 'visible')
  } finally {
    cleanup()
    globalThis.matchMedia = origMatchMedia
    globalThis.requestAnimationFrame = origRaf
    globalThis.cancelAnimationFrame = origCancelRaf
    globalThis.getComputedStyle = origGetCS
  }
})

function makeCollapseElement(height = 180, { hasAnimate = true } = {}) {
  const calls = []
  const el = {
    calls,
    scrollHeight: height,
    offsetHeight: height,
    style: { overflow: 'visible', transformOrigin: '', pointerEvents: 'auto' },
    getBoundingClientRect() {
      return { height }
    },
  }
  if (hasAnimate) {
    el.animate = (frames, options) => {
      let resolveFinished
      const finished = new Promise(resolve => { resolveFinished = resolve })
      const anim = {
        frames,
        options,
        finished,
        cancelled: false,
        finish() { resolveFinished() },
        cancel() {
          this.cancelled = true
          resolveFinished()
        },
      }
      calls.push(anim)
      return anim
    }
  }
  return el
}

test('useJellyCollapse 支持展开/收起/快速反转/初始展开静止/reduced-motion', async () => {
  const origMatchMedia = globalThis.matchMedia
  const media = { matches: false }
  globalThis.matchMedia = () => media
  try {
    // 1. 初始 open: true 直接静止呈现，不播放挂载动画
    const initOpen = createMiniHookRuntime()
    const initEl = makeCollapseElement(160)
    function InitOpenComp({ open }) {
      const state = useJellyCollapse(initOpen.React, open)
      state.ref.current = initEl
      return state
    }
    const r0 = initOpen.render(InitOpenComp, { open: true })
    assert.equal(r0.present, true)
    assert.equal(r0.exiting, false)
    initOpen.flushLayout()
    assert.equal(initEl.calls.length, 0)

    // 2. false -> true -> false -> 快速反转 true
    const rt = createMiniHookRuntime()
    const el = makeCollapseElement(200)
    function CollapseComp({ open }) {
      const state = useJellyCollapse(rt.React, open)
      if (state.present) state.ref.current = el
      return state
    }

    let s = rt.render(CollapseComp, { open: false })
    assert.equal(s.present, false)
    rt.flushLayout()

    s = rt.render(CollapseComp, { open: true })
    if (!s.present) s = rt.render(CollapseComp, { open: true })
    assert.equal(s.present, true)
    rt.flushLayout()
    assert.equal(el.calls.length, 1)
    assert.equal(el.calls[0].options.id, 'fp-collapse-open')
    assert.equal(el.calls[0].options.duration, 440)
    assert.equal(el.calls[0].frames[0].height, '0px')
    assert.equal(el.calls[0].frames[1].height, '203.6px')
    assert.equal(el.style.overflow, 'hidden')
    assert.equal(el.style.transformOrigin, 'top center')
    el.calls[0].finish()
    await new Promise(resolve => setImmediate(resolve))
    assert.equal(el.style.overflow, 'visible')

    // 收起：exiting 为 true 且保留 DOM
    s = rt.render(CollapseComp, { open: false })
    assert.equal(s.present, true)
    rt.flushLayout()
    assert.equal(el.calls.length, 2)
    assert.equal(el.calls[1].options.id, 'fp-collapse-close')
    assert.equal(el.calls[1].options.duration, 270)
    assert.equal(el.calls[1].frames[0].height, '200px')
    assert.equal(el.calls[1].frames[1].height, '201.6px')
    assert.equal(el.calls[1].frames[2].height, '0px')
    assert.equal(el.style.pointerEvents, 'none')

    // 收起动画中途快速反转回 open: true
    s = rt.render(CollapseComp, { open: true })
    if (!s.present) s = rt.render(CollapseComp, { open: true })
    assert.equal(s.present, true)
    rt.flushLayout()
    assert.equal(el.calls[1].cancelled, true)
    assert.equal(el.calls.length, 3)
    assert.equal(el.calls[2].options.id, 'fp-collapse-open')
    assert.equal(el.calls[2].frames[0].height, '200px')
    el.calls[2].finish()
    await new Promise(resolve => setImmediate(resolve))

    // 完整收起后卸载
    s = rt.render(CollapseComp, { open: false })
    rt.flushLayout()
    assert.equal(el.calls.length, 4)
    assert.equal(el.calls[3].options.id, 'fp-collapse-close')
    el.calls[3].finish()
    await new Promise(resolve => setImmediate(resolve))
    s = rt.render(CollapseComp, { open: false })
    assert.equal(s.present, false)
    assert.equal(s.exiting, false)

    // 3. prefers-reduced-motion: reduce 直接同步切换
    media.matches = true
    const reducedRt = createMiniHookRuntime()
    const reducedEl = makeCollapseElement(120)
    function ReducedComp({ open }) {
      const state = useJellyCollapse(reducedRt.React, open)
      if (state.present) state.ref.current = reducedEl
      return state
    }
    reducedRt.render(ReducedComp, { open: true })
    reducedRt.flushLayout()
    reducedRt.render(ReducedComp, { open: false })
    reducedRt.flushLayout()
    assert.equal(reducedEl.calls.length, 0)
    assert.equal(reducedRt.render(ReducedComp, { open: false }).present, false)

    // 4. createJellyCollapse 返回包装组件
    const JellyCollapse = createJellyCollapse(initOpen.React)
    assert.equal(typeof JellyCollapse, 'function')
  } finally {
    globalThis.matchMedia = origMatchMedia
  }
})

test('installOutsideDismiss 支持点击外部关闭、菜单项自动收起、多菜单互斥、Escape 优先关闭并阻止冒泡', async () => {
  function makeMenuDetails(className, { open = false } = {}) {
    const items = []
    const details = {
      tagName: 'DETAILS',
      open,
      isConnected: true,
      parent: null,
      children: [],
      contains(target) {
        let cur = target
        while (cur) {
          if (cur === details) return true
          cur = cur.parent
        }
        return false
      },
      matches(sel) {
        return sel.split(',').map(s => s.trim()).some(part => {
          if (part === `details.${className}`) return true
          if (part === 'details[open]') return Boolean(details.open)
          return false
        })
      },
      closest(sel) {
        return details.matches(sel) ? details : null
      },
    }
    const summary = {
      tagName: 'SUMMARY',
      parent: details,
      matches(sel) { return sel.split(',').map(s => s.trim()).includes('summary') },
      closest(sel) { return summary.matches(sel) ? summary : details.closest(sel) },
    }
    const button = {
      tagName: 'BUTTON',
      disabled: false,
      parent: details,
      matches(sel) {
        return sel.split(',').map(s => s.trim()).includes('button:not(:disabled)')
      },
      closest(sel) { return button.matches(sel) ? button : details.closest(sel) },
    }
    const disabledBtn = {
      tagName: 'BUTTON',
      disabled: true,
      parent: details,
      matches() { return false },
      closest(sel) { return details.closest(sel) },
    }
    details.children = [summary, button, disabledBtn]
    items.push(summary, button, disabledBtn)
    return { details, summary, button, disabledBtn }
  }

  const menuA = makeMenuDetails('ma-list-actions', { open: true })
  const menuB = makeMenuDetails('gt-worktree-more', { open: false })
  const outsideTarget = { tagName: 'DIV', closest: () => null }
  const allMenus = [menuA.details, menuB.details]

  const doc = createEmitter()
  doc.querySelectorAll = sel => (sel === 'details[open]' ? allMenus.filter(m => m.open) : [])

  const cleanup1 = installOutsideDismiss(doc)
  const cleanup2 = installOutsideDismiss(doc)
  try {
    // 1. 点击外部关闭
    doc.dispatch('pointerdown', { target: outsideTarget })
    assert.equal(menuA.details.open, false)
    assert.equal(menuB.details.open, false)

    // 2. 点击菜单内部非菜单项（summary）不关闭
    menuA.details.open = true
    doc.dispatch('pointerdown', { target: menuA.summary })
    assert.equal(menuA.details.open, true)
    doc.dispatch('click', { target: menuA.summary })
    await Promise.resolve()
    assert.equal(menuA.details.open, true)

    // 3. 点击菜单项（button:not(:disabled)）通过 queueMicrotask 自动关闭
    doc.dispatch('click', { target: menuA.button })
    assert.equal(menuA.details.open, true) // 同步阶段不阻断菜单项点击
    await Promise.resolve()
    assert.equal(menuA.details.open, false)

    // 点击禁用按钮不关闭
    menuA.details.open = true
    doc.dispatch('click', { target: menuA.disabledBtn })
    await Promise.resolve()
    assert.equal(menuA.details.open, true)

    // 4. 多菜单互斥关闭（toggle 打开 menuB 时关闭 menuA）
    menuA.details.open = true
    menuB.details.open = true
    doc.dispatch('toggle', { target: menuB.details })
    assert.equal(menuA.details.open, false)
    assert.equal(menuB.details.open, true)

    // 5. Escape 优先关闭菜单并阻止冒泡 / 默认行为
    let prevented = false
    let stopped = false
    doc.dispatch('keydown', {
      key: 'Escape',
      preventDefault() { prevented = true },
      stopPropagation() { stopped = true },
    })
    assert.equal(menuB.details.open, false)
    assert.equal(prevented, true)
    assert.equal(stopped, true)

    // 没有打开菜单时 Escape 不阻断外层弹窗
    let prevented2 = false
    let stopped2 = false
    doc.dispatch('keydown', {
      key: 'Escape',
      preventDefault() { prevented2 = true },
      stopPropagation() { stopped2 = true },
    })
    assert.equal(prevented2, false)
    assert.equal(stopped2, false)

    // 6. 引用计数与幂等清理
    cleanup1()
    cleanup1()
    menuA.details.open = true
    doc.dispatch('pointerdown', { target: outsideTarget })
    assert.equal(menuA.details.open, false)

    cleanup2()
    menuA.details.open = true
    doc.dispatch('pointerdown', { target: outsideTarget })
    assert.equal(menuA.details.open, true)
  } finally {
    cleanup1()
    cleanup2()
  }
})

test('default sheet motion does not clone nodes unless funnel is explicitly enabled', async () => {
  const dom = makeFunnelDom({ inDialog: true })
  try {
    let animation = null
    dom.card.animate = (frames, options) => {
      let resolveFinished
      const finished = new Promise(resolve => { resolveFinished = resolve })
      animation = {
        frames,
        options,
        finished,
        finish() { resolveFinished() },
        cancel() { resolveFinished() },
      }
      return animation
    }

    const promise = animateClothOpen(dom.card, {
      mode: 'cloth',
      originRect: { left: 40, top: 680, width: 96, height: 34 },
    })
    assert.ok(animation)
    assert.equal(dom.dialog.children.some(child => child.classList.contains('fp-reveal-sheet')), false)
    assert.equal(dom.card.getAttribute('data-fp-funnel'), null)
    animation.finish()
    await promise

    const funnelPromise = animateClothOpen(dom.card, {
      mode: 'cloth',
      originRect: { left: 40, top: 680, width: 96, height: 34 },
      useFunnel: true,
    })
    assert.equal(dom.card.getAttribute('data-fp-funnel'), '')
    assert.equal(dom.dialog.children.some(child => child.classList.contains('fp-reveal-sheet')), true)
    dom.step(560)
    await funnelPromise
    assert.equal(dom.card.getAttribute('data-fp-funnel'), null)
  } finally {
    dom.teardown()
  }
})

test('top-layer dialog motion only fades opacity', async () => {
  const origMatchMedia = globalThis.matchMedia
  globalThis.matchMedia = () => ({ matches: false })
  try {
    const dialog = makeSheetElement({ left: 0, top: 0, width: 1280, height: 800 })
    dialog.tagName = 'DIALOG'
    const openPromise = animateClothOpen(dialog, { mode: 'cloth' })
    assert.equal(dialog.calls[0].options.duration, 150)
    assert.deepEqual(dialog.calls[0].frames, [
      { opacity: 0, offset: 0 },
      { opacity: 1, offset: 1 },
    ])
    dialog.calls[0].finish()
    await openPromise

    const closePromise = animateClothClose(dialog, { mode: 'cloth' })
    assert.deepEqual(dialog.calls[1].frames, [
      { opacity: 1, offset: 0 },
      { opacity: 0, offset: 1 },
    ])
    dialog.calls[1].finish()
    await closePromise
  } finally {
    globalThis.matchMedia = origMatchMedia
  }
})

test('backdrop-filter surfaces fade without scaling to avoid blur resampling', async () => {
  const origMatchMedia = globalThis.matchMedia
  const origGetComputedStyle = globalThis.getComputedStyle
  globalThis.matchMedia = () => ({ matches: false })
  try {
    const card = makeSheetElement({ left: 200, top: 100, width: 600, height: 400 })
    const drawer = makeSheetElement({ left: 600, top: 0, width: 400, height: 700 })
    globalThis.getComputedStyle = el => ({
      backdropFilter: el === card || el === drawer ? 'blur(22px)' : 'none',
    })

    const openPromise = animateClothOpen(card, { mode: 'cloth' })
    assert.deepEqual(card.calls[0].frames, [
      { opacity: 0, offset: 0 },
      { opacity: 1, offset: 1 },
    ])
    card.calls[0].finish()
    await openPromise

    const closePromise = animateClothClose(card, { mode: 'cloth' })
    assert.deepEqual(card.calls[1].frames, [
      { opacity: 1, offset: 0 },
      { opacity: 0, offset: 1 },
    ])
    card.calls[1].finish()
    await closePromise

    await animateClothOpen(drawer, { mode: 'drawer-right' })
    assert.equal(drawer.calls.length, 0)
  } finally {
    globalThis.matchMedia = origMatchMedia
    globalThis.getComputedStyle = origGetComputedStyle
  }
})
