const LOG_API_PATHS = Object.freeze({
  modules: '/maintenance/logs/modules',
  preview: '/maintenance/logs/preview',
  export: '/maintenance/logs/export',
})

const PREVIEW_CHAR_LIMIT = 4000

export function maskedLogFilename(value = new Date()) {
  const parsed = value instanceof Date ? value : new Date(value)
  const date = Number.isFinite(parsed.getTime()) ? parsed : new Date()
  const stamp = date.toISOString().replace(/\.\d{3}Z$/, 'Z').replace(/[-:]/g, '')
  return `flowpilot-masked-logs-${stamp}.json`
}

export function formatByteSize(value) {
  const bytes = Number(value)
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 B'
  if (bytes < 1024) return `${Math.round(bytes)} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(bytes < 10 * 1024 ? 1 : 0)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(bytes < 10 * 1024 * 1024 ? 1 : 0)} MB`
}

export function formatLatestTime(value) {
  if (!value) return '暂无日志'
  const raw = String(value).trim()
  if (!raw) return '暂无日志'
  const normalized = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(raw)
    ? raw
    : `${raw.replace(' ', 'T')}Z`
  const date = new Date(normalized)
  if (!Number.isFinite(date.getTime())) return raw
  return new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).format(date)
}

export function previewExcerpt(value, limit = PREVIEW_CHAR_LIMIT) {
  const text = typeof value === 'string' ? value : String(value ?? '')
  const safeLimit = Math.max(0, Math.floor(Number(limit) || 0))
  let end = Math.min(text.length, safeLimit)
  if (end > 0 && end < text.length) {
    const code = text.charCodeAt(end - 1)
    if (code >= 0xD800 && code <= 0xDBFF) end -= 1
  }
  return {text: text.slice(0, end), truncated: end < text.length, totalLength: text.length}
}

export function moduleIdsWithLogs(modules) {
  return (Array.isArray(modules) ? modules : [])
    .filter(module => module && typeof module.id === 'string' && Number(module.count) > 0)
    .map(module => module.id)
}

export function previewMatchesSelection(preview, selected) {
  if (!preview || !Array.isArray(preview.modules) || preview.modules.length === 0) return false
  if (!Array.isArray(selected) || selected.length === 0) return false
  return preview.selectionKey === selectionKey(selected)
}

export function sumIncludedCount(modules) {
  return (Array.isArray(modules) ? modules : []).reduce((total, module) => {
    const count = Number(module?.included_count)
    return total + (Number.isFinite(count) && count > 0 ? Math.floor(count) : 0)
  }, 0)
}

export function buildMaskedLogDownload(exported) {
  if (!exported || typeof exported !== 'object' || Array.isArray(exported)) {
    throw new Error('导出接口未返回有效的 JSON 对象。')
  }
  return {
    filename: maskedLogFilename(exported.generated_at),
    jsonText: JSON.stringify(exported, null, 2),
    mimeType: 'application/json;charset=utf-8',
  }
}

export function triggerJsonDownload(jsonText, filename, options = {}) {
  const documentRef = options.documentRef ?? globalThis.document
  const urlApi = options.urlApi ?? globalThis.URL
  const schedule = options.schedule ?? globalThis.setTimeout
  if (!documentRef || !urlApi) throw new Error('当前环境无法创建浏览器下载。')
  const blob = new Blob([jsonText], {type: 'application/json;charset=utf-8'})
  const url = urlApi.createObjectURL(blob)
  const link = documentRef.createElement('a')
  link.href = url
  link.download = filename
  link.style.display = 'none'
  documentRef.body.appendChild(link)
  link.click()
  link.remove()
  schedule(() => urlApi.revokeObjectURL(url), 0)
  return {filename, size: blob.size}
}

export function saveMaskedLogs(exported, options = {}) {
  const download = buildMaskedLogDownload(exported)
  return triggerJsonDownload(download.jsonText, download.filename, options)
}

function selectionKey(ids) {
  return [...new Set(ids || [])].sort().join('|')
}

function normalizeModuleList(items) {
  if (!Array.isArray(items)) return []
  const seen = new Set()
  const modules = []
  for (const item of items) {
    if (!item || typeof item.id !== 'string' || !item.id || seen.has(item.id)) continue
    seen.add(item.id)
    const count = Number(item.count ?? item.total_count)
    modules.push({
      id: item.id,
      label: String(item.label || item.id),
      description: String(item.description || ''),
      count: Number.isFinite(count) && count > 0 ? Math.floor(count) : 0,
      latest: item.latest ? String(item.latest) : '',
    })
  }
  return modules
}

