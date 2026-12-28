// macOS Genie / funnel warp & spring-settle motion for modals, popovers, and drawers.
// Mirrors qixi's reveal.js 16-segment funnel clip-path engine with additive,
// interruptible progress tracking and graceful fallbacks.

const ORIGIN_SELECTOR =
  'button, a, [role="button"], [role="menuitem"], [role="option"], .gt-commit, .gt-node, .kb-card, .fp-row, [tabindex]'
const DEFAULT_MAX_AGE_MS = 2500
const LARGE_ORIGIN_WIDTH = 340
const LARGE_ORIGIN_HEIGHT = 120
const OPEN_DURATION_MS = 560
const CLOSE_DURATION_MS = 385

const trackerRegistry = new WeakMap()
const disclosureRegistry = new WeakMap()
const outsideDismissRegistry = new WeakMap()
const activeDisclosures = new WeakMap()
const activeAnimations = new WeakMap()
const activeFunnels = new WeakMap()
let lastOrigin = null
let modalSeq = 0

const MENU_DETAILS_SELECTOR =
  'details.ma-list-actions, details.ma-roster-more, details.ma-head-more, details.gt-worktree-more'
const MENU_ITEM_SELECTOR =
  'button:not(:disabled), [role="menuitem"]:not([aria-disabled="true"]), a[href]'

const DISCLOSURE_OPEN_DURATION_MS = 440
const DISCLOSURE_CLOSE_DURATION_MS = 270
const DISCLOSURE_EXCLUDED_SELECTOR =
  '.ma-roster-more, .ma-head-more, .ma-list-actions, .gt-worktree-more, [data-no-disclosure-motion]'
const DISCLOSURE_MENU_SELECTOR = '.ma-head-more-menu, .ma-agent-actions'
const DISCLOSURE_INTERACTIVE_SELECTOR =
  'button, a, input, select, textarea, [role="button"], [role="menuitem"], [role="link"]'

function isReducedMotion() {
  if (typeof matchMedia !== 'function') return false
  try {
    return matchMedia('(prefers-reduced-motion: reduce)').matches
  } catch {
    return false
  }
}

function clamp(value, low = 0, high = 1) {
  return Math.min(high, Math.max(low, value))
}

function mix(a, b, amount) {
  return a + (b - a) * amount
}

function ease(from, to, value) {
  const p = clamp((value - from) / (to - from))
  return p * p * p * (p * (p * 6 - 15) + 10)
}

function nowMs() {
  if (typeof performance !== 'undefined' && typeof performance.now === 'function') {
    return performance.now()
  }
  return Date.now()
}

function cloneRect(rect) {
  if (!rect) return null
  const left = Number(rect.left)
  const top = Number(rect.top)
  const width = Number(rect.width)
  const height = Number(rect.height)
  if (![left, top, width, height].every(Number.isFinite)) return null
  if (width <= 0 && height <= 0) return null
  return {
    left,
    top,
    width,
    height,
    right: left + width,
    bottom: top + height,
  }
}

function getDefaultOriginRect() {
  const vw = typeof window !== 'undefined' && Number.isFinite(window.innerWidth) ? window.innerWidth : 1024
  const vh = typeof window !== 'undefined' && Number.isFinite(window.innerHeight) ? window.innerHeight : 768
  return cloneRect({
    left: vw / 2 - 36,
    top: vh - 44,
    width: 72,
    height: 32,
  })
}

function funnel(source, target, progress) {
  const lead = ease(0, 0.64, progress)
  const tail = ease(0.31, 0.7, progress)
  const pinch = ease(0.045, 0.35, progress)
  const direction = source.top + source.height / 2 <= target.top + target.height / 2 ? 1 : -1
  const sourceStart = direction === 1 ? source.top : -source.bottom
  const sourceEnd = direction === 1 ? source.bottom : -source.top
  const targetStart = direction === 1 ? target.top : -target.bottom
  const targetEnd = direction === 1 ? target.bottom : -target.top
  const start = mix(sourceStart, targetStart, tail)
  const end = Math.max(start + 1, mix(sourceEnd, targetEnd, lead))
  const height = end - start
  const sourceX = source.left + source.width / 2
  const targetX = target.left + target.width / 2
  const startX = mix(sourceX, targetX, tail)
  const endX = mix(sourceX, targetX, lead)
  const startWidth = mix(source.width * mix(0.72, 0.32, pinch), target.width, tail)
  const endWidth = mix(source.width * 0.61, target.width, ease(0.04, 0.62, progress))
  const radius = Math.min(21, height * 0.22, startWidth * 0.19)
    * (1 - ease(0.58, 0.70, progress))
  const left = []
  const right = []

  for (let i = 0; i <= 16; i++) {
    const v = i / 16
    const x = Math.round(mix(startX, endX, v * v * (3 - 2 * v)) * 10) / 10
    const y = Math.round(direction * (start + height * v) * 10) / 10
    const half = mix(startWidth, endWidth, v ** 1.85) / 2
    const corner = Math.max(0, radius - height * Math.min(v, 1 - v))
    const inset = radius - Math.sqrt(Math.max(0, radius * radius - corner * corner))
    left.push(Math.round((x - half + inset) * 10) / 10 + 'px ' + y + 'px')
    right.push(Math.round((x + half - inset) * 10) / 10 + 'px ' + y + 'px')
  }
  return {
    clip: 'polygon(' + left.concat(right.reverse()).join(',') + ')',
    x: Math.round((endX - endWidth / 2) * 10) / 10,
    y: Math.round((direction === 1 ? start : -end) * 10) / 10,
    width: endWidth,
    height,
  }
}

function readSurfaceBackground(card) {
  let bg = ''
  if (typeof getComputedStyle === 'function') {
    try {
      bg = getComputedStyle(card)?.backgroundColor || ''
    } catch {
      bg = ''
    }
  }
  const normalized = String(bg).replace(/\s+/g, '').toLowerCase()
  if (!normalized || normalized === 'transparent' || normalized === 'rgba(0,0,0,0)') {
    return 'rgba(246, 250, 255, 0.92)'
  }
  return bg
}

function isGlisseScrim(scrim) {
  if (!scrim) return false
  if (typeof scrim.matches === 'function') {
    try {
      if (scrim.matches('.lg-dialog-scrim, .lg-scrim')) return true
    } catch {
      // Ignore selector issues on mock nodes.
    }
  }
  return Boolean(
    scrim.classList?.contains?.('lg-dialog-scrim') ||
    scrim.classList?.contains?.('lg-scrim')
  )
}

