import {documentTypes,documentHint} from './documents.js'
// Project navigation and the workflow tool palette for the desktop workbench.
export function createRail(React, glass, samples, icons) {
  const {createElement: h, useState} = React
  const {Button, Input, SearchField} = glass
  const {Ml, J3, dh, Q1, Uv, B1, Rl, Bl, D4, O3, Qr, ov, Ov, Qc} = icons
  const toolOrder = ['read','extract','summarize','identify','risk','acceptance','review','report','section','join','prioritize','aggregate']
  const toolGlyph = tool => h(Qr, {tool})

  function Projects({navigation}) {
    const {projects=[], selected, managing, error, choose, manage} = navigation
    const [name, setName] = useState('')
    const [query, setQuery] = useState('')
    const [searching, setSearching] = useState(false)
    const [mode, setMode] = useState('new')
    const selectedProject = projects.find(project => project.id === selected)
    const filtered = projects.filter(project => project.name.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase()))
    const reset = () => { setName(''); setMode('new') }
    const submit = event => {
      event.preventDefault()
      if (!name.trim() || managing) return
      Promise.resolve(manage(mode, name.trim())).then(reset)
    }
    return h('section', {className:'navigation', 'aria-label':'项目导航'},
      h('div', {className:'section-title'}, h('h2', null, '我的项目'),
        h(Button, {size:'sm', className:'rail-icon-action', icon:searching?h(Ml):h(J3), 'aria-label':searching?'收起搜索':'搜索项目', title:searching?'收起搜索':'搜索项目', 'aria-expanded':searching, onClick:()=>{setSearching(!searching);setQuery('')}})),
      searching && h(SearchField, {size:'md', className:'rail-search', 'aria-label':'搜索项目', placeholder:'搜索项目…', autoFocus:true, value:query, onValueChange:setQuery}),
      !searching && mode!=='delete' && h('form', {className:'new-project', onSubmit:submit},
        h(Input, {size:'md', className:'project-input', 'aria-label':mode==='rename'?'新项目名称':'项目名称', value:name, maxLength:100, disabled:managing, onValueChange:setName, placeholder:mode==='rename'?'重命名项目':'新建项目'}),
        h(Button, {type:'submit', size:'md', variant:'filled', className:'project-submit', icon:mode==='rename'?h(dh):h(Q1), 'aria-label':mode==='rename'?'确认重命名':'新建项目', title:mode==='rename'?'确认重命名':'新建项目', disabled:managing||!name.trim()}),
        mode==='rename' && h(Button, {type:'button', size:'sm', icon:h(Ml), className:'rail-icon-action', 'aria-label':'取消重命名', onClick:reset})),
      mode==='delete' && selectedProject && h('div', {className:'delete-check', role:'group', 'aria-label':'确认删除项目'},
        h('p', null, `删除「${selectedProject.name}」和全部运行记录？`),
        h('div', null, h(Button, {size:'sm', destructive:true, disabled:managing, onClick:()=>manage('delete')}, '确认删除'), h(Button, {size:'sm', onClick:reset}, '取消'))),
      error && h('p', {role:'alert'}, error),
      h('div', {className:'projects', 'aria-label':'项目列表'}, filtered.map(project=>h('div', {className:'project-row'+(selected===project.id?' current':''), key:project.id},
        h('button', {className:'project-card', disabled:managing, title:project.name, 'aria-current':selected===project.id?'page':undefined, onClick:()=>choose(project.id)}, h(Uv), h('span', null, project.name)),
        selected===project.id && h(React.Fragment, null,
          h(Button, {size:'sm', className:'rail-icon-action', icon:h(dh), 'aria-label':'重命名', title:'重命名', disabled:managing, onClick:()=>{setSearching(false);setQuery('');setName(project.name);setMode('rename')} }),
          h(Button, {size:'sm', className:'rail-icon-action', icon:h(B1), 'aria-label':'删除项目', title:'删除项目', disabled:managing, onClick:()=>{setMode('delete');setSearching(false);setQuery('')}}))))),
      searching && !filtered.length && h('p', {className:'subtle'}, '没有匹配的项目'),
      h('h3', {className:'section-title rail-example-title'}, '示例工作流'),
      h('div', {className:'examples'}, Object.entries(samples).map(([key, sample])=>{
        const ExampleIcon = key==='team'?Rl:key==='branches'?Bl:key==='course'?D4:O3
        return h('button', {className:'project-card example'+(selected===key?' current':''), key, title:sample.description||sample.name, disabled:managing, 'aria-current':selected===key?'page':undefined, onClick:()=>choose(key)}, h(ExampleIcon), h('span', null, sample.name))
      })))
  }

  return function Rail({navigation, files=[], tools={}, busy, sample, add, onUpload, onDelete, folded, scroll}) {
    const content=React.useRef(null)
    const [animateOpen,setAnimateOpen]=useState(false)
    React.useLayoutEffect(()=>{
      if(folded){setAnimateOpen(true);return}
      // Restore both scroll regions before the new project's first paint.
      const body=content.current
      const list=body.querySelector('.projects')
      body.scrollTop=scroll.current.content
      list.scrollTop=scroll.current.projects
      return ()=>{scroll.current={content:body.scrollTop,projects:list.scrollTop}}
    },[folded,scroll])
    return h('aside', {className:animateOpen?'rail reveal':'rail', 'aria-label':'工作台工具栏'},
      h('div', {className:'rail-content',ref:content},
        h('section', {className:'assets', 'aria-label':'项目文件'},
          h('div', {className:'section-title'}, h('h2', null, '项目文件'), !sample&&h('label', {className:'file-action', title:documentHint}, h(ov), h('span', null, '上传'), h('input', {type:'file', 'aria-label':'上传项目文件', accept:documentTypes, disabled:!!busy, onChange:event=>{const file=event.target.files?.[0];if(file)onUpload(file);event.target.value=''}}))),
          h('div', {className:'files'}, files.map(file=>h('div', {className:'file-row', title:file.name, key:file.id}, file.name.toLowerCase().endsWith('.pdf')?h(Ov):h(Qc), h('span', null, file.name), !sample&&onDelete&&h(Button, {size:'sm', className:'rail-icon-action file-delete', icon:h(B1), 'aria-label':'删除文件 '+file.name, title:'删除文件', disabled:!!busy, onClick:()=>{if(window.confirm(`删除文件「${file.name}」？`))onDelete(file.id)}}))), !files.length&&h('p',{className:'subtle'},'MD · TXT · PDF · DOCX · PPTX'))),
        h(Projects, {navigation}),
        h('section', {className:'palette', 'aria-label':'工具库'},
          h('div', {className:'section-title'}, h('h2', null, '工具库')),
          h('div', {className:'tools'}, toolOrder.filter(key=>tools[key]).map(key=>{
            const tool=tools[key]
            const hint=tool.external?(tool.params.includes('mode')?'可选 DeepSeek':'调用 DeepSeek'):''
            const title=(sample?'点击「使用此流程」后可编辑':'添加'+tool.label)+(hint?' · '+hint:'')
            return h('button', {key, className:'tool-btn', 'aria-label':tool.label, 'aria-description':hint||undefined, title, disabled:!!busy||!!sample, draggable:!sample&&!busy, onDragStart:event=>event.dataTransfer.setData('flow-tool',key), onClick:()=>add(key)},
              toolGlyph(key),h('span', {className:'tool-label'}, tool.label))
          })))))
  }
}
