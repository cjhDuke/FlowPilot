// Glisse owns press, lens dragging, keyboard selection and the menu morph.
export function createBar(React, glass) {
  const {createElement:h, useRef} = React
  const {Toolbar, ToolbarTitle, Button, Menu, SegmentedControl} = glass
  const views = ['流程','协作','结果'].map((label,i)=>({value:String(i),label}))
  const icon = d => h('svg',{viewBox:'0 0 24 24',fill:'none',stroke:'currentColor',
    strokeWidth:1.7,strokeLinecap:'round',strokeLinejoin:'round','aria-hidden':true},h('path',{d}))
  const toolsIcon = icon('M4 4h16v16H4z M10 4v16 M6.8 8h.5 M6.8 12h.5')
  const saveIcon = icon('M5 3h11l5 5v13H3V3z M8 3v7h8V3 M8 21v-7h8v7')
  const runIcon = icon('M6 3l14 9-14 9z')
  const copyIcon = icon('M8 8h13v13H8z M16 5V3H3v13h2')
  const narrow = matchMedia('(max-width:500px)')
  const detailsIcon = icon('M4 4h16v16H4z M14 4v16 M17 8h.5 M17 12h.5')
  return function StudioBar({title,folded,toggleRail,copy,copying,save,saveDisabled,run,running,runDisabled,
    board,switchView,focus,toggleFocus,command,locked,sample,queue,showQueue,review,results,showResults}) {
    const input=useRef(null)
    const [compact,setCompact]=React.useState(narrow.matches)
    React.useEffect(()=>{
      const resize=()=>setCompact(narrow.matches)
      narrow.addEventListener('change',resize)
      return ()=>narrow.removeEventListener('change',resize)
    },[])
    const more=[]
    if(!sample) more.push(
      {label:'校验工作流',onSelect:()=>command('validate'),disabled:locked},
      {label:'重新加载',onSelect:()=>command('load'),disabled:locked},
      {label:'导入 JSON',onSelect:()=>input.current?.click(),disabled:locked})
    more.push({label:'导出 JSON',onSelect:()=>command('export')},
      {label:focus?'退出专注模式':'专注模式',onSelect:toggleFocus})
    const left=[]
    if (!results) left.push(h(Button,{size:'md',icon:toolsIcon,className:'menu','aria-label':folded?'展开侧栏':'收起侧栏',
      'aria-expanded':!folded,onClick:toggleRail},compact?null:'工具'))
    left.push(h(ToolbarTitle,{title}))
    const right=[]
    if(!results){
      right.push(h(Button,{size:'md',className:'queue-toggle','aria-pressed':queue,'aria-label':queue?'收起详情':'详情',
        icon:compact?detailsIcon:undefined,onClick:showQueue,disabled:review},compact?null:queue?'收起':'详情'),
        h(Menu,{className:'bar-menu','aria-label':'更多操作',items:more}))
      if(sample) right.push(h(Button,{size:'md',variant:'filled',className:'run-action',tint:'#17181c','aria-label':'使用此流程',icon:compact?undefined:copyIcon,loading:copying,onClick:copy},compact?'使用流程':'使用此流程'))
      else right.push(h(Button,{size:'md','aria-label':'保存工作流',title:'保存工作流',disabled:saveDisabled,onClick:save,icon:saveIcon}),
        h(Button,{size:'md',variant:'filled',className:'run-action',tint:'#17181c',icon:compact?undefined:runIcon,loading:running,
          disabled:runDisabled,'aria-label':'运行 · 检查并准备执行',onClick:run},running?'执行中':'运行'))
    }
    return h('header',{className:'top'},
      h(Toolbar,{items:left,className:'tool-name','aria-label':'工作流'}),
      h('div',{className:'switch-slot'},
        h(SegmentedControl,{items:views,value:results?'2':board?'1':'0',size:'lg',className:'studio-switch',
          'aria-label':'工作台视图',onValueChange:next=>{
            if(next==='2'){if(!review)showResults()}
            else switchView(next==='1')
          }})),
      !results && h(Toolbar,{items:right,className:'studio-actions','aria-label':'工作流操作'}),
      !sample && h('input',{ref:input,type:'file',accept:'.json',hidden:true,disabled:locked,'aria-label':'导入 JSON',
        onChange:e=>{const file=e.target.files[0];if(file)command('import',file);e.target.value=''}}))
  }
}