function warpSurface(card, source, bounds, scrim, restore, { host = null } = {}) {
  const overlay = document.createElement('div')
  overlay.className = 'fp-reveal-sheet'
  overlay.inert = true
  overlay.setAttribute('aria-hidden', 'true')

  const surface = document.createElement('div')
  surface.className = 'fp-reveal-surface'
  surface.style.backgroundColor = readSurfaceBackground(card)

  const copy = card.cloneNode(true)
  copy.classList?.add?.('fp-reveal-copy')
  copy.removeAttribute?.('data-rim')
  const descendants = typeof copy.querySelectorAll === 'function' ? copy.querySelectorAll('*') : []
  for (const node of [copy, ...descendants]) {
    node.removeAttribute?.('id')
    node.removeAttribute?.('name')
    node.removeAttribute?.('tabindex')
  }
  if (copy.style) {
    copy.style.width = bounds.width + 'px'
    copy.style.height = bounds.height + 'px'
  }

  surface.append(copy)
  overlay.append(surface)

  const dialog = typeof card.closest === 'function' ? card.closest('dialog') : null
  const mountHost = host || dialog || document.body
  const isFixed = Boolean(mountHost && mountHost !== dialog && mountHost.tagName !== 'DIALOG')
  if (isFixed) {
    overlay.classList?.add?.('fp-reveal-sheet-fixed')
  }
  mountHost.append(overlay)
  restore.push(() => overlay.remove?.())

  const glisseScrim = isGlisseScrim(scrim)
  const restShape = funnel(source, bounds, 1)
  const restTransform =
    'translate3d(' + restShape.x + 'px,' + restShape.y + 'px,0) scale(1,1)'

  return progress => {
    const reveal = ease(0.70, 0.78, progress)
    const settle = 1 - ease(0.54, 0.70, progress)
    if (settle > 0) {
      const shape = funnel(source, bounds, progress)
      if (surface.style) surface.style.clipPath = shape.clip
      if (copy.style) {
        copy.style.transform =
          'translate3d(' + shape.x + 'px,' + shape.y + 'px,0) scale(' +
          shape.width / bounds.width + ',' + shape.height / bounds.height + ')'
      }
    } else {
      if (surface.style) surface.style.clipPath = 'none'
      if (copy.style) copy.style.transform = restTransform
    }
    if (overlay.style) {
      overlay.style.opacity = String((1 - reveal) * ease(0, 0.09, progress))
    }
    if (copy.style) {
      copy.style.opacity = String(ease(0.13, 0.48, progress))
    }
    card.style?.setProperty?.('--fp-reveal-opacity', String(reveal))
    card.style?.setProperty?.(
      '--fp-reveal-transform',
      settle > 0
        ? 'translate3d(0, ' + (settle * 2) + 'px, 0) scale(' +
          (1 + settle * 0.018) + ',' + (1 + settle * 0.036) + ')'
        : 'none'
    )
    if (scrim?.style) {
      const scrimProgress = ease(0.06, 0.74, progress)
      scrim.style.setProperty?.('--fp-reveal-scrim', String(0.6 * scrimProgress))
      if (!glisseScrim) {
        scrim.style.opacity = String(scrimProgress)
      }
    }
  }
}

function recordOriginFromEvent(e) {
  if (!e) return
  let rect = null
  const target = e.target
  if (target && typeof target.closest === 'function') {
    const el = target.closest(ORIGIN_SELECTOR)
    if (el && typeof el.getBoundingClientRect === 'function') {
      const candidate = cloneRect(el.getBoundingClientRect())
      if (candidate) {
        const isLarge = candidate.width > LARGE_ORIGIN_WIDTH || candidate.height > LARGE_ORIGIN_HEIGHT
        if (isLarge && e.type === 'pointerdown' && Number.isFinite(e.clientX) && Number.isFinite(e.clientY)) {
          rect = cloneRect({
            left: e.clientX - 12,
            top: e.clientY - 12,
            width: 24,
            height: 24,
          })
        } else {
          rect = candidate
        }
      }
    }
  }
  if (!rect && e.type === 'pointerdown' && Number.isFinite(e.clientX) && Number.isFinite(e.clientY)) {
    rect = cloneRect({
      left: e.clientX - 12,
      top: e.clientY - 12,
      width: 24,
      height: 24,
    })
  }
  if (rect) {
    lastOrigin = { rect, time: Date.now() }
  }
}

export function installOriginTracker(doc = typeof document !== 'undefined' ? document : null) {
  if (!doc || typeof doc.addEventListener !== 'function') return () => {}
  let entry = trackerRegistry.get(doc)
  if (!entry) {
    const controller = new AbortController()
    const options = { capture: true, signal: controller.signal }
    const onPointerDown = e => recordOriginFromEvent(e)
    const onKeyDown = e => {
      if (e.key === 'Enter' || e.key === ' ') recordOriginFromEvent(e)
    }
    doc.addEventListener('pointerdown', onPointerDown, options)
    doc.addEventListener('keydown', onKeyDown, options)
    entry = { count: 0, controller }
    trackerRegistry.set(doc, entry)
  }
  entry.count += 1
  let disposed = false
  return () => {
    if (disposed) return
    disposed = true
    const current = trackerRegistry.get(doc)
    if (!current || current !== entry) return
    current.count -= 1
    if (current.count <= 0) {
      current.controller.abort()
      trackerRegistry.delete(doc)
    }
  }
}

export function getLastOriginRect(maxAgeMs = DEFAULT_MAX_AGE_MS) {
  if (!lastOrigin) return null
  if (Date.now() - lastOrigin.time > maxAgeMs) return null
  return cloneRect(lastOrigin.rect)
}

export function getElementOriginRect(el) {
  if (!el || typeof el.getBoundingClientRect !== 'function') return null
  return cloneRect(el.getBoundingClientRect())
}

function safeMatchesSelector(el, selector) {
  if (!el || typeof el.matches !== 'function') return false
  try {
    return el.matches(selector)
  } catch {
    return false
  }
}

function isExcludedDisclosure(details, summary) {
  if (safeMatchesSelector(details, DISCLOSURE_EXCLUDED_SELECTOR)) return true
  if (
    details.classList?.contains?.('ma-roster-more') ||
    details.classList?.contains?.('ma-head-more') ||
    details.classList?.contains?.('ma-list-actions') ||
    details.classList?.contains?.('gt-worktree-more') ||
    details.hasAttribute?.('data-no-disclosure-motion')
  ) {
    return true
  }
  const bodyChildren = Array.from(details.children || []).filter(
    child => child !== summary && child.tagName !== 'SUMMARY'
  )
  if (
    bodyChildren.length > 0 &&
    bodyChildren.every(
      child =>
        safeMatchesSelector(child, DISCLOSURE_MENU_SELECTOR) ||
        child.classList?.contains?.('ma-head-more-menu') ||
        child.classList?.contains?.('ma-agent-actions')
    )
  ) {
    return true
  }
  return false
}

function isInteractiveInsideSummary(target, summary) {
  if (!target || target === summary) return false
  if (typeof target.closest !== 'function') return false
  const hit = target.closest(DISCLOSURE_INTERACTIVE_SELECTOR)
  if (!hit || hit === summary) return false
  return typeof summary.contains === 'function' ? summary.contains(hit) : true
}

function getBorderY(el) {
  if (!el || typeof getComputedStyle !== 'function') return 0
  try {
    const cs = getComputedStyle(el)
    const top = parseFloat(cs?.borderTopWidth || '0')
    const bottom = parseFloat(cs?.borderBottomWidth || '0')
    return (Number.isFinite(top) ? top : 0) + (Number.isFinite(bottom) ? bottom : 0)
  } catch {
    return 0
  }
}

function waitAnimation(anim) {
  if (!anim) return Promise.resolve()
  return new Promise(resolve => {
    let settled = false
    const done = () => {
      if (settled) return
      settled = true
      resolve()
    }
    if (anim.finished && typeof anim.finished.then === 'function') {
      anim.finished.then(done, done)
    } else if ('onfinish' in anim || 'oncancel' in anim) {
      const prevFinish = anim.onfinish
      const prevCancel = anim.oncancel
      anim.onfinish = e => {
        prevFinish?.(e)
        done()
      }
      anim.oncancel = e => {
        prevCancel?.(e)
        done()
      }
    } else {
      done()
    }
  })
}

