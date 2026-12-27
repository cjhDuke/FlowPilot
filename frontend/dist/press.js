// A quick tap may start and finish within one frame. Give release its own
// timeline so even those taps show compression. Never delay the actual action.
//
// Glisse's usePress writes inline el.style.scale and el.style.translate, so for
// [class*="lg-"] elements we animate the transform property (preserving any
// non-none base transform). For non-Glisse buttons we keep animating the
// standalone scale property so positioning transforms remain untouched.
const selector =
  'button:enabled, .lg-tab:not([aria-disabled="true"]), [role="button"]:not([aria-disabled="true"]):not(:disabled), .file-action:not(:has(:disabled)), .report-link, details:not(.ma-roster-more,.ma-head-more,.ma-list-actions) > summary'
const excluded =
  ':disabled, [aria-disabled="true"], [data-morphing], .lg-thumb, .lg-segmented .lg-tab, [data-no-jelly], input, textarea'
const blockedInside = '.lg-thumb, [data-no-jelly], input, textarea'
const longRow =
  '.fp-row,.agent-card,.project-card,.tool-btn,.log-row,.step-row,.fp-key,.lg-sidebar-menu-button,details:not(.ma-roster-more,.ma-head-more,.ma-list-actions) > summary'
const smallButton = '.fp-brand, .lg-sheet-close, .close-btn'

const profiles = {
  small: {
    down: [1.07, 0.87],
    duration: 480,
    steps: [
      [1.07, 0.87, 0.08],
      [0.94, 1.09, 0.28],
      [1.032, 0.968, 0.50],
      [0.991, 1.013, 0.70],
      [1.003, 0.998, 0.86],
      [1, 1, 1],
    ],
  },
  regular: {
    down: [1.045, 0.89],
    duration: 460,
    steps: [
      [1.045, 0.89, 0.08],
      [0.962, 1.068, 0.29],
      [1.022, 0.978, 0.51],
      [0.994, 1.009, 0.71],
      [1.002, 0.998, 0.87],
      [1, 1, 1],
    ],
  },
  row: {
    down: [1.016, 0.945],
    duration: 400,
    steps: [
      [1.016, 0.945, 0.08],
      [0.991, 1.024, 0.30],
      [1.005, 0.994, 0.54],
      [0.999, 1.002, 0.78],
      [1, 1, 1],
    ],
  },
}

function safeMatches(el, query) {
  return typeof el?.matches === 'function' && el.matches(query)
}

function findTarget(target) {
  if (!target || typeof target.closest !== 'function') return null
  const el = target.closest(selector)
  if (!el) return null
  if (
    safeMatches(el, excluded) ||
    el.disabled === true ||
    el.hasAttribute?.('disabled') ||
    el.getAttribute?.('aria-disabled') === 'true' ||
    el.hasAttribute?.('data-morphing')
  ) {
    return null
  }
  const blocker = target.closest(blockedInside)
  if (blocker && el.contains?.(blocker)) return null
  return el
}

function getProfile(el) {
  const rect = typeof el.getBoundingClientRect === 'function' ? el.getBoundingClientRect() : null
  if (safeMatches(el, longRow) || (rect && rect.width > 220)) return profiles.row
  if (
    safeMatches(el, smallButton) ||
    (rect && rect.width > 0 && rect.height > 0 && rect.width <= 48 && rect.height <= 48)
  ) {
    return profiles.small
  }
  return profiles.regular
}

function readBaseTransform(el) {
  const value = getComputedStyle(el).transform
  return value && value !== 'none' ? value : ''
}

function toTransform(base, sx, sy) {
  if (sx === 1 && sy === 1) return base || 'none'
  const factor = `scale(${sx}, ${sy})`
  return base ? `${base} ${factor}` : factor
}

function toScale(sx, sy) {
  return sx === 1 && sy === 1 ? '1' : `${sx} ${sy}`
}

