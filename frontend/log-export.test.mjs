import {build} from 'esbuild'
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {readFile} from 'node:fs/promises'
import {join} from 'node:path'
import {
  formatByteSize,
  maskedLogFilename,
  moduleIdsWithLogs,
  previewExcerpt,
  previewMatchesSelection,
  saveMaskedLogs,
  sumIncludedCount,
} from './dist/log-export.js'

const frontend = import.meta.dirname
const dist = join(frontend, 'dist')

test('log-export.js 可被 esbuild 解析', async () => {
  const result = await build({
    entryPoints: [join(dist, 'log-export.js')],
    bundle: true,
    write: false,
    format: 'esm',
    logLevel: 'silent',
  })
  assert.ok(result.outputFiles?.[0]?.text)
})

test('Shell 导入并渲染桌面与移动端日志导出入口', async () => {
  const shell = await readFile(join(dist, 'shell.js'), 'utf8')
  const css = await readFile(join(dist, 'shell.css'), 'utf8')
  assert.match(shell, /import \{createLogExport\} from '\.\/log-export\.js'/)
  assert.match(shell, /const LogExport=createLogExport\(React,animatedGlass,workbenchRequest\)/)
  assert.match(shell, /const logExportBtn = btn\(mobile \? null : '导出日志', openLogExport, \{[\s\S]*?icon:icon\('download'\)[\s\S]*?title:'导出脱敏日志', 'aria-label':'导出脱敏日志'/)
  assert.match(shell, /h\(SidebarFooter,null,accountBtn,guideBtn,logExportBtn,settingsBtn\)/)
  assert.match(shell, /if\(mobile\) return h\('header',\{className:'mobile-nav'\},brand,\s*h\('div',\{ref:strip,className:'mobile-pages'\},h\(TabBar,\{\.\.\.nav,items:mobilePages(?:,\.\.\.mobileWarmProps)?\}\)\),\s*projectBtn,accountBtn,logExportBtn,settingsBtn\)/)
  assert.match(shell, /const \[settingsOpen, setSettingsOpen\] = useState\(false\)[\s\S]*?const \[logExportOpen, setLogExportOpen\] = useState\(false\)/)
  assert.match(shell, /h\(LogExport, \{\s*open: logExportOpen,\s*onClose: \(\) => setLogExportOpen\(false\),\s*\}\)/)
  assert.match(css, /\.mobile-nav\{[^}]*grid-template-columns:40px minmax\(0,1fr\) repeat\(4,32px\)/)
  assert.match(css, /@media\(max-width:355px\)\{\.mobile-nav \.fp-brand\{display:none\}\.mobile-nav\{grid-template-columns:minmax\(0,1fr\) repeat\(4,32px\)\}\}/)
})

test('日志组件使用三个 logs API 路径且不使用原生 select', async () => {
  const source = await readFile(join(dist, 'log-export.js'), 'utf8')
  assert.match(source, /modules: '\/maintenance\/logs\/modules'/)
  assert.match(source, /preview: '\/maintenance\/logs\/preview'/)
  assert.match(source, /export: '\/maintenance\/logs\/export'/)
  assert.doesNotMatch(source, /(?:createElement|h)\(\s*['"]select['"]/)
  assert.doesNotMatch(source, /\bglass\.Select\b/)
  assert.doesNotMatch(source, /<select\b/)
  assert.match(source, /label: String\(item\.label \|\| item\.id\)/)
  assert.match(source, /description: String\(item\.description \|\| ''\)/)
  assert.match(source, /type: 'checkbox'/)
  assert.match(source, /'全选'/)
  assert.match(source, /'仅选有日志'/)
  assert.match(source, /'刷新'/)
})

test('预览前不得导出且预览内容限制在 4000 字符', async () => {
  const source = await readFile(join(dist, 'log-export.js'), 'utf8')
  assert.match(source, /const PREVIEW_CHAR_LIMIT = 4000/)
  assert.match(source, /const canExport = previewCurrent && !catalogLoading && !previewing && !exporting/)
  assert.match(source, /if \(!canExport \|\| !preview\) return/)
  assert.match(source, /previewExcerpt\(result\.json_text, PREVIEW_CHAR_LIMIT\)/)
  assert.match(source, /preview\.jsonExcerpt/)
  assert.match(source, /'生成脱敏预览'/)
  assert.match(source, /'导出脱敏日志 \(\.json\)'/)
  assert.match(source, /role: 'alert',\s*'aria-live': 'assertive'/)
  assert.match(source, /'aria-live': 'polite'/)
})

test('导出逻辑格式化 JSON 并通过 Blob 触发下载', async () => {
  const source = await readFile(join(dist, 'log-export.js'), 'utf8')
  assert.match(source, /new Blob\(\[jsonText\], \{type: 'application\/json;charset=utf-8'\}\)/)
  assert.match(source, /urlApi\.createObjectURL\(blob\)/)
  assert.match(source, /link\.download = filename/)
  assert.match(source, /link\.click\(\)/)

  const events = []
  let scheduled = null
  const documentRef = {
    createElement(tagName) {
      return {
        tagName,
        style: {},
        click() {
          events.push(['click', this.download])
        },
        remove() {
          events.push(['remove', this.download])
        },
      }
    },
    body: {
      appendChild(node) {
        events.push(['append', node.download])
      },
    },
  }
  const urlApi = {
    createObjectURL(blob) {
      assert.ok(blob instanceof Blob)
      events.push(['blob', blob.size])
      return 'blob:masked-logs'
    },
    revokeObjectURL(url) {
      events.push(['revoke', url])
    },
  }
  const saved = saveMaskedLogs({
    format: 'flowpilot-masked-logs-v1',
    generated_at: '2026-12-28T03:04:05.678Z',
    modules: [],
  }, {
    documentRef,
    urlApi,
    schedule(callback) {
      scheduled = callback
    },
  })
  assert.equal(saved.filename, 'flowpilot-masked-logs-20261228T030405Z.json')
  assert.deepEqual(events.map(([type]) => type), ['blob', 'append', 'click', 'remove'])
  assert.ok(events[0][1] > 0)
  assert.equal(events[1][1], saved.filename)
  scheduled()
  assert.deepEqual(events.at(-1), ['revoke', 'blob:masked-logs'])
})

test('日志辅助函数按有日志模块默认选择并校验预览归属', () => {
  assert.equal(
    maskedLogFilename('2026-12-28T03:04:05.678Z'),
    'flowpilot-masked-logs-20261228T030405Z.json',
  )
  assert.equal(formatByteSize(0), '0 B')
  assert.equal(formatByteSize(1536), '1.5 KB')
  assert.equal(formatByteSize(8 * 1024 * 1024), '8.0 MB')
  assert.deepEqual(previewExcerpt('abcdef', 3), {
    text: 'abc',
    truncated: true,
    totalLength: 6,
  })
  const modules = [
    {id: 'main_agent', count: 4},
    {id: 'git', count: 0},
    {id: 'changes', count: 2},
  ]
  assert.deepEqual(moduleIdsWithLogs(modules), ['main_agent', 'changes'])
  assert.equal(moduleIdsWithLogs(modules.filter(item => item.count === 0)).length, 0)
  assert.equal(sumIncludedCount([{included_count: 2}, {included_count: 5}]), 7)
  const preview = {
    modules: [{id: 'main_agent', included_count: 2}],
    selectionKey: 'changes|main_agent',
  }
  assert.equal(previewMatchesSelection(preview, ['main_agent', 'changes']), true)
  assert.equal(previewMatchesSelection(preview, ['main_agent']), false)
  assert.equal(previewMatchesSelection(null, ['main_agent']), false)
})