export function installDisclosureMotion(doc = typeof document !== 'undefined' ? document : null) {
  if (!doc || typeof doc.addEventListener !== 'function') return () => {}
  let entry = disclosureRegistry.get(doc)
  if (!entry) {
    const controller = new AbortController()
    const onClick = e => {
      if (!e || e.defaultPrevented) return
      if (isReducedMotion()) return
      if (typeof requestAnimationFrame !== 'function') return
      const target = e.target
      if (!target || typeof target.closest !== 'function') return
      const summary = target.closest('summary')
      if (!summary) return
      const details = summary.parentElement
      if (!details || details.tagName !== 'DETAILS') return
      if (typeof details.animate !== 'function') return
      if (isExcludedDisclosure(details, summary)) return
      if (isInteractiveInsideSummary(target, summary)) return

      const prev = activeDisclosures.get(details)
      const shouldOpen = prev ? prev.direction !== 'open' : !details.open
      const interruptedHeight = prev ? Number(details.getBoundingClientRect?.().height) : NaN
      if (prev) prev.cancel()

      e.preventDefault()

      const startTransition = (direction, startHeight, endHeight, animId, duration, heightFrames, bodyFrames, bodyEasing) => {
        const bodyEls = Array.from(details.children || []).filter(
          child => child !== summary && child.tagName !== 'SUMMARY'
        )
        const prevOverflow = details.style ? details.style.overflow : ''
        const bodyOrigins = bodyEls.map(el => el.style ? el.style.transformOrigin : '')
        const anims = []
        let finished = false

        const restoreStyles = () => {
          if (details.style) details.style.overflow = prevOverflow
          bodyEls.forEach((el, i) => {
            if (el.style) el.style.transformOrigin = bodyOrigins[i]
          })
        }

        if (details.style) details.style.overflow = 'hidden'
        const state = {
          direction,
          cancel() {
            if (finished) return
            finished = true
            for (const anim of anims) {
              try { anim.cancel?.() } catch {}
            }
            restoreStyles()
            if (activeDisclosures.get(details) === state) activeDisclosures.delete(details)
          },
        }
        activeDisclosures.set(details, state)

        const heightAnim = details.animate(heightFrames, {
          id: animId,
          duration,
          easing: 'linear',
          fill: 'none',
        })
        if (heightAnim) anims.push(heightAnim)

        for (const bodyEl of bodyEls) {
          if (typeof bodyEl.animate !== 'function') continue
          if (bodyEl.style) bodyEl.style.transformOrigin = 'top center'
          const bodyAnim = bodyEl.animate(bodyFrames, {
            id: animId,
            duration,
            easing: bodyEasing,
            fill: 'none',
          })
          if (bodyAnim) anims.push(bodyAnim)
        }

        if (anims.length === 0) {
          if (direction === 'close') details.open = false
          restoreStyles()
          if (activeDisclosures.get(details) === state) activeDisclosures.delete(details)
          return
        }

        Promise.all(anims.map(waitAnimation)).then(() => {
          if (finished) return
          finished = true
          if (direction === 'close') details.open = false
          restoreStyles()
          if (activeDisclosures.get(details) === state) activeDisclosures.delete(details)
        })
      }

      const playOpen = (startHeight, endHeight) => {
        startTransition(
          'open',
          startHeight,
          endHeight,
          'fp-disclosure-open',
          DISCLOSURE_OPEN_DURATION_MS,
          [
            { height: `${startHeight}px`, offset: 0, easing: 'cubic-bezier(.22, .9, .32, 1)' },
            { height: `${round2(endHeight * 1.018)}px`, offset: 0.62, easing: 'ease-in-out' },
            { height: `${round2(endHeight * 0.996)}px`, offset: 0.84, easing: 'ease-out' },
            { height: `${endHeight}px`, offset: 1 },
          ],
          [
            { transform: 'translate3d(0, -10px, 0) scale(0.965, 0.72)', opacity: 0, offset: 0, easing: 'cubic-bezier(.22, .9, .32, 1)' },
            { transform: 'translate3d(0, 2px, 0) scale(1.012, 1.028)', opacity: 1, offset: 0.58, easing: 'ease-in-out' },
            { transform: 'translate3d(0, -0.5px, 0) scale(0.997, 0.994)', opacity: 1, offset: 0.80, easing: 'ease-out' },
            { transform: 'none', opacity: 1, offset: 1 },
          ],
          'linear'
        )
      }

      if (shouldOpen) {
        const startHeight = Number.isFinite(interruptedHeight) && interruptedHeight >= 0
          ? interruptedHeight
          : Number(details.getBoundingClientRect?.().height || 0)
        details.open = true
        const endHeight = Number(details.getBoundingClientRect?.().height || 0)
        if (endHeight > startHeight + 2) {
          playOpen(startHeight, endHeight)
        } else {
          let tries = 0
          let rafId = 0
          const pendingState = {
            direction: 'open',
            cancel() {
              if (rafId && typeof cancelAnimationFrame === 'function') cancelAnimationFrame(rafId)
              if (activeDisclosures.get(details) === pendingState) activeDisclosures.delete(details)
            },
          }
          const waitForBody = () => {
            if (activeDisclosures.get(details) !== pendingState) return
            if (!details.open) {
              activeDisclosures.delete(details)
              return
            }
            const nextHeight = Number(details.getBoundingClientRect?.().height || 0)
            if (nextHeight > startHeight + 2) {
              activeDisclosures.delete(details)
              playOpen(startHeight, nextHeight)
            } else if (tries < 2) {
              tries += 1
              rafId = requestAnimationFrame(waitForBody)
            } else {
              activeDisclosures.delete(details)
            }
          }
          activeDisclosures.set(details, pendingState)
          rafId = requestAnimationFrame(waitForBody)
        }
      } else {
        const startHeight = Number.isFinite(interruptedHeight) && interruptedHeight >= 0
          ? interruptedHeight
          : Number(details.getBoundingClientRect?.().height || 0)
        const summaryRectHeight = Number(summary.getBoundingClientRect?.().height)
        const summaryHeight = Number.isFinite(summaryRectHeight) && summaryRectHeight > 0
          ? summaryRectHeight
          : Number(summary.offsetHeight || 0)
        const endHeight = summaryHeight + getBorderY(details)
        startTransition(
          'close',
          startHeight,
          endHeight,
          'fp-disclosure-close',
          DISCLOSURE_CLOSE_DURATION_MS,
          [
            { height: `${startHeight}px`, offset: 0, easing: 'ease-out' },
            { height: `${round2(startHeight * 1.008)}px`, offset: 0.16, easing: 'cubic-bezier(.38, 0, .72, .18)' },
            { height: `${endHeight}px`, offset: 1 },
          ],
          [
            { transform: 'none', opacity: 1, offset: 0 },
            { transform: 'translate3d(0, -8px, 0) scale(0.97, 0.76)', opacity: 0, offset: 1 },
          ],
          'cubic-bezier(.38, 0, .72, .18)'
        )
      }
    }
    doc.addEventListener('click', onClick, { signal: controller.signal })
    entry = { count: 0, controller }
    disclosureRegistry.set(doc, entry)
  }
  entry.count += 1
  let disposed = false
  return () => {
    if (disposed) return
    disposed = true
    const current = disclosureRegistry.get(doc)
    if (!current || current !== entry) return
    current.count -= 1
    if (current.count <= 0) {
      current.controller.abort()
      disclosureRegistry.delete(doc)
    }
  }
}