function makeFrame(useTransform, base, sx, sy, extra) {
  const frame = useTransform
    ? { transform: toTransform(base, sx, sy) }
    : { scale: toScale(sx, sy) }
  return extra ? { ...frame, ...extra } : frame
}

export function installPressMotion(root) {
  const reduced = matchMedia('(prefers-reduced-motion: reduce)')
  const active = new Map()
  let held = null

  function stop(el) {
    active.get(el)?.cancel()
    active.delete(el)
  }
  function play(el, frames, duration, hold = false) {
    if (typeof el.animate !== 'function') return
    stop(el)
    const animation = el.animate(frames, {
      duration,
      fill: hold ? 'forwards' : 'none',
      easing: 'linear',
      id: 'fp-press',
    })
    if (!animation) return
    active.set(el, animation)
    if (!hold) {
      animation.onfinish = () => {
        if (active.get(el) === animation) active.delete(el)
      }
    }
  }
  function bounce(el, profile, useTransform, base, fromValue) {
    const prop = useTransform ? 'transform' : 'scale'
    const frames = [
      { [prop]: fromValue, offset: 0, easing: 'ease-out' },
      ...profile.steps.map(([sx, sy, offset], idx) => {
        const extra = { offset }
        if (idx === 0) extra.easing = 'cubic-bezier(.18,.68,.37,1)'
        else if (idx < profile.steps.length - 1) extra.easing = 'ease-in-out'
        return makeFrame(useTransform, base, sx, sy, extra)
      }),
    ]
    play(el, frames, profile.duration)
  }
  function press(e) {
    if (reduced.matches || !e.isPrimary || e.button !== 0) return
    const el = findTarget(e.target)
    if (!el) return
    resetHeld()
    stop(el)
    const useTransform = safeMatches(el, '[class*="lg-"]')
    const base = useTransform ? readBaseTransform(el) : ''
    const profile = getProfile(el)
    const prop = useTransform ? 'transform' : 'scale'
    const startValue = useTransform ? toTransform(base, 1, 1) : (getComputedStyle(el).scale || '1')
    held = { el, pointer: e.pointerId, profile, useTransform, base }
    play(
      el,
      [
        { [prop]: startValue, easing: 'ease-out' },
        makeFrame(useTransform, base, profile.down[0], profile.down[1]),
      ],
      85,
      true
    )
  }
  function release(e) {
    if (held?.pointer !== e.pointerId) return
    const { el, profile, useTransform, base } = held
    held = null
    if (!el.isConnected || reduced.matches) return stop(el)
    const computed = getComputedStyle(el)
    const fromValue = useTransform
      ? (computed.transform || toTransform(base, 1, 1))
      : (computed.scale || '1')
    bounce(el, profile, useTransform, base, fromValue)
  }
  function keyboard(e) {
    if (e.detail || reduced.matches) return
    const el = findTarget(e.target)
    if (!el) return
    stop(el)
    const useTransform = safeMatches(el, '[class*="lg-"]')
    const base = useTransform ? readBaseTransform(el) : ''
    const profile = getProfile(el)
    const fromValue = useTransform ? toTransform(base, 1, 1) : '1'
    bounce(el, profile, useTransform, base, fromValue)
  }
  function resetHeld() {
    if (held) stop(held.el)
    held = null
  }
  function cancel() {
    resetHeld()
    active.forEach(animation => animation.cancel())
    active.clear()
  }
  const controller = new AbortController()
  const options = { signal: controller.signal, capture: true }
  root.addEventListener('pointerdown', press, options)
  window.addEventListener('pointerup', release, options)
  window.addEventListener('pointercancel', resetHeld, options)
  window.addEventListener('blur', resetHeld, { signal: controller.signal })
  root.addEventListener('dragstart', resetHeld, options)
  root.addEventListener('click', keyboard, options)
  reduced.addEventListener('change', cancel, options)
  return () => {
    controller.abort()
    cancel()
  }
}
