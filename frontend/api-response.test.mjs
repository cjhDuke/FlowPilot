import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {
  apiErrorMessage,
  installApiErrorResponseGuard,
  normalizeApiErrorResponse,
} from './dist/api-response.js'

test('非 JSON 错误响应转换为包含 HTTP 状态与原文原因的 JSON', async () => {
  const response = new Response('Internal Server Error', {
    status: 500,
    statusText: 'Internal Server Error',
    headers: {'Content-Type': 'text/plain'},
  })

  const normalized = await normalizeApiErrorResponse(response)

  assert.equal(normalized.status, 500)
  assert.equal(normalized.statusText, 'Internal Server Error')
  const payload = await normalized.json()
  assert.match(payload.detail, /HTTP 500 Internal Server Error/)
  assert.match(payload.detail, /Internal Server Error/)
  assert.doesNotMatch(payload.detail, /Unexpected token|not valid JSON/)
})

test('JSON 错误响应保留服务端 detail、状态码和状态文本', async () => {
  const response = new Response(
    JSON.stringify({
      detail: {code: 'github_sync_failed', message: '数据库写入失败'},
    }),
    {
      status: 500,
      statusText: 'Internal Server Error',
      headers: {'Content-Type': 'application/json'},
    },
  )

  const normalized = await normalizeApiErrorResponse(response)

  assert.equal(normalized.status, 500)
  assert.equal(normalized.statusText, 'Internal Server Error')
  assert.deepEqual(await normalized.json(), {
    detail: {code: 'github_sync_failed', message: '数据库写入失败'},
  })
})

test('成功响应不做改写', async () => {
  const response = new Response(JSON.stringify({ok: true}), {status: 200})
  assert.equal(await normalizeApiErrorResponse(response), response)
})

test('结构化 detail 和序列化错误都能提取服务端原因', () => {
  assert.equal(
    apiErrorMessage({
      message: JSON.stringify({
        code: 'github_sync_failed',
        message: '数据库写入失败',
      }),
    }),
    '数据库写入失败',
  )
  assert.equal(
    apiErrorMessage({detail: {message: '远端响应异常'}}),
    '远端响应异常',
  )
  assert.equal(apiErrorMessage(new Error('普通错误')), '普通错误')
})

test('全局 fetch 守卫会返回可解析的失败响应并可恢复原 fetch', async () => {
  const original = async () => new Response('Bad Gateway', {
    status: 502,
    statusText: 'Bad Gateway',
    headers: {'Content-Type': 'text/plain'},
  })
  const target = {fetch: original}
  const restore = installApiErrorResponseGuard(target)

  const guarded = await target.fetch('/api/kanban/github/sync')
  assert.equal(guarded.status, 502)
  const payload = await guarded.json()
  assert.match(payload.detail, /HTTP 502 Bad Gateway/)
  assert.match(payload.detail, /Bad Gateway/)

  restore()
  assert.equal(target.fetch, original)
})

test('页面先安装错误响应守卫，手动同步展示服务端原因与恢复数量', () => {
  const html = readFileSync(new URL('./dist/index.html', import.meta.url), 'utf8')
  const guardIndex = html.indexOf('/api-response.js')
  const entryIndex = html.indexOf('/assets/index-')
  assert.ok(guardIndex > 0)
  assert.ok(entryIndex > guardIndex)

  const source = readFileSync(new URL('./dist/kanban.js', import.meta.url), 'utf8')
  assert.match(source, /apiErrorMessage\(problem\)/)
  assert.match(source, /result\.restored/)
})