function getOpenMenuDetails(doc) {
  if (!doc || typeof doc.querySelectorAll !== 'function') return []
  return Array.from(doc.querySelectorAll('details[open]')).filter(
    el => el && safeMatchesSelector(el, MENU_DETAILS_SELECTOR)
  )
}

export function installOutsideDismiss(doc = typeof document !== 'undefined' ? document : null) {
  if (!doc || typeof doc.addEventListener !== 'function') return () => {}
  let entry = outsideDismissRegistry.get(doc)
  if (!entry) {
    const controller = new AbortController()
    const signal = controller.signal

    const onPointerDown = e => {
      const target = e?.target
      for (const details of getOpenMenuDetails(doc)) {
        const inside = target && typeof details.contains === 'function' ? details.contains(target) : false
        if (!inside) details.open = false
      }
    }

    const onClick = e => {
      const target = e?.target
      if (!target || typeof target.closest !== 'function') return
      if (target.closest('summary')) return
      const item = target.closest(MENU_ITEM_SELECTOR)
      if (!item) return
      const details = item.closest(MENU_DETAILS_SELECTOR)
      if (!details || !details.open) return
      queueMicrotask(() => {
        if (details.isConnected !== false) details.open = false
      })
    }

    const onToggle = e => {
      const details = e?.target
      if (!details || !details.open) return
      if (!safeMatchesSelector(details, MENU_DETAILS_SELECTOR)) return
      for (const other of getOpenMenuDetails(doc)) {
        if (other !== details) other.open = false
      }
    }

    const onKeyDown = e => {
      if (!e || e.key !== 'Escape') return
      const openMenus = getOpenMenuDetails(doc)
      if (openMenus.length === 0) return
      for (const details of openMenus) {
        details.open = false
      }
      e.preventDefault?.()
      e.stopPropagation?.()
    }

    doc.addEventListener('pointerdown', onPointerDown, { capture: true, signal })
    doc.addEventListener('click', onClick, { signal })
    doc.addEventListener('toggle', onToggle, { capture: true, signal })
    doc.addEventListener('keydown', onKeyDown, { capture: true, signal })
    entry = { count: 0, controller }
    outsideDismissRegistry.set(doc, entry)
  }
  entry.count += 1
  let disposed = false
  return () => {
    if (disposed) return
    disposed = true
    const current = outsideDismissRegistry.get(doc)
    if (!current || current !== entry) return
    current.count -= 1
    if (current.count <= 0) {
      current.controller.abort()
      outsideDismissRegistry.delete(doc)
    }
  }
}

function cancelActive(el) {
  const funnelEntry = activeFunnels.get(el)
  if (funnelEntry) {
    funnelEntry.cancel()
  }
  const prev = activeAnimations.get(el)
  if (prev) {
    activeAnimations.delete(el)
    try {
      prev.cancel()
    } catch {
      // Ignore already-finished animations in non-standard hosts.
    }
  }
}

function canRunFunnel(el, bounds, host) {
  if (!el || el.tagName === 'DIALOG') return false
  if (!bounds || bounds.width <= 0 || bounds.height <= 0) return false
  if (typeof requestAnimationFrame !== 'function') return false
  if (typeof document === 'undefined' || typeof document.createElement !== 'function') return false
  if (typeof el.cloneNode !== 'function') return false
  const dialog = typeof el.closest === 'function' ? el.closest('dialog') : null
  const mountHost = host || dialog || document.body
  return Boolean(mountHost && typeof mountHost.append === 'function')
}

function rememberStyle(restore, element, property) {
  if (!element?.style?.getPropertyValue || !element?.style?.setProperty) return
  const value = element.style.getPropertyValue(property)
  const priority = typeof element.style.getPropertyPriority === 'function'
    ? element.style.getPropertyPriority(property)
    : ''
  restore.push(() => {
    if (value) element.style.setProperty(property, value, priority)
    else element.style.removeProperty?.(property)
  })
}

function animateFunnel(el, {
  originRect = null,
  closing = false,
  backdropEl = null,
  from = undefined,
  onProgress = null,
  onFinish = null,
  host = null,
} = {}) {
  const prevEntry = activeFunnels.get(el)
  const startFrom = from !== undefined
    ? clamp(from)
    : (prevEntry ? clamp(prevEntry.progress) : (closing ? 1 : 0))
  const to = closing ? 0 : 1
  const distance = Math.abs(to - startFrom)
  const bounds = cloneRect(el?.getBoundingClientRect?.())

  cancelActive(el)

  if (!bounds || distance === 0) {
    onProgress?.(to)
    onFinish?.()
    return Promise.resolve()
  }

  const source = cloneRect(originRect) || getDefaultOriginRect()
  const restore = []

  rememberStyle(restore, el, '--fp-reveal-transform')
  rememberStyle(restore, el, '--fp-reveal-opacity')
  rememberStyle(restore, el, 'will-change')
  rememberStyle(restore, backdropEl, '--fp-reveal-scrim')
  if (backdropEl && !isGlisseScrim(backdropEl)) {
    rememberStyle(restore, backdropEl, 'opacity')
  }
  if (el.style) el.style.willChange = 'transform, opacity'

  const render = warpSurface(el, source, bounds, backdropEl, restore, { host })
  const duration = (closing ? CLOSE_DURATION_MS : OPEN_DURATION_MS) * distance
  const started = nowMs()
  let frame = 0
  let done = false

  return new Promise(resolve => {
    const settle = finished => {
      if (done) return
      done = true
      if (activeFunnels.get(el) === entry) activeFunnels.delete(el)
      if (typeof cancelAnimationFrame === 'function') cancelAnimationFrame(frame)
      for (const reset of restore.reverse()) reset()
      if (finished) onFinish?.()
      resolve()
    }
    const entry = {
      progress: startFrom,
      cancel: () => settle(false),
    }
    activeFunnels.set(el, entry)

    const tick = now => {
      if (done) return
      if (el.isConnected === false) {
        settle(false)
        return
      }
      const elapsed = duration > 0 ? clamp((now - started) / duration) : 1
      const progress = mix(startFrom, to, elapsed)
      entry.progress = progress
      render(progress)
      onProgress?.(progress)
      if (elapsed < 1) {
        frame = requestAnimationFrame(tick)
      } else {
        settle(true)
      }
    }

    render(startFrom)
    onProgress?.(startFrom)
    frame = requestAnimationFrame(tick)
  })
}

function runAnimation(el, frames, options) {
  if (!el || typeof el.animate !== 'function') return Promise.resolve()
  cancelActive(el)
  let anim
  try {
    anim = el.animate(frames, options)
  } catch {
    return Promise.resolve()
  }
  if (!anim) return Promise.resolve()
  activeAnimations.set(el, anim)
  return new Promise(resolve => {
    let settled = false
    const done = () => {
      if (settled) return
      settled = true
      if (activeAnimations.get(el) === anim) activeAnimations.delete(el)
      resolve()
    }
    if (anim.finished && typeof anim.finished.then === 'function') {
      anim.finished.then(done, done)
    } else {
      anim.onfinish = done
      anim.oncancel = done
      if (!('onfinish' in anim) && !('oncancel' in anim)) done()
    }
  })
}

function round2(value) {
  return Math.round(value * 100) / 100
}

