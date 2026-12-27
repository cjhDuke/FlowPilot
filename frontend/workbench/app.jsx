import React, {useState, useEffect, useLayoutEffect, useRef} from 'react'
import * as runtime from 'react/jsx-runtime'
import * as dom from 'react-dom'
import {createRoot} from 'react-dom/client'
import {createGlisse} from '/vendor/glisse.js'
import {paintSky} from '/sky.js'
import {installPressMotion} from '/press.js'
import {installDisclosureMotion, installOriginTracker} from '/sheet-motion.js'
import {Workbench} from './workbench-s1.jsx'

const {Glass, Button} = createGlisse(React, runtime, dom)
const main = document.querySelector('main')
const embedded = new URLSearchParams(location.search).get('embedded') === '1'
if (embedded) {
  document.documentElement.classList.add('is-embedded')
  document.body.classList.add('is-embedded')
} else {
  paintSky(document.querySelector('.fp-sky'))
}
installPressMotion(document.body)
installOriginTracker(document)
installDisclosureMotion(document)

const examples = [
  {id: 18, title: '按项目记住运行历史的筛选条件', status: '待验收',
    goal: '按状态筛选运行记录，重启后恢复每个项目上次的选择，保留旧记录。',
    file: 'history.js', before: "const key = 'run-filter'", after: "const key = 'run-filter:' + project.id",
    checks: ['两个项目分别保留选择', '重启后恢复筛选条件', '旧运行记录保持不变']},
  {id: 17, title: '修复窄屏下报告标题溢出', status: '检查失败',
    goal: '让长标题在小屏幕上完整换行，保留下载入口。',
    file: 'report.css', before: 'white-space: nowrap', after: 'white-space: normal',
    checks: ['桌面报告可下载', '窄屏长文件名仍超出边界']},
  {id: 16, title: '为上传失败补充文件格式提示', status: '已接受',
    goal: '文件类型不受支持时显示可上传的格式。',
    file: 'upload.js', before: "show('上传失败')", after: "show('请上传 TXT、Markdown、PDF、DOCX 或 PPTX')",
    checks: ['支持的文件可正常上传', '旧版文档显示格式提示']}
]
const icons = {
  branch: '<circle cx="6" cy="5" r="2.5"/><circle cx="18" cy="8" r="2.5"/><circle cx="6" cy="19" r="2.5"/><path d="M6 8v8m0-1q12 0 12-4"/>',
  check: '<circle cx="12" cy="12" r="9"/><path d="m8 12 3 3 5-6"/>',
  fail: '<circle cx="12" cy="12" r="9"/><path d="M12 7v6m0 3v.1"/>',
  draft: '<path d="M4 20h4L21 7l-4-4L4 16zM14 6l4 4"/>'
}
const svg = key => '<svg aria-hidden="true" viewBox="0 0 24 24" class="icon">' + icons[key] + '</svg>'
function state(task) {
  return ({'已接受':'check', '检查失败':'fail', '待验收':'branch'})[task.status] || 'draft'
}
function Icon({name}) {
  return <span className="symbol" dangerouslySetInnerHTML={{__html:svg(name)}} />
}
function goHome() { location.hash = 'local' }

function DemoDetail({task, decide}) {
  const failed = task.status === '检查失败'
  const review = task.status === '待验收' || failed
  return <div className="fp-detail">
    <Button onClick={goHome} size="md" className="back">‹　返回代码工作台</Button>
    <article className={state(task)}>
      <Glass className="sheet" aria-hidden="true"/>
      <div className="project">FlowPilot　#{task.id} <span className="status">{task.status}</span></div>
      <h1>{task.title}</h1>
      <p className="goal">{task.goal}</p>
      {task.file && <>
        <h2>变更成果 <small>示例 v1</small></h2>
        <div className="diff"><strong>{task.file}</strong><code>− {task.before}</code><code>+ {task.after}</code></div>
      </>}
      <aside>
        {review ? <div className="choices">
          <Button onClick={() => decide('已退回')}>退回修正</Button>
          <Button variant="filled" disabled={failed} onClick={() => decide('已接受')}>模拟接受变更</Button>
        </div> : <Button onClick={goHome}>返回</Button>}
      </aside>
    </article>
  </div>
}

function App() {
  const [tasks, setTasks] = useState(examples)
  const [hash, setHash] = useState(location.hash)
  useEffect(() => {
    const update = () => setHash(location.hash)
    window.addEventListener('hashchange', update)
    return () => window.removeEventListener('hashchange', update)
  }, [])
  const demoTask = tasks.find(t => '#' + t.id === hash)
  useLayoutEffect(() => {
    main.focus({preventScroll:true})
    scrollTo(0, 0)
  }, [hash])
  function decide(status) {
    if (status === '已接受' && demoTask?.status !== '待验收') return
    setTasks(tasks.map(t => t === demoTask ? {...t, status} : t))
  }
  if (hash === '#demo' || demoTask) {
    return <DemoDetail task={demoTask || examples[0]} decide={decide}/>
  }
  const initialTaskId = hash.startsWith('#wt:') ? decodeURIComponent(hash.slice(4)) : ''
  return <Workbench initialTaskId={initialTaskId} onHome={goHome} embedded={embedded}/>
}

const brand = document.querySelector('.brand')
if (brand) brand.onclick = goHome
const navGlass = document.querySelector('#nav-glass')
createRoot(main).render(<>
  {!embedded && navGlass ? dom.createPortal(<Glass aria-hidden="true"/>, navGlass) : null}
  <App/>
</>)
