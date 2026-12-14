import React, {useState, useEffect, useLayoutEffect, useRef} from 'react'
import * as runtime from 'react/jsx-runtime'
import * as dom from 'react-dom'
import {createRoot} from 'react-dom/client'
import {createGlisse} from '/vendor/glisse.js'
import {paintSky} from '/sky.js'
import {installPressMotion} from '/press.js'
import {Workbench} from './workbench-s1.jsx'

const {Glass, Button} = createGlisse(React, runtime, dom)
const main = document.querySelector('main')
paintSky(document.querySelector('.fp-sky'))
installPressMotion(document.body)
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
const plane = `<svg class="plane" aria-hidden="true" viewBox="0 0 320 150">
  <path d="M0 132Q70 152 117 110C170 58 88 58 97 96S178 123 222 63" fill="none" stroke="#739fea" stroke-width="2" stroke-dasharray="5 6"/>
  <path fill="#3474df" d="M152 48 297 7 241 113 215 77 183 96 183 67Z"/>
  <path fill="#97c8ff" d="M152 48 297 7 183 67Z"/>
  <path fill="#1a50b7" d="M183 96 200 75 297 7 183 67Z"/>
  <path fill="#6199ff" d="M200 75 297 7 241 113Z"/>
</svg>`
function state(task) {
  return ({'已接受':'check', '检查失败':'fail', '待验收':'branch'})[task.status] || 'draft'
}

// Only fixed local vector paths enter the SVG markup. Task text is rendered by React.
function Icon({name}) {
  return <span className="symbol" dangerouslySetInnerHTML={{__html:svg(name)}} />
}

function List({tasks, title}) {
  return <>
    <h2>{title} <small>{tasks.length}</small></h2>
    <Glass className="list">
      {tasks.length === 0 && <p>没有待处理的任务</p>}
      {tasks.map(task => <button className={'fp-row row ' + state(task)} key={task.id}
        onClick={() => {location.hash = task.id}}>
        <Icon name={state(task)} /><span className="title">{task.title}</span>
        <span className="status">{task.status}</span><span aria-hidden="true">›</span>
      </button>)}
    </Glass>
  </>
}

function Home({tasks, create}) {
  const field = useRef(null)
  const timer = useRef()
  const [error, warn] = useState(false)
  useEffect(() => () => clearTimeout(timer.current), [])
  function submit(e) {
    e.preventDefault()
    const value = field.current.value.trim()
    if (value) return create(value)
    warn(true)
    field.current.focus()
    clearTimeout(timer.current)
    timer.current = setTimeout(() => warn(false), 5000)
  }
  return <div className="fp-home">
    <section className="intro">
      <span dangerouslySetInnerHTML={{__html:plane}} />
      <div className="project"><Icon name="branch" /> FlowPilot <span>main</span></div>
      <h1>项目任务</h1>
      <button type="button" className="local-entry" onClick={() => {location.hash = 'local'}}>本地仓库　›</button>
      <form className="fp-prompt" onSubmit={submit}>
        <Glass className="prompt-surface" aria-hidden="true"/>
        <textarea ref={field} aria-label="任务目标" maxLength={240} rows={2}
          placeholder="希望在这个项目里完成什么？" onInput={() => warn(false)}
          onKeyDown={e => {
            if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing && e.keyCode !== 229) {
              e.preventDefault()
              if (!e.repeat) e.currentTarget.form.requestSubmit()
            }
          }} />
        <div className="actions">
          <span role="status">{error ? '请先填写任务目标' : '输入目标，预览任务草稿'}</span>
          <Button type="submit" variant="filled" size="lg">＋ 新建任务</Button>
        </div>
      </form>
    </section>
    <List title="待处理" tasks={tasks.filter(t => t.status !== '已接受')} />
    <List title="近期成果" tasks={tasks.filter(t => t.status === '已接受')} />
  </div>
}

const next = {
  '待验收':'核对差异和检查结果，再决定是否接受。',
  '检查失败':'请退回修正。检查未通过，暂时无法接受。',
  '已接受':'已模拟接受，仓库保持不变。',
  '已退回':'等待修正后重新提交。',
  '草稿':'核对目标。演示到此为止，尚未启动执行。'
}
function goHome() { location.hash = '' }

function Detail({task, decide}) {
  const failed = task.status === '检查失败'
  const review = task.status === '待验收' || failed
  return <div className="fp-detail">
    <Button onClick={goHome} size="md" className="back">‹　项目任务</Button>
    <article className={state(task)}>
      <Glass className="sheet" aria-hidden="true"/>
      <div className="project">FlowPilot　#{task.id} <span className="status">{task.status}</span></div>
      <h1>{task.title}</h1>
      <p className="goal">{task.goal || '任务草稿仅在本次预览中保留。'}</p>
      {task.file ? <>
        <h2>变更成果 <small>示例 v1</small></h2>
        <div className="diff"><strong>{task.file}</strong><code>− {task.before}</code><code>+ {task.after}</code></div>
        <h2>检查结果</h2>
        {task.checks.map((label,i) => {
          const result = failed && i === 1 ? 'fail' : 'check'
          return <div key={label} className={'test ' + result}><Icon name={result}/>{label}</div>
        })}
      </> : <><h2>变更成果</h2><p>草稿尚无变更或检查记录。</p></>}
      <aside><div><strong>下一步</strong><p role="status">{next[task.status]}</p></div>
        {review ? <div className="choices">
          <Button onClick={() => decide('已退回')}>退回修正</Button>
          <Button variant="filled" disabled={failed} onClick={() => decide('已接受')}>模拟接受变更</Button>
        </div> : <Button onClick={goHome}>返回首页</Button>}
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
  const current = tasks.find(t => '#' + t.id === hash)
  useLayoutEffect(() => {
    main.focus({preventScroll:true})
    scrollTo(0, 0)
  }, [current])
  function create(title) {
    const id = tasks[0].id + 1
    setTasks([{id, title, status:'草稿'}, ...tasks])
    location.hash = id
  }
  function decide(status) {
    if (status === '已接受' && current.status !== '待验收') return
    setTasks(tasks.map(t => t === current ? {...t,status} : t))
  }
  if (hash === '#demo') {
    return current ? <Detail key={current.id} task={current} decide={decide}/> : <Home tasks={tasks} create={create}/>
  }
  const wtId = hash.startsWith('#wt:') ? decodeURIComponent(hash.slice(4)) : ''
  return <Workbench initialTaskId={wtId} onHome={() => { location.hash = '' }}/>
}

document.querySelector('.brand').onclick = goHome
createRoot(main).render(<>
  {dom.createPortal(<Glass aria-hidden="true"/>, document.querySelector('#nav-glass'))}
  <App/>
</>)