function computeClothGeometry(el, originRect) {
  const targetRect = cloneRect(el.getBoundingClientRect?.())
  const origin = cloneRect(originRect)
  if (!targetRect || !origin) {
    return {
      dx: 0,
      dy: 36,
      sx: 0.035,
      sy: 0.025,
      horiz: false,
      skewX: 0,
      skewY: 0,
      rotX: -0.65,
      rotY: 0,
    }
  }
  const targetCx = targetRect.left + targetRect.width / 2
  const targetCy = targetRect.top + targetRect.height / 2
  const originCx = origin.left + origin.width / 2
  const originCy = origin.top + origin.height / 2
  const dx = round2(originCx - targetCx)
  const dy = round2(originCy - targetCy)
  const sx = clamp(origin.width / targetRect.width, 0.03, 0.34)
  const sy = clamp(origin.height / targetRect.height, 0.025, 0.28)
  const horiz = Math.abs(dx) >= Math.abs(dy)
  const skewX = round2(horiz ? clamp(-dy * 0.015, -6, 6) : clamp(-dx * 0.015, -6, 6))
  const skewY = round2(horiz ? clamp(dx * 0.012, -6, 6) : clamp(dy * 0.01, -6, 6))
  const rotX = round2(clamp(-dy * 0.018, -8, 8))
  const rotY = round2(clamp(dx * 0.018, -8, 8))
  return { dx, dy, sx, sy, horiz, skewX, skewY, rotX, rotY }
}

function buildOpenSpec(el, mode, originRect) {
  if (mode === 'drawer-right') {
    return {
      duration: 360,
      easing: 'cubic-bezier(.22, 1, .36, 1)',
      backdropDuration: 240,
      frames: [
        { transform: 'translateX(100%) scaleX(0.92)', opacity: 0.2, offset: 0 },
        { transform: 'translateX(8px) scaleX(1)', opacity: 1, offset: 0.72 },
        { transform: 'translateX(2px) scaleX(1)', opacity: 1, offset: 0.88 },
        { transform: 'none', opacity: 1, offset: 1 },
      ],
    }
  }
  const { dx, dy, horiz, skewX, skewY, rotX, rotY } = computeClothGeometry(el, originRect)
  if (mode === 'popover') {
    return {
      duration: 340,
      easing: 'linear',
      backdropDuration: 200,
      transformOrigin: 'center center',
      frames: [
        {
          transform: `translate3d(${round2(dx * 0.75)}px, ${round2(dy * 0.75)}px, 0) scale(0.22, 0.14)`,
          opacity: 0.08,
          offset: 0,
          easing: 'cubic-bezier(.22, .85, .36, 1)',
        },
        {
          transform: `translate3d(${round2(dx * 0.08)}px, ${round2(dy * 0.08)}px, 0) scale(0.92, 0.96)`,
          opacity: 0.96,
          offset: 0.46,
          easing: 'cubic-bezier(.22, 1, .36, 1)',
        },
        {
          transform: 'translate3d(0px, 0px, 0) scale(1, 1)',
          opacity: 1,
          offset: 0.74,
          easing: 'ease-in-out',
        },
        { transform: 'none', opacity: 1, offset: 1 },
      ],
    }
  }
  const ribbonScale = horiz ? 'scale(0.54, 0.24)' : 'scale(0.24, 0.56)'
  return {
    duration: OPEN_DURATION_MS,
    easing: 'linear',
    backdropDuration: 300,
    transformOrigin: 'center center',
    frames: [
      {
        transform: `perspective(1200px) translate3d(${dx}px, ${dy}px, 0) scale(0.035, 0.025) skew(${skewX}deg, ${skewY}deg)`,
        borderRadius: '44px',
        opacity: 0.12,
        offset: 0,
        easing: 'cubic-bezier(.22, .85, .36, 1)',
      },
      {
        transform: `perspective(1200px) translate3d(${round2(dx * 0.62)}px, ${round2(dy * 0.62)}px, 0) ${ribbonScale} rotateX(${rotX}deg) rotateY(${rotY}deg) skew(${round2(skewX * 0.5)}deg, ${round2(skewY * 0.5)}deg)`,
        borderRadius: '30px',
        opacity: 0.82,
        offset: 0.24,
        easing: 'cubic-bezier(.2, .9, .3, 1)',
      },
      {
        transform: `perspective(1200px) translate3d(${round2(dx * 0.08)}px, ${round2(dy * 0.08)}px, 0) scale(0.92, 0.89)`,
        opacity: 0.98,
        offset: 0.54,
        easing: 'cubic-bezier(.22, 1, .36, 1)',
      },
      {
        transform: 'translate3d(0px, 0px, 0) scale(1, 1)',
        borderRadius: '0px',
        opacity: 1,
        offset: 0.76,
        easing: 'ease-in-out',
      },
      {
        transform: 'translate3d(0px, 0px, 0) scale(1, 1)',
        borderRadius: '0px',
        opacity: 1,
        offset: 0.90,
        easing: 'ease-out',
      },
      { transform: 'none', opacity: 1, offset: 1 },
    ],
  }
}

function buildCloseSpec(el, mode, originRect) {
  if (mode === 'drawer-right') {
    return {
      duration: 230,
      easing: 'cubic-bezier(.4, 0, .85, .35)',
      backdropDuration: 200,
      frames: [
        { transform: 'none', opacity: 1, offset: 0 },
        { transform: 'translateX(8px) scaleX(0.99)', opacity: 0.95, offset: 0.24 },
        { transform: 'translateX(100%) scaleX(0.94)', opacity: 0, offset: 1 },
      ],
    }
  }
  const { dx, dy, horiz, skewX, skewY } = computeClothGeometry(el, originRect)
  if (mode === 'popover') {
    return {
      duration: 220,
      easing: 'linear',
      backdropDuration: 180,
      transformOrigin: 'center center',
      frames: [
        { transform: 'none', opacity: 1, offset: 0, easing: 'ease-out' },
        {
          transform: `translate3d(${round2(dx * 0.06)}px, ${round2(dy * 0.06)}px, 0) scale(1.012, 0.988)`,
          opacity: 0.96,
          offset: 0.25,
          easing: 'cubic-bezier(.42, 0, .75, .2)',
        },
        {
          transform: `translate3d(${round2(dx * 0.75)}px, ${round2(dy * 0.75)}px, 0) scale(0.22, 0.14)`,
          opacity: 0,
          offset: 1,
        },
      ],
    }
  }
  const ribbonScale = horiz ? 'scale(0.58, 0.26)' : 'scale(0.26, 0.58)'
  return {
    duration: CLOSE_DURATION_MS,
    easing: 'linear',
    backdropDuration: 280,
    transformOrigin: 'center center',
    frames: [
      { transform: 'none', opacity: 1, offset: 0, easing: 'ease-out' },
      {
        transform: `translate3d(${round2(dx * 0.03)}px, ${round2(dy * 0.03)}px, 0) scale(1.018, 0.982)`,
        opacity: 1,
        offset: 0.16,
        easing: 'cubic-bezier(.42, 0, .75, .2)',
      },
      {
        transform: `perspective(1200px) translate3d(${round2(dx * 0.44)}px, ${round2(dy * 0.44)}px, 0) ${ribbonScale} skew(${round2(skewX * 0.5)}deg, ${round2(skewY * 0.5)}deg)`,
        opacity: 0.84,
        offset: 0.50,
        easing: 'cubic-bezier(.5, 0, .85, .35)',
      },
      {
        transform: `perspective(1200px) translate3d(${round2(dx * 0.84)}px, ${round2(dy * 0.84)}px, 0) scale(0.16, 0.10) skew(${skewX}deg, ${skewY}deg)`,
        opacity: 0.42,
        offset: 0.80,
        easing: 'ease-in',
      },
      {
        transform: `perspective(1200px) translate3d(${dx}px, ${dy}px, 0) scale(0.03, 0.02) skew(${skewX}deg, ${skewY}deg)`,
        opacity: 0,
        offset: 1,
      },
    ],
  }
}

