import {documentTypes,documentHint} from './documents.js'
import {animateClothOpen,animateClothClose,getElementOriginRect} from './sheet-motion.js'

// Use one glass surface for all options. The list lives outside scrolling
// inspectors and retains focus on the trigger while navigating by keyboard.
export function createControls(React, glass, createPortal, ToolIcon) {
  const {createElement:h, useState, useRef, useLayoutEffect, useId} = React
  const {Glass, Button, Input} = glass
  const glyph = path=>h('svg',{viewBox:'0 0 24 24',width:16,height:16,stroke:'currentColor',
    fill:'none',strokeWidth:1.8,strokeLinecap:'round',strokeLinejoin:'round','aria-hidden':true},h('path',{d:path}))
  const closeIcon=glyph('M6 6l12 12M18 6 6 18')
  const trash=glyph('M3 6h18M10 3h4M6 6l1 15h10l1-15M10 10v7m4-7v7')
  const check=glyph('M4 12l5 5L20 6')
  const chevron=glyph('M6 9l6 6 6-6')
  function Choice({items,value,onValueChange,disabled=false,placeholder='请选择','aria-label':label,className='',
    onItemRemove}) {
    const trigger=useRef(null), menu=useRef(null), id=useId(), closeSeq=useRef(0)
    const [index,setIndex]=useState(-1)
    const selected=items.findIndex(item=>item.value===value)
    const locked=disabled||!items.length
    const open=index>=0 && index<items.length && !locked
    const [present,setPresent]=useState(open)
    if(open&&!present)setPresent(true)
    const close=()=>setIndex(-1)
    const show=()=>setIndex(Math.max(selected,0))
    function choose(i){
      close()
      if(items[i].value!==value) onValueChange(items[i].value)
    }
    function keydown(e){
      const key=e.key
      if(key==='Tab'){close();return}
      if(key==='Escape'&&!open)return
      if(open&&key==='Delete'&&onItemRemove&&items[index]?.removable!==false){
        e.preventDefault()
        e.stopPropagation()
        onItemRemove(items[index].value)
        return
      }
      if(!['ArrowDown','ArrowUp','Home','End','Enter',' ','Escape'].includes(key))return
      e.preventDefault()
      e.stopPropagation()
      if(key==='Escape')close()
      else if(key==='Home')setIndex(0)
      else if(key==='End')setIndex(items.length-1)
      else if(!open)show()
      else if(key==='ArrowDown')setIndex(Math.min(index+1,items.length-1))
      else if(key==='ArrowUp')setIndex(Math.max(index-1,0))
      else choose(index)
    }
    useLayoutEffect(()=>{
      if(!open){close();return}
      const control=trigger.current, popup=menu.current
      const place=()=>{
        const r=control.getBoundingClientRect()
        const above=r.top-16, below=innerHeight-r.bottom-16
        const up=below<Math.min(260,popup.scrollHeight)&&above>below
        const width=Math.min(innerWidth-24,Math.max(180,r.width))
        Object.assign(popup.style,{
          width:width+'px',left:Math.max(12,Math.min(innerWidth-width-12,r.left))+'px',
          top:up?'auto':(r.bottom+6)+'px',bottom:up?(innerHeight-r.top+6)+'px':'auto',
          maxHeight:Math.max(40,Math.min(260,up?above:below))+'px',
          transformOrigin:up?'bottom center':'top center'
        })
      }
      const outside=e=>{if(!control.contains(e.target)&&!popup.contains(e.target))close()}
      const scroll=e=>{
        if(popup.contains(e.target))return
        const r=control.getBoundingClientRect()
        const bounds=control.closest('.lg-modal-body,.fp-home,.inspector,.agent-board,.report-text')?.getBoundingClientRect()
        if(r.bottom<Math.max(0,bounds?.top??0)||r.top>Math.min(innerHeight,bounds?.bottom??innerHeight))close()
        else place()
      }
      place()
      animateClothOpen(popup,{mode:'popover',originRect:getElementOriginRect(control)})
      const observer=new ResizeObserver(place)
      observer.observe(control)
      document.addEventListener('pointerdown',outside,true)
      document.addEventListener('focusin',outside,true)
      window.addEventListener('scroll',scroll,true)
      window.addEventListener('resize',place)
      window.addEventListener('blur',close)
      return ()=>{
        observer.disconnect()
        document.removeEventListener('pointerdown',outside,true)
        document.removeEventListener('focusin',outside,true)
        window.removeEventListener('scroll',scroll,true)
        window.removeEventListener('resize',place)
        window.removeEventListener('blur',close)
      }
    },[open])
    useLayoutEffect(()=>{
      const seq=++closeSeq.current
      if(open||!present)return
      const popup=menu.current, control=trigger.current
      if(!popup||typeof popup.animate!=='function'){
        setPresent(false)
        return
      }
      animateClothClose(popup,{mode:'popover',originRect:getElementOriginRect(control),fill:'forwards'}).then(()=>{
        if(closeSeq.current===seq)setPresent(false)
      })
    },[open,present])
    useLayoutEffect(()=>{
      if(!open)return
      // Glass can insert a decorative layer before the option rows.
      const el=menu.current, row=document.getElementById(id+'-'+index)
      const top=row.offsetTop-5, bottom=row.offsetTop+row.offsetHeight+5
      if(top<el.scrollTop)el.scrollTop=top
      else if(bottom>el.scrollTop+el.clientHeight)el.scrollTop=bottom-el.clientHeight
    },[index,open,id])
    const current=items[selected]?.label??placeholder
    return h(React.Fragment,null,
      h(Button,{ref:trigger,type:'button',role:'combobox',
        className:`fp-choice${className ? ` ${className}` : ''}`,size:'md',
        'aria-label':label,'aria-haspopup':'listbox','aria-expanded':open,'aria-controls':open?id:undefined,
        'aria-activedescendant':open?id+'-'+index:undefined,disabled:locked,
        title:current,onKeyDown:keydown,onClick:open?close:show},
        h('span',{className:'choice-value'},h('span',null,current),chevron)),
      present && createPortal(h(Glass,{ref:menu,id,role:'listbox','aria-label':label,className:'fp-options',
        'aria-hidden':!open||undefined,style:!open?{pointerEvents:'none'}:undefined,
        onMouseDown:e=>e.preventDefault()},
        ...items.map(({label:text,value:key,removable=true},i)=>h('div',{
          key,id:id+'-'+i,role:'option','aria-selected':i===selected,'data-highlight':i===index,
          title:onItemRemove&&removable?`${text}（右键移除）`:undefined,
          onContextMenu:onItemRemove&&removable?e=>{
            e.preventDefault()
            e.stopPropagation()
            onItemRemove(key)
          }:undefined,
          onPointerMove:e=>{if(e.pointerType==='mouse' && i!==index)setIndex(i)},
          onClick:()=>choose(i)},
        h('span',{className:'fp-option-label'},text),
        i===selected&&check))),
        // Stay in the native dialog's top layer, outside its scrolling card.
        trigger.current.closest('dialog, [data-fp-overlay], .fp-shell') || document.body))
  }

  // Keep the original wire value so existing workflow files remain editable.
  const modes=[{value:'本地',label:'本地规则'},{value:'DeepSeek',label:'在线模型'}]
  const levels=['全部','高','中','低'].map(value=>({value,label:value}))
  const labels={file_id:'来源文件',heading:'小节标题',title:'报告标题',level:'筛选级别',mode:'协作方式'}
  function UploadButton({onUpload,disabled,bind=false}){
    const picker=useRef(null)
    const label=bind?'上传并选用':'上传文件'
    return h(React.Fragment,null,
      h('input',{hidden:true,type:'file',ref:picker,accept:documentTypes,disabled,
        onChange:e=>{
          const file=e.target.files?.[0]
          e.target.value=''
          if(file)onUpload(file,bind)
        }}),
      h(Button,{type:'button',size:'md',disabled,className:'document-upload',title:documentHint,
        icon:glyph('M12 16V3m-5 5 5-5 5 5M4 14v5a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-5'),
        onClick:()=>picker.current.click()},label))
  }
  function NodeEditor({node,files,busy,sample,close,edit,remove,onUpload}){
    const {tool,label,params}=node.data
    const disabled=busy||sample
    return h('section',{className:'node-properties'},
      h('div',{className:'minor-heading'},h(ToolIcon,{tool}),h('h3',null,label),
        h(Button,{size:'sm',icon:closeIcon,'aria-label':'关闭节点参数',onClick:close})),
      ...Object.entries(params).map(([key,value])=>{
        const name=labels[key]??key
        const props={'aria-label':name,value,disabled,onValueChange:next=>edit(key,next)}
        const items=key==='mode'?modes:key==='level'?levels:key==='file_id'?
          [{value:'',label:'请选择文件'},...files.map(f=>({value:f.id,label:f.name}))]:null
        return h('label',{key},name,items?h(Choice,{...props,items}):h(Input,{...props,size:'md'}))
      }),
      !sample&&tool==='read'&&h(UploadButton,{onUpload,disabled,bind:true}),
      !sample && h('div',{className:'node-actions'},
        h(Button,{size:'md',icon:trash,className:'delete-node',tint:'#ae3036',disabled:busy,onClick:remove},'删除节点')))
  }

  // A technical node ID stays in the workflow. Number only duplicate names.
  function Wire({flow,tools,busy,connect,disconnect}){
    const [edge,setEdge]=useState({source:'',target:''})
    const exists=flow.edges.some(it=>it.source===edge.source&&it.target===edge.target)
    const nodes=flow.nodes.map(n=>({value:n.id,label:n.params.heading||n.params.title||tools[n.tool].label}))
    const items=nodes.map(({label,value},i)=>{
      const same=nodes.filter(n=>n.label===label)
      return {value,label:same.length>1?label+' '+(same.indexOf(nodes[i])+1):label}
    })
    const name=id=>items.find(n=>n.value===id)?.label
    return h('section',{className:'wire'},
      h('h3',{className:'section-title'},'连线编辑'),
      h('form',{onSubmit:e=>{e.preventDefault();connect(edge)}},
        ...['source','target'].map(key=>{
          const label=key==='source'?'起点':'终点'
          return h('label',{key},label,h(Choice,{items,value:edge[key],disabled:busy,placeholder:'选择节点',
            'aria-label':label,onValueChange:value=>setEdge({...edge,[key]:value})}))
        }),
        h(Button,{type:'submit',size:'md',disabled:busy||!edge.source||!edge.target||exists},exists?'连线已存在':'添加连线')),
      ...flow.edges.map(({source,target},i)=>{
        const text=name(source)+' → '+name(target)
        return h('div',{key:i,className:'wire-connection'},h('span',null,text),
          h(Button,{icon:closeIcon,size:'sm',disabled:busy,'aria-label':'删除连线 '+text,title:'删除此连线',onClick:()=>disconnect(i)}))
      }))
  }
  return {Choice,NodeEditor,Wire,UploadButton}
}