function normalizePreviewModules(items) {
  if (!Array.isArray(items)) return []
  return items.map(item => {
    const total = Number(item?.total_count)
    const included = Number(item?.included_count)
    return {
      id: String(item?.id || ''),
      label: String(item?.label || item?.id || ''),
      total_count: Number.isFinite(total) && total > 0 ? Math.floor(total) : 0,
      included_count: Number.isFinite(included) && included > 0 ? Math.floor(included) : 0,
      truncated: Boolean(item?.truncated),
    }
  })
}

function logLimitsCopy(limits) {
  if (!limits || typeof limits !== 'object') return ''
  const parts = []
  const entries = Number(limits.entries_per_source)
  if (Number.isFinite(entries) && entries > 0) {
    parts.push(`每个来源最多 ${Math.floor(entries).toLocaleString('zh-CN')} 条`)
  }
  const maxBytes = Number(limits.max_bytes)
  if (Number.isFinite(maxBytes) && maxBytes > 0) {
    parts.push(`单文件上限 ${formatByteSize(maxBytes)}`)
  }
  return parts.join(' · ')
}

function errorMessage(problem, fallback) {
  const detail = problem?.detail
  const candidate = typeof detail === 'string'
    ? detail
    : detail && typeof detail === 'object'
      ? detail.message
      : problem?.message || problem
  const text = typeof candidate === 'string' ? candidate.trim() : ''
  return text || fallback
}