export function animateClothOpen(el, options = {}) {
  const {
    originRect = null,
    mode = 'cloth',
    backdropEl = null,
    from = undefined,
    onProgress = null,
    onFinish = null,
    host = null,
  } = options
  if (isReducedMotion() || !el) {
    onProgress?.(1)
    onFinish?.()
    return Promise.resolve()
  }
  const bounds = cloneRect(el.getBoundingClientRect?.())
  if (mode === 'cloth' && canRunFunnel(el, bounds, host)) {
    return animateFunnel(el, {
      originRect,
      closing: false,
      backdropEl,
      from,
      onProgress,
      onFinish,
      host,
    })
  }
  if (typeof el.animate !== 'function') {
    onProgress?.(1)
    onFinish?.()
    return Promise.resolve()
  }
  const spec = buildOpenSpec(el, mode, originRect)
  if (spec.transformOrigin && el.style) {
    el.style.transformOrigin = spec.transformOrigin
  }
  const tasks = [
    runAnimation(el, spec.frames, {
      id: 'fp-sheet-open',
      duration: spec.duration,
      easing: spec.easing,
      fill: 'none',
    }),
  ]
  if (backdropEl && typeof backdropEl.animate === 'function') {
    tasks.push(
      runAnimation(
        backdropEl,
        [{ opacity: 0 }, { opacity: 1 }],
        { id: 'fp-backdrop-open', duration: spec.backdropDuration, easing: 'ease-out', fill: 'none' }
      )
    )
  }
  return Promise.all(tasks).then(() => {
    onProgress?.(1)
    onFinish?.()
  })
}

export function animateClothClose(el, options = {}) {
  const {
    originRect = null,
    mode = 'cloth',
    backdropEl = null,
    fill = 'none',
    from = undefined,
    onProgress = null,
    onFinish = null,
    host = null,
  } = options
  if (isReducedMotion() || !el) {
    onProgress?.(0)
    onFinish?.()
    return Promise.resolve()
  }
  const bounds = cloneRect(el.getBoundingClientRect?.())
  if (mode === 'cloth' && canRunFunnel(el, bounds, host)) {
    return animateFunnel(el, {
      originRect,
      closing: true,
      backdropEl,
      from,
      onProgress,
      onFinish,
      host,
    })
  }
  if (typeof el.animate !== 'function') {
    onProgress?.(0)
    onFinish?.()
    return Promise.resolve()
  }
  const spec = buildCloseSpec(el, mode, originRect)
  if (spec.transformOrigin && el.style) {
    el.style.transformOrigin = spec.transformOrigin
  }
  const tasks = [
    runAnimation(el, spec.frames, {
      id: 'fp-sheet-close',
      duration: spec.duration,
      easing: spec.easing,
      fill,
    }),
  ]
  if (backdropEl && typeof backdropEl.animate === 'function') {
    tasks.push(
      runAnimation(
        backdropEl,
        [{ opacity: 1 }, { opacity: 0 }],
        { id: 'fp-backdrop-close', duration: spec.backdropDuration, easing: 'ease-in', fill }
      )
    )
  }
  return Promise.all(tasks).then(() => {
    onProgress?.(0)
    onFinish?.()
  })
}

function findModalElements(markerClass) {
  if (typeof document === 'undefined' || !markerClass) return { dialog: null, card: null, scrim: null }
  const dialog = document.querySelector(`dialog.${markerClass}:not([data-ahead])`)
  if (!dialog || !dialog.open) return { dialog: null, card: null, scrim: null }
  let card = null
  if (typeof dialog.querySelectorAll === 'function') {
    const cards = dialog.querySelectorAll('.lg-modal-card:not(.fp-reveal-copy):not([data-ahead] *)')
    for (const candidate of cards) {
      if (candidate.classList?.contains?.('fp-reveal-copy')) continue
      if (candidate.closest?.('[data-ahead]')) continue
      if (candidate.querySelector?.(':scope > .lg-ahead-thumb')) continue
      card = candidate
      break
    }
  }
  const scrim = card?.previousElementSibling?.matches?.('.lg-dialog-scrim, .lg-scrim')
    ? card.previousElementSibling
    : dialog.querySelector?.('.lg-dialog-scrim, .lg-scrim') || null
  return { dialog, card, scrim }
}

function setAttr(el, name, present) {
  if (!el) return
  if (el.dataset) {
    const camel = name
      .replace(/^data-/, '')
      .replace(/-([a-z])/g, (_, ch) => ch.toUpperCase())
    if (present) el.dataset[camel] = ''
    else delete el.dataset[camel]
    return
  }
  if (present) el.setAttribute?.(name, '')
  else el.removeAttribute?.(name)
}

