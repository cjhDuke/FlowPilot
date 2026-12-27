import { test } from 'node:test'
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { mkdtemp, mkdir, cp, writeFile, readFile, rm } from 'node:fs/promises'
import { join } from 'node:path'

test('预览仅替换自己的构建目录，损坏的输入或未知文件不会破坏已有页面', async t => {
  const root = await mkdtemp(join(import.meta.dirname, '.build-test-'))
  t.after(() => rm(root, {recursive:true, force:true}))
  const build = join(root, 'scripts/build-workbench.mjs')
  const source = join(root, 'frontend/workbench')
  const dist = join(root, 'frontend/dist')
  const preview = join(dist, 'workbench')
  await mkdir(dist, {recursive:true})
  await cp(join(import.meta.dirname,'../scripts/build-workbench.mjs'), build)
  await cp(join(import.meta.dirname,'workbench'), source, {recursive:true})
  for (const asset of ['vendor', 'fonts', 'sky.js', 'press.js', 'motion.css', 'controls.js', 'documents.js', 'controls.css', 'kanban.js', 'collaboration.css', 'model-profiles.js', 'sheet-motion.js']) {
    await cp(join(import.meta.dirname,'dist',asset), join(dist,asset), {recursive:true})
  }
  await writeFile(join(dist, 'index.html'), 'legacy')
  const run = () => execFileSync(process.execPath, [build], {stdio:'pipe'})
  run()
  await writeFile(join(source,'app.jsx'), 'console.log(2);')
  run()
  assert.equal((await readFile(join(preview,'app.js'), 'utf8')).trim(), 'console.log(2);')
  await writeFile(join(source,'app.jsx'), 'const')
  assert.throws(run, /Build failed/)
  assert.equal((await readFile(join(preview,'app.js'), 'utf8')).trim(), 'console.log(2);')
  await writeFile(join(source,'app.jsx'), 'console.log(3);')
  await writeFile(join(preview,'mine.txt'), 'preserve')
  assert.throws(run, /停止覆盖/)
  assert.equal(await readFile(join(preview,'mine.txt'), 'utf8'), 'preserve')
  assert.equal(await readFile(join(dist,'index.html'), 'utf8'), 'legacy')
})
