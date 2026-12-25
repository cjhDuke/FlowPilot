import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const source = readFileSync(new URL('./dist/kanban.js', import.meta.url), 'utf8')
const styles = readFileSync(new URL('./dist/collaboration.css', import.meta.url), 'utf8')

test('需求看板支持附件上传、删除、图片缩略图和大图查看', () => {
  assert.match(source, /new FormData\(\)/)
  assert.match(source, /\/kanban\/' \+ encodeURIComponent\(targetId\) \+ '\/attachments'/)
  assert.match(source, /onPaste: handleAttachmentPaste/)
  assert.match(source, /clipboardData\?\.items/)
  assert.match(source, /getAsFile\(\)/)
  assert.match(source, /className: 'kanban-card-image'/)
  assert.match(source, /kanban-image-viewer-dialog/)
  assert.match(source, /openAttachmentViewer\(editing, attachmentsItem, '返回编辑'\)/)
  assert.match(source, /btn\(viewer\.returnLabel \|\| '返回'/)
  assert.match(source, /\/attachments\/' \+ encodeURIComponent\(attachment\.id\)/)
  assert.match(source, /\?download=1/)
})

test('需求附件样式覆盖卡片缩略图、上传区和大图预览', () => {
  assert.match(styles, /\.kanban-card-image-grid\{/)
  assert.match(styles, /\.kanban-attachment-box\{/)
  assert.match(styles, /\.kanban-attachment-box\.drag-active\{/)
  assert.match(styles, /\.kanban-image-viewer-stage img\{/)
  assert.match(styles, /\.kanban-image-viewer-thumb\.active\{/)
  assert.match(
    styles,
    /\.kanban-attachment-item button\.kanban-attachment-name\{[^}]*display:block[^}]*width:100%[^}]*text-align:left/,
  )
})