export function wrapAnimatedModal(React, BaseModal) {
  if (
    !BaseModal ||
    !React?.createElement ||
    !React?.useState ||
    !React?.useRef ||
    !React?.useLayoutEffect ||
    !React?.useEffect
  ) {
    return BaseModal
  }
  const { createElement: h, useState, useRef, useLayoutEffect, useEffect, useId, forwardRef } = React
  function AnimatedModal(
    { open: controlled, defaultOpen = false, onOpenChange, className = '', children, ...props },
    ref
  ) {
    const reactId = typeof useId === 'function' ? useId() : null
    const fallbackIdRef = useRef(null)
    if (reactId == null && fallbackIdRef.current === null) {
      fallbackIdRef.current = `fp-m-${++modalSeq}`
    }
    const markerClass = reactId != null
      ? 'fp-m-' + String(reactId).replace(/[^a-zA-Z0-9_-]/g, '')
      : fallbackIdRef.current
    const [uncontrolledOpen, setUncontrolledOpen] = useState(defaultOpen)
    const open = controlled ?? uncontrolledOpen
    const [renderedOpen, setRenderedOpen] = useState(open)
    const originRectRef = useRef(open ? getLastOriginRect() : null)
    const lastChildrenRef = useRef(children)
    const progressRef = useRef(0)
    const prevOpenRef = useRef(open)
    const seqRef = useRef(0)

    if (open) {
      lastChildrenRef.current = children
    }
    if (open && !renderedOpen) {
      originRectRef.current = getLastOriginRect()
      setRenderedOpen(true)
    }

    useLayoutEffect(() => {
      const wasOpen = prevOpenRef.current
      prevOpenRef.current = open
      const seq = ++seqRef.current

      if (open) {
        if (!wasOpen) originRectRef.current = getLastOriginRect()
        setRenderedOpen(true)
        if (isReducedMotion()) {
          progressRef.current = 1
          const { dialog } = findModalElements(markerClass)
          setAttr(dialog, 'data-fp-revealing', false)
          setAttr(dialog, 'data-fp-reveal-landed', true)
          return
        }
        let rafId = 0
        let attempts = 0
        const tryOpen = () => {
          if (seqRef.current !== seq) return false
          const { dialog, card, scrim } = findModalElements(markerClass)
          const rect = card?.getBoundingClientRect?.()
          if (card && rect && (rect.width > 0 || rect.height > 0)) {
            setAttr(dialog, 'data-fp-revealing', true)
            card.inert = false
            animateClothOpen(card, {
              originRect: originRectRef.current,
              mode: 'cloth',
              backdropEl: scrim,
              from: progressRef.current,
              onProgress: value => { progressRef.current = value },
              onFinish: () => {
                if (seqRef.current !== seq) return
                progressRef.current = 1
                setAttr(dialog, 'data-fp-revealing', false)
                setAttr(dialog, 'data-fp-reveal-landed', true)
              },
            })
            return true
          }
          return false
        }
        if (tryOpen()) return
        if (typeof requestAnimationFrame !== 'function') return
        const retry = () => {
          if (tryOpen()) return
          if (attempts < 12) {
            attempts += 1
            rafId = requestAnimationFrame(retry)
          }
        }
        rafId = requestAnimationFrame(retry)
        return () => cancelAnimationFrame(rafId)
      }

      if (renderedOpen) {
        const { dialog, card, scrim } = findModalElements(markerClass)
        const canAnimate = card && !isReducedMotion() &&
          (canRunFunnel(card, cloneRect(card.getBoundingClientRect?.()), dialog) || typeof card.animate === 'function')
        if (!canAnimate) {
          progressRef.current = 0
          setAttr(dialog, 'data-fp-revealing', false)
          setAttr(dialog, 'data-fp-reveal-landed', false)
          if (card) card.inert = false
          setRenderedOpen(false)
          return
        }
        setAttr(dialog, 'data-fp-revealing', true)
        card.inert = true
        const startFrom = progressRef.current > 0 ? progressRef.current : 1
        animateClothClose(card, {
          originRect: originRectRef.current,
          mode: 'cloth',
          backdropEl: scrim,
          fill: 'forwards',
          from: startFrom,
          onProgress: value => { progressRef.current = value },
          onFinish: () => {
            if (seqRef.current !== seq) return
            progressRef.current = 0
            setAttr(dialog, 'data-fp-revealing', false)
            setAttr(dialog, 'data-fp-reveal-landed', false)
            card.inert = false
            setRenderedOpen(false)
          },
        }).then(() => {
          if (seqRef.current === seq) {
            setAttr(dialog, 'data-fp-revealing', false)
            setAttr(dialog, 'data-fp-reveal-landed', false)
            card.inert = false
            setRenderedOpen(false)
          }
        })
      }
    }, [open, renderedOpen, markerClass])

    useEffect(() => () => { seqRef.current += 1 }, [])

    const handleOpenChange = next => {
      if (controlled === undefined) setUncontrolledOpen(next)
      onOpenChange?.(next)
    }

    const baseClasses = ['fp-reveal-modal', markerClass]
    const mergedClass = className ? `${className} ${baseClasses.join(' ')}` : baseClasses.join(' ')
    const modalProps = {
      open: open || renderedOpen,
      onOpenChange: handleOpenChange,
      className: mergedClass,
      ...props,
    }
    if (ref !== undefined) modalProps.ref = ref
    const content = open ? children : lastChildrenRef.current
    return h(BaseModal, modalProps, content)
  }
  const Wrapped = typeof forwardRef === 'function'
    ? forwardRef(AnimatedModal)
    : function AnimatedModalNoRef(props) { return AnimatedModal(props, undefined) }
  for (const key of Object.keys(BaseModal)) {
    if (key === 'render' || key === '$$typeof' || key === 'displayName') continue
    Wrapped[key] = BaseModal[key]
  }
  return Wrapped
}

export function useAnimatedPresence(React, open, options = {}) {
  const { mode = 'cloth', originRect } = options
  const { useState, useRef, useLayoutEffect, useEffect } = React
  const [present, setPresent] = useState(Boolean(open))
  const [exiting, setExiting] = useState(false)
  const ref = useRef(null)
  const backdropRef = useRef(null)
  const originRectRef = useRef(null)
  const progressRef = useRef(open ? 1 : 0)
  const seqRef = useRef(0)

  if (open && !present) {
    originRectRef.current = originRect ?? getLastOriginRect()
    setPresent(true)
    setExiting(false)
  }

  useLayoutEffect(() => {
    const seq = ++seqRef.current
    const el = ref.current
    if (open) {
      setExiting(false)
      if (!present) {
        originRectRef.current = originRect ?? getLastOriginRect()
        setPresent(true)
        return
      }
      if (el) {
        if (mode === 'cloth' && !isReducedMotion()) {
          el.classList?.add?.('fp-reveal-target')
          setAttr(el, 'data-fp-revealing', true)
          el.inert = false
        }
        animateClothOpen(el, {
          mode,
          originRect: originRect ?? originRectRef.current,
          backdropEl: backdropRef.current,
          from: progressRef.current,
          onProgress: value => { progressRef.current = value },
          onFinish: () => {
            if (seqRef.current !== seq) return
            progressRef.current = 1
            if (mode === 'cloth') {
              setAttr(el, 'data-fp-revealing', false)
              setAttr(el, 'data-fp-reveal-landed', true)
            }
          },
        })
      }
      return
    }
    if (!present) return
    setExiting(true)
    const canAnimate = el && !isReducedMotion() &&
      ((mode === 'cloth' && canRunFunnel(el, cloneRect(el.getBoundingClientRect?.()))) || typeof el.animate === 'function')
    if (!canAnimate) {
      progressRef.current = 0
      if (el && mode === 'cloth') {
        setAttr(el, 'data-fp-revealing', false)
        setAttr(el, 'data-fp-reveal-landed', false)
        el.inert = false
      }
      setPresent(false)
      setExiting(false)
      return
    }
    if (mode === 'cloth') {
      el.classList?.add?.('fp-reveal-target')
      setAttr(el, 'data-fp-revealing', true)
      el.inert = true
    }
    const startFrom = progressRef.current > 0 ? progressRef.current : 1
    animateClothClose(el, {
      mode,
      originRect: originRect ?? originRectRef.current,
      backdropEl: backdropRef.current,
      fill: 'forwards',
      from: startFrom,
      onProgress: value => { progressRef.current = value },
      onFinish: () => {
        if (seqRef.current !== seq) return
        progressRef.current = 0
        if (mode === 'cloth') {
          setAttr(el, 'data-fp-revealing', false)
          setAttr(el, 'data-fp-reveal-landed', false)
          el.inert = false
        }
        setPresent(false)
        setExiting(false)
      },
    }).then(() => {
      if (seqRef.current === seq) {
        if (mode === 'cloth') {
          setAttr(el, 'data-fp-revealing', false)
          setAttr(el, 'data-fp-reveal-landed', false)
          el.inert = false
        }
        setPresent(false)
        setExiting(false)
      }
    })
  }, [open, present, mode])

  useEffect(() => () => { seqRef.current += 1 }, [])

  return { present, exiting, ref, backdropRef }
}

const activeCollapses = new WeakMap()

function measureCollapseHeight(el) {
  if (!el) return 0
  const rectHeight = Number(el.getBoundingClientRect?.().height)
  if (Number.isFinite(rectHeight) && rectHeight > 0) return rectHeight
  const scrollHeight = Number(el.scrollHeight)
  if (Number.isFinite(scrollHeight) && scrollHeight > 0) return scrollHeight
  const offsetHeight = Number(el.offsetHeight)
  return Number.isFinite(offsetHeight) && offsetHeight > 0 ? offsetHeight : 0
}

