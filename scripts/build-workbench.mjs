import { readFile, writeFile, rename, rm, mkdtemp, readdir, lstat } from 'node:fs/promises'
import { join, resolve } from 'node:path'
import { createRequire } from 'node:module'
import { build } from 'esbuild'

const frontend = resolve(import.meta.dirname, '../frontend')
const dist = join(frontend, 'dist')
const target = join(dist, 'workbench')
const names = ['index.html', 'app.js', 'style.css', '.flowpilot-preview']
const source = join(frontend, 'workbench')
const shared = ['/vendor/glisse.js', '/sky.js', '/press.js', '/motion.css', '/controls.js', '/documents.js', '/controls.css', '/fonts/InterVariable.woff2', '/kanban.js', '/collaboration.css', '/model-profiles.js', '/sheet-motion.js']
for (const asset of shared) {
  if (!(await lstat(join(dist, asset))).isFile()) throw Error('缺少共享资源 ' + asset)
}
const output = await build({
  entryPoints:[join(source, 'app.jsx')], bundle:true, write:false, format:'esm',
  external:shared, minify:true, legalComments:'inline', logLevel:'silent'
})
const xyflowCss = createRequire(import.meta.url).resolve('@xyflow/react/dist/style.css')
const xtermCss = createRequire(import.meta.url).resolve('@xterm/xterm/css/xterm.css')
const data = [await readFile(join(source, 'index.html'), 'utf8'), output.outputFiles[0].text,
  (await Promise.all([
    readFile(xyflowCss, 'utf8'),
    readFile(xtermCss, 'utf8'),
    ...['style.css', 'checklist.css', 'review.css', 'flow-workbench.css'].map(name => readFile(join(source, name), 'utf8')),
  ])).join('\n')]
for (const name of names.slice(1,3)) {
  if (!data[0].includes('="./' + name + '"')) throw Error('缺少页面引用 ' + name)
}
if ((await lstat(dist)).isSymbolicLink()) throw Error('请使用项目内 dist 目录')
const previous = await lstat(target).catch(e => { if (e.code !== 'ENOENT') throw e })
if (previous) {
  if (!previous.isDirectory() || previous.isSymbolicLink()) throw Error('预览路径异常')
  const entries = await readdir(target, {withFileTypes:true})
  if (!entries.some(e => e.name === names[3]) || entries.some(e => !e.isFile() || !names.includes(e.name)))
    throw Error('预览目录存在非构建文件，停止覆盖')
}
const stage = await mkdtemp(join(dist, '.build-'))
const backup = stage + '-previous'
try {
  data.push('FlowPilot workbench\n')
  for (const [i, name] of names.entries()) await writeFile(join(stage, name), data[i])
  if (previous) await rename(target, backup)
  try { await rename(stage, target) }
  catch (error) {
    if (previous) await rename(backup, target)
    throw error
  }
  if (previous) await rm(backup, {recursive:true})
  console.log('已构建 /workbench/')
} finally {
  await rm(stage, {recursive:true, force:true})
}

// Second build: collab-flow bundle (only when collab-flow sources exist)
const collabEntry = join(frontend, 'collab-flow', 'index.jsx')
const hasCollabFlow = await lstat(collabEntry).then(s => s.isFile()).catch(() => false)
if (hasCollabFlow) {
  try {
    const collabCssPath = join(frontend, 'collab-flow', 'styles.css')
    const collabOutput = await build({
      entryPoints: [collabEntry],
      bundle: true,
      format: 'esm',
      external: ['/sheet-motion.js'],
      minify: true,
      legalComments: 'inline',
      logLevel: 'silent',
      write: false
    })
    const xyflowCssPath = createRequire(import.meta.url).resolve('@xyflow/react/dist/style.css')
    const combinedCss = [
      await readFile(xyflowCssPath, 'utf8'),
      await readFile(collabCssPath, 'utf8')
    ].join('\n')

    await writeFile(join(dist, 'collab-flow.js'), collabOutput.outputFiles[0].text, 'utf8')
    await writeFile(join(dist, 'collab-flow.css'), combinedCss, 'utf8')
    console.log('已成功构建 /frontend/dist/collab-flow.js 与 collab-flow.css')
  } catch (err) {
    console.error('构建 collab-flow 失败:', err)
    process.exit(1)
  }
}
