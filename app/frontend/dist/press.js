// A quick tap may start and finish within one frame. Give release its own
// timeline so even those taps show compression. Never delay the actual action.
const selector = 'button:enabled:not([class*="lg-"]), .file-action:not(:has(:disabled)), .report-link'
const longRow = '.fp-row,.agent-card,.project-card,.tool-btn,.log-row,.step-row'

export function installPressMotion(root) {
  const reduced = matchMedia('(prefers-reduced-motion: reduce)')
  const active = new Map()
  let held = null

  function stop(el) {
    active.get(el)?.cancel()
    active.delete(el)
  }
  function play(el, frames, duration, hold = false) {
    stop(el)
    const animation = el.animate(frames, {
      duration, fill: hold ? 'forwards' : 'none', easing: 'linear', id: 'fp-press'
    })
    active.set(el, animation)
    if (!hold) animation.onfinish = () => {
      if (active.get(el) === animation) active.delete(el)
    }
  }
  function press(e) {
    if (reduced.matches || !e.isPrimary || e.button !== 0) return
    const el = e.target.closest(selector)
    if (!el) return
    resetHeld()
    const row = el.matches(longRow)
    const down = row ? '.986 .94' : '.91 .84'
    held = {el, pointer: e.pointerId, row, down}
    play(el, [{scale:getComputedStyle(el).scale, easing:'ease-out'}, {scale:down}], 85, true)
  }
  function bounce(el, row, down, from) {
    play(el, [
      {scale:from, offset:0, easing:'ease-out'},
      {scale:down, offset:.08, easing:'cubic-bezier(.18,.68,.37,1)'},
      {scale:row ? '1.003 1.024' : '1.055 1.105', offset:.31, easing:'ease-in-out'},
      {scale:row ? '.998 .992' : '.981 .96', offset:.54, easing:'ease-in-out'},
      {scale:row ? '1 1.003' : '1.008 1.016', offset:.75, easing:'ease-in-out'},
      {scale:'1', offset:1}
    ], row ? 390 : 460)
  }
  function release(e) {
    if (held?.pointer !== e.pointerId) return
    const {el, row, down} = held
    held = null
    if (!el.isConnected || reduced.matches) return stop(el)
    bounce(el, row, down, getComputedStyle(el).scale)
  }
  function keyboard(e) {
    if (e.detail || reduced.matches) return
    const el = e.target.closest(selector)
    if (el) {
      const row = el.matches(longRow)
      bounce(el, row, row ? '.986 .94' : '.91 .84', '1')
    }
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
  const options = {signal:controller.signal, capture:true}
  root.addEventListener('pointerdown',press,options)
  window.addEventListener('pointerup',release,options)
  window.addEventListener('pointercancel',resetHeld,options)
  window.addEventListener('blur',resetHeld,{signal:controller.signal})
  root.addEventListener('dragstart',resetHeld,options)
  root.addEventListener('click',keyboard,options)
  reduced.addEventListener('change',cancel,options)
  return () => { controller.abort(); cancel() }
}