export function createLogExport(React, glass, request) {
  const {createElement: h, useCallback, useEffect, useRef, useState} = React
  const {Button, Modal} = glass

  return function LogExportDialog({open, onClose}) {
    const [modules, setModules] = useState([])
    const [limits, setLimits] = useState(null)
    const [selected, setSelected] = useState([])
    const [catalogLoading, setCatalogLoading] = useState(false)
    const [previewing, setPreviewing] = useState(false)
    const [exporting, setExporting] = useState(false)
    const [preview, setPreview] = useState(null)
    const [catalogError, setCatalogError] = useState('')
    const [actionError, setActionError] = useState('')
    const [status, setStatus] = useState('')
    const catalogSeq = useRef(0)
    const previewSeq = useRef(0)
    const exportSeq = useRef(0)

    const loadCatalog = useCallback(async selectDefault => {
      const seq = ++catalogSeq.current
      previewSeq.current += 1
      exportSeq.current += 1
      setCatalogLoading(true)
      setCatalogError('')
      setActionError('')
      setStatus('')
      setPreview(null)
      try {
        const data = await request(LOG_API_PATHS.modules)
        if (seq !== catalogSeq.current) return
        const next = normalizeModuleList(data?.modules)
        const available = new Set(next.map(item => item.id))
        setModules(next)
        setLimits(data?.limits || null)
        setSelected(current => selectDefault
          ? moduleIdsWithLogs(next)
          : current.filter(id => available.has(id)))
      } catch (problem) {
        if (seq !== catalogSeq.current) return
        setModules([])
        setLimits(null)
        setSelected([])
        setCatalogError(errorMessage(problem, '无法读取日志模块目录，请稍后重试。'))
      } finally {
        if (seq === catalogSeq.current) setCatalogLoading(false)
      }
    }, [request])

    useEffect(() => {
      if (!open) return undefined
      setModules([])
      setLimits(null)
      setSelected([])
      setPreview(null)
      setCatalogError('')
      setActionError('')
      setStatus('')
      setCatalogLoading(false)
      setPreviewing(false)
      setExporting(false)
      loadCatalog(true)
      return () => {
        catalogSeq.current += 1
        previewSeq.current += 1
        exportSeq.current += 1
      }
    }, [open, loadCatalog])

    const busy = catalogLoading || previewing || exporting
    const previewCurrent = previewMatchesSelection(preview, selected)
    const canPreview = selected.length > 0 && !busy
    const canExport = previewCurrent && !catalogLoading && !previewing && !exporting
    const hasLogs = modules.some(item => item.count > 0)
    const limitCopy = logLimitsCopy(limits)

    function invalidatePreview() {
      previewSeq.current += 1
      exportSeq.current += 1
      setPreview(null)
      setActionError('')
      setStatus('')
    }

    function applySelection(next) {
      if (busy) return
      setSelected(next)
      invalidatePreview()
    }

    function toggleModule(id) {
      if (busy) return
      applySelection(selected.includes(id)
        ? selected.filter(item => item !== id)
        : [...selected, id])
    }

    function selectAll() {
      if (busy) return
      applySelection(modules.map(item => item.id))
    }

    function selectWithLogs() {
      if (busy) return
      applySelection(moduleIdsWithLogs(modules))
    }

    function refreshCatalog() {
      if (busy) return
      loadCatalog(modules.length === 0)
    }

    async function generatePreview() {
      if (!canPreview) return
      const requestModules = [...selected]
      const seq = ++previewSeq.current
      setPreviewing(true)
      setActionError('')
      setStatus('正在生成脱敏预览…')
      try {
        const result = await request(LOG_API_PATHS.preview, {
          method: 'POST',
          body: JSON.stringify({modules: requestModules}),
        })
        if (seq !== previewSeq.current) return
        if (!result || typeof result !== 'object' || Array.isArray(result)
            || typeof result.json_text !== 'string' || !Array.isArray(result.modules)) {
          throw new Error('服务端未返回有效的预览结果。')
        }
        const excerpt = previewExcerpt(result.json_text, PREVIEW_CHAR_LIMIT)
        const previewModules = normalizePreviewModules(result.modules)
        setPreview({
          modules: previewModules,
          moduleCount: requestModules.length,
          includedCount: sumIncludedCount(result.modules),
          redactedCount: Math.max(0, Number(result.redacted_count) || 0),
          sizeBytes: Math.max(0, Number(result.size_bytes) || 0),
          truncated: Boolean(result.truncated),
          generatedAt: result.generated_at || '',
          jsonExcerpt: excerpt.text,
          excerptTruncated: excerpt.truncated,
          jsonLength: excerpt.totalLength,
          selectionKey: selectionKey(requestModules),
        })
        setStatus('预览已生成，确认内容后可导出脱敏日志。')
      } catch (problem) {
        if (seq !== previewSeq.current) return
        setPreview(null)
        setStatus('')
        setActionError(errorMessage(problem, '生成脱敏预览失败，请稍后重试。'))
      } finally {
        if (seq === previewSeq.current) setPreviewing(false)
      }
    }

    async function exportLogs() {
      if (!canExport || !preview) return
      const requestModules = [...selected]
      const seq = ++exportSeq.current
      setExporting(true)
      setActionError('')
      setStatus('正在生成并下载脱敏日志…')
      try {
        const exported = await request(LOG_API_PATHS.export, {
          method: 'POST',
          body: JSON.stringify({modules: requestModules}),
        })
        if (seq !== exportSeq.current) return
        const saved = saveMaskedLogs(exported)
        if (seq !== exportSeq.current) return
        setStatus(`已下载 ${saved.filename}。`)
      } catch (problem) {
        if (seq !== exportSeq.current) return
        setStatus('')
        setActionError(errorMessage(problem, '导出脱敏日志失败，请稍后重试。'))
      } finally {
        if (seq === exportSeq.current) setExporting(false)
      }
    }

    function moduleRow(module) {
      const checked = selected.includes(module.id)
      return h('label', {
        key: module.id,
        className: 'log-export-module'
          + (checked ? ' is-selected' : '')
          + (module.count > 0 ? '' : ' is-empty'),
      },
        h('input', {
          type: 'checkbox',
          checked,
          disabled: busy,
          onChange: () => toggleModule(module.id),
        }),
        h('span', {className: 'log-export-module-copy'},
          h('strong', {className: 'log-export-module-name'}, module.label),
          module.description && h('span', {
            className: 'log-export-module-description',
          }, module.description)),
        h('span', {className: 'log-export-module-meta'},
          h('span', {className: 'log-export-module-count'},
            `${module.count.toLocaleString('zh-CN')} 条`),
          h('span', {className: 'log-export-module-latest'},
            module.latest
              ? h('time', {dateTime: module.latest, title: module.latest},
                `最近 ${formatLatestTime(module.latest)}`)
              : '暂无日志')))
    }

    function previewStat(label, value) {
      return h('div', {className: 'log-export-stat'},
        h('dt', null, label),
        h('dd', null, value))
    }

    const footer = h(React.Fragment, null,
      h(Button, {type: 'button', size: 'md', onClick: onClose}, '关闭'),
      h(Button, {
        type: 'button',
        size: 'md',
        onClick: generatePreview,
        loading: previewing,
        disabled: !canPreview,
      }, '生成脱敏预览'),
      h(Button, {
        type: 'button',
        size: 'md',
        variant: 'filled',
        onClick: exportLogs,
        loading: exporting,
        disabled: !canExport,
      }, '导出脱敏日志 (.json)'))

    const content = h('div', {className: 'log-export-content'},
      h('p', {className: 'log-export-intro'},
        '只导出所选模块的运行日志，自动脱敏密钥、Token、私钥和本机用户名路径；不包含聊天正文或凭据。'),
      limitCopy && h('p', {className: 'log-export-limits'}, `导出限制：${limitCopy}`),
      catalogLoading && h('p', {
        className: 'log-export-status',
        role: 'status',
        'aria-live': 'polite',
      }, modules.length ? '正在刷新日志模块…' : '正在读取日志模块…'),
      catalogError && h('p', {
        className: 'log-export-error',
        role: 'alert',
        'aria-live': 'assertive',
      }, catalogError),
      !catalogLoading && !catalogError && modules.length === 0 && h('p', {
        className: 'log-export-empty',
        role: 'status',
        'aria-live': 'polite',
      }, '当前没有可导出的日志模块。'),
      modules.length > 0 && h('section', {
        className: 'log-export-modules-section',
        'aria-labelledby': 'log-export-modules-title',
      },
        h('div', {className: 'log-export-section-head'},
          h('div', {className: 'log-export-section-heading'},
            h('h3', {id: 'log-export-modules-title'}, '选择日志模块'),
            h('span', {className: 'log-export-selected-count'},
              `已选 ${selected.length} / ${modules.length} 个模块`)),
          h('div', {className: 'log-export-toolbar'},
            h(Button, {
              type: 'button',
              size: 'sm',
              disabled: busy,
              onClick: selectAll,
            }, '全选'),
            h(Button, {
              type: 'button',
              size: 'sm',
              disabled: busy || !hasLogs,
              onClick: selectWithLogs,
            }, '仅选有日志'),
            h(Button, {
              type: 'button',
              size: 'sm',
              loading: catalogLoading,
              disabled: busy,
              onClick: refreshCatalog,
            }, '刷新'))),
        !catalogLoading && !hasLogs && h('p', {
          className: 'log-export-empty',
          role: 'status',
          'aria-live': 'polite',
        }, '当前没有可导出的运行日志。产生新的运行记录后，可点击“刷新”重新读取。'),
        h('div', {
          className: 'log-export-module-list',
          role: 'group',
          'aria-label': '日志模块',
        }, ...modules.map(moduleRow)),
        selected.length === 0 && h('p', {className: 'log-export-hint'},
          '请至少选择一个模块后再生成预览。')),
      status && h('p', {
        className: 'log-export-status',
        role: 'status',
        'aria-live': 'polite',
      }, status),
      actionError && h('p', {
        className: 'log-export-error',
        role: 'alert',
        'aria-live': 'assertive',
      }, actionError),
      !preview && modules.length > 0 && selected.length > 0 && !previewing
        && h('p', {className: 'log-export-hint'},
          '点击“生成脱敏预览”，核对摘要和 JSON 内容后再导出。'),
      previewCurrent && h('section', {
        className: 'log-export-preview',
        'aria-labelledby': 'log-export-preview-title',
      },
        h('div', {className: 'log-export-section-head'},
          h('h3', {id: 'log-export-preview-title'}, '脱敏预览'),
          preview.truncated && h('span', {className: 'log-export-badge is-warning'}, '内容已截断')),
        h('dl', {className: 'log-export-preview-stats'},
          previewStat('已选模块', `${preview.moduleCount} 个`),
          previewStat('包含条数', `${preview.includedCount.toLocaleString('zh-CN')} 条`),
          previewStat('文件大小', formatByteSize(preview.sizeBytes)),
          previewStat('自动脱敏', `${preview.redactedCount.toLocaleString('zh-CN')} 次`),
          previewStat('截断状态', preview.truncated ? '已截断' : '未截断')),
        preview.modules.length > 0 && h('p', {className: 'log-export-preview-modules'},
          '模块：' + preview.modules.map(module =>
            `${module.label} ${module.included_count} 条${module.truncated ? '（截断）' : ''}`
          ).join(' · ')),
        preview.includedCount === 0 && h('p', {className: 'log-export-empty'},
          '所选模块目前没有可导出的日志，以下为不含日志记录的结构预览。'),
        h('pre', {
          className: 'log-export-preview-code',
          tabIndex: 0,
          'aria-label': '脱敏日志 JSON 预览',
        }, preview.jsonExcerpt),
        preview.excerptTruncated && h('p', {className: 'log-export-preview-note'},
          `仅预览前 ${PREVIEW_CHAR_LIMIT.toLocaleString('zh-CN')} 个字符，完整内容共 ${preview.jsonLength.toLocaleString('zh-CN')} 个字符。`)))

    return h(Modal, {
      className: 'fp-dialog log-export-dialog',
      open: Boolean(open),
      size: 'lg',
      title: '导出脱敏日志',
      closeButton: true,
      dismissible: true,
      onOpenChange: visible => {
        if (!visible) onClose()
      },
      footer,
    }, content)
  }
}
