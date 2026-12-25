// Shared confirmation dialog. Pure ES module with no external imports.
export function createConfirmDialog(React, glass) {
  const {createElement: h} = React
  const {Modal, Button} = glass
  return function ConfirmDialog({
    open = false,
    title = '请确认',
    message = '',
    confirmLabel = '确认',
    cancelLabel = '取消',
    danger = false,
    onConfirm,
    onCancel
  }) {
    const cancel = () => { if (onCancel) onCancel() }
    const confirm = () => { if (onConfirm) onConfirm() }
    return h(Modal, {
      className: 'fp-dialog fp-confirm-dialog',
      open: !!open,
      title: h('span', {className: 'fp-confirm-title'}, title || '请确认'),
      closeButton: true,
      dismissible: true,
      onOpenChange: next => { if (!next) cancel() },
      footer: null
    },
      h('p', {className: 'fp-confirm-message'}, message),
      h('div', {className: 'fp-confirm-actions'},
        h(Button, {type: 'button', size: 'md', onClick: cancel}, cancelLabel),
        h(Button, {type: 'button', size: 'md', variant: 'filled',
          className: danger ? 'fp-btn-danger-fill' : undefined, onClick: confirm}, confirmLabel)
      ))
  }
}

export function createConfirmController(React, ConfirmDialog) {
  const {createElement: h, useState, useRef, useCallback} = React
  return function useConfirmDialog() {
    const [request, setRequest] = useState(null)
    const resolver = useRef(null)
    const last = useRef(null)

    const settle = useCallback(value => {
      const resolve = resolver.current
      resolver.current = null
      setRequest(null)
      if (resolve) resolve(value)
    }, [])

    const ask = useCallback(options => new Promise(resolve => {
      const previous = resolver.current
      resolver.current = null
      if (previous) previous(false)
      const next = options || {}
      last.current = next
      resolver.current = resolve
      setRequest(next)
    }), [])

    const handleConfirm = useCallback(() => settle(true), [settle])
    const handleCancel = useCallback(() => settle(false), [settle])
    const pending = request || last.current || {}

    const dialogElement = h(ConfirmDialog, {
      open: !!request,
      title: pending.title,
      message: pending.message,
      confirmLabel: pending.confirmLabel,
      cancelLabel: pending.cancelLabel,
      danger: !!pending.danger,
      onConfirm: handleConfirm,
      onCancel: handleCancel
    })

    return [ask, dialogElement]
  }
}