export function useJellyCollapse(React, open) {
  const { useState, useRef, useLayoutEffect, useEffect } = React
  const useIsoLayoutEffect = typeof useLayoutEffect === 'function' ? useLayoutEffect : useEffect
  const isOpen = Boolean(open)
  const [present, setPresent] = useState(isOpen)
  const [exiting, setExiting] = useState(false)
  const ref = useRef(null)
  const prevOpenRef = useRef(isOpen)
  const seqRef = useRef(0)

  if (isOpen && !present) {
    setPresent(true)
    setExiting(false)
  }

  useIsoLayoutEffect(() => {
    const seq = ++seqRef.current
    const wasOpen = prevOpenRef.current
    prevOpenRef.current = isOpen
    const el = ref.current

    if (isOpen) {
      setExiting(false)
      if (!present) {
        setPresent(true)
        return
      }
      const active = el ? activeCollapses.get(el) : null
      if (!el || (wasOpen && !active)) return
      if (isReducedMotion() || typeof el.animate !== 'function') {
        if (active) active.cancel()
        return
      }
      const interruptedHeight = active ? Number(el.getBoundingClientRect?.().height) : NaN
      if (active) active.cancel()

      const startHeight = Number.isFinite(interruptedHeight) && interruptedHeight >= 0
        ? interruptedHeight
        : 0
      const endHeight = measureCollapseHeight(el)
      if (endHeight <= 0) return

      const prevOverflow = el.style ? el.style.overflow : ''
      const prevOrigin = el.style ? el.style.transformOrigin : ''
      const prevPointer = el.style ? el.style.pointerEvents : ''
      if (el.style) {
        el.style.overflow = 'hidden'
        el.style.transformOrigin = 'top center'
        el.style.pointerEvents = prevPointer
      }
      let finished = false
      const restore = () => {
        if (el.style) {
          el.style.overflow = prevOverflow
          el.style.transformOrigin = prevOrigin
          el.style.pointerEvents = prevPointer
        }
      }
      let anim = null
      const state = {
        direction: 'open',
        cancel() {
          if (finished) return
          finished = true
          try { anim?.cancel?.() } catch {}
          restore()
          if (activeCollapses.get(el) === state) activeCollapses.delete(el)
        },
      }
      activeCollapses.set(el, state)
      try {
        anim = el.animate([
          {
            height: `${startHeight}px`,
            transform: 'translate3d(0, -10px, 0) scale(0.965, 0.72)',
            opacity: 0,
            offset: 0,
            easing: 'cubic-bezier(.22, .9, .32, 1)',
          },
          {
            height: `${round2(endHeight * 1.018)}px`,
            transform: 'translate3d(0, 2px, 0) scale(1.012, 1.028)',
            opacity: 1,
            offset: 0.62,
            easing: 'ease-in-out',
          },
          {
            height: `${round2(endHeight * 0.996)}px`,
            transform: 'translate3d(0, -0.5px, 0) scale(0.997, 0.994)',
            opacity: 1,
            offset: 0.84,
            easing: 'ease-out',
          },
          {
            height: `${endHeight}px`,
            transform: 'none',
            opacity: 1,
            offset: 1,
          },
        ], {
          id: 'fp-collapse-open',
          duration: DISCLOSURE_OPEN_DURATION_MS,
          easing: 'linear',
          fill: 'none',
        })
      } catch {
        state.cancel()
        return
      }
      if (!anim) {
        state.cancel()
        return
      }
      waitAnimation(anim).then(() => {
        if (finished || seqRef.current !== seq) return
        finished = true
        restore()
        if (activeCollapses.get(el) === state) activeCollapses.delete(el)
      })
      return
    }

    if (!present) return
    if (!el || isReducedMotion() || typeof el.animate !== 'function') {
      const active = el ? activeCollapses.get(el) : null
      if (active) active.cancel()
      setPresent(false)
      setExiting(false)
      return
    }

    const active = activeCollapses.get(el)
    const interruptedHeight = active ? Number(el.getBoundingClientRect?.().height) : NaN
    if (active) active.cancel()

    const startHeight = Number.isFinite(interruptedHeight) && interruptedHeight > 0
      ? interruptedHeight
      : measureCollapseHeight(el)
    if (startHeight <= 0) {
      setPresent(false)
      setExiting(false)
      return
    }

    setExiting(true)
    const prevOverflow = el.style ? el.style.overflow : ''
    const prevOrigin = el.style ? el.style.transformOrigin : ''
    const prevPointer = el.style ? el.style.pointerEvents : ''
    if (el.style) {
      el.style.overflow = 'hidden'
      el.style.transformOrigin = 'top center'
      el.style.pointerEvents = 'none'
    }
    let finished = false
    const restore = () => {
      if (el.style) {
        el.style.overflow = prevOverflow
        el.style.transformOrigin = prevOrigin
        el.style.pointerEvents = prevPointer
      }
    }
    let anim = null
    const state = {
      direction: 'close',
      cancel() {
        if (finished) return
        finished = true
        try { anim?.cancel?.() } catch {}
        restore()
        if (activeCollapses.get(el) === state) activeCollapses.delete(el)
      },
    }
    activeCollapses.set(el, state)
    try {
      anim = el.animate([
        {
          height: `${startHeight}px`,
          transform: 'none',
          opacity: 1,
          offset: 0,
          easing: 'ease-out',
        },
        {
          height: `${round2(startHeight * 1.008)}px`,
          transform: 'translate3d(0, -1px, 0) scale(1.004, 1.006)',
          opacity: 0.96,
          offset: 0.16,
          easing: 'cubic-bezier(.38, 0, .72, .18)',
        },
        {
          height: '0px',
          transform: 'translate3d(0, -8px, 0) scale(0.97, 0.76)',
          opacity: 0,
          offset: 1,
        },
      ], {
        id: 'fp-collapse-close',
        duration: DISCLOSURE_CLOSE_DURATION_MS,
        easing: 'linear',
        fill: 'none',
      })
    } catch {
      state.cancel()
      setPresent(false)
      setExiting(false)
      return
    }
    if (!anim) {
      state.cancel()
      setPresent(false)
      setExiting(false)
      return
    }
    waitAnimation(anim).then(() => {
      if (finished || seqRef.current !== seq) return
      finished = true
      restore()
      if (activeCollapses.get(el) === state) activeCollapses.delete(el)
      setPresent(false)
      setExiting(false)
    })
  }, [isOpen, present])

  useEffect(() => () => {
    seqRef.current += 1
    const el = ref.current
    const active = el ? activeCollapses.get(el) : null
    if (active) active.cancel()
  }, [])

  return { present, exiting, ref }
}

export function createJellyCollapse(React) {
  const { createElement: h } = React
  return function JellyCollapse({ open, className = '', style, children, ...props }) {
    const { present, exiting, ref } = useJellyCollapse(React, open)
    if (!present) return null
    const mergedClass = className ? `fp-jelly-collapse ${className}` : 'fp-jelly-collapse'
    const mergedStyle = exiting
      ? { ...(style || {}), pointerEvents: 'none' }
      : style
    return h('div', { ...props, ref, className: mergedClass, style: mergedStyle }, children)
  }
}
