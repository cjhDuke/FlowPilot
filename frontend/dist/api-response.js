function errorStatusLabel(response) {
  return `HTTP ${response.status}${response.statusText ? ` ${response.statusText}` : ''}`
}

function responseHeaders(headers, contentType = '') {
  const next = new Headers(headers || {})
  next.delete('content-length')
  next.delete('content-encoding')
  if (contentType) next.set('Content-Type', contentType)
  return next
}

function detailMessage(detail) {
  if (typeof detail === 'string' && detail.trim()) return detail.trim()
  if (detail && typeof detail === 'object' && detail.message) {
    return String(detail.message)
  }
  return ''
}

export function apiErrorMessage(problem) {
  const direct = detailMessage(problem?.detail)
  if (direct) return direct
  const raw = problem?.message ?? problem
  if (typeof raw === 'string') {
    const trimmed = raw.trim()
    if (!trimmed) return String(problem ?? 'Unknown error')
    try {
      const parsed = JSON.parse(trimmed)
      const parsedDetail = detailMessage(parsed?.detail) || detailMessage(parsed)
      if (parsedDetail) return parsedDetail
    } catch {}
    return trimmed
  }
  return detailMessage(raw) || String(problem ?? 'Unknown error')
}

export async function normalizeApiErrorResponse(response) {
  if (!response || response.ok || response.status < 400) return response
  const text = await response.text()
  try {
    JSON.parse(text)
    return new Response(text, {
      status: response.status,
      statusText: response.statusText,
      headers: responseHeaders(response.headers),
    })
  } catch {
    const status = errorStatusLabel(response)
    const reason = String(text || '').trim().slice(0, 500)
      || response.statusText
      || '服务端未返回错误详情'
    return new Response(
      JSON.stringify({detail: `请求失败（${status}）：${reason}`}),
      {
        status: response.status,
        statusText: response.statusText,
        headers: {'Content-Type': 'application/json; charset=utf-8'},
      },
    )
  }
}

export function installApiErrorResponseGuard(target = globalThis) {
  const baseFetch = target?.fetch
  if (typeof baseFetch !== 'function') return () => {}
  target.fetch = async (...args) => normalizeApiErrorResponse(
    await baseFetch.apply(target, args),
  )
  return () => {
    target.fetch = baseFetch
  }
}

if (typeof window !== 'undefined') installApiErrorResponseGuard(window)
