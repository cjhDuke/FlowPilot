// Model identifiers can be long provider routes. Keep free text available even
// when a CLI has no readable catalog.
export function createCliModelField(React) {
  const {createElement:h, useState, useId, useRef, useEffect} = React
  return function CliModelField({
    label='模型', models=[], value='', onChange, placeholder='留空跟随 CLI 默认',
    maxLength, onOpen, onRefresh, refreshing=false,
  }) {
    const [open,setOpen] = useState(false)
    const [filter,setFilter] = useState('')
    const rootRef = useRef(null)
    const id = useId()
    useEffect(() => {
      if (!open) return undefined
      const onPointerDown = e => {
        if (!rootRef.current?.contains(e.target)) setOpen(false)
      }
      const onKeyDown = e => {
        if (e.key === 'Escape') {
          e.preventDefault()
          e.stopPropagation()
          setOpen(false)
        }
      }
      document.addEventListener('pointerdown', onPointerDown, true)
      document.addEventListener('keydown', onKeyDown, true)
      return () => {
        document.removeEventListener('pointerdown', onPointerDown, true)
        document.removeEventListener('keydown', onKeyDown, true)
      }
    }, [open])
    const options = models.filter(name=>name.toLowerCase().includes(filter.trim().toLowerCase()))
    const select = name => {onChange(name);setFilter('');setOpen(false)}
    const toggleOpen = () => {
      const next = !open
      setFilter('')
      setOpen(next)
      if (next && onOpen) onOpen()
    }
    return h('div',{ref:rootRef,className:'cli-model-field'},
      h('div',{className:'cli-model-label'},
        h('label',{htmlFor:id},label),
        h('span',{style:{display:'inline-flex',gap:'10px',alignItems:'center'}},
          onRefresh && h('button',{type:'button',disabled:refreshing,onClick:()=>onRefresh()},
            refreshing ? '刷新中…' : '刷新模型'),
          value && h('button',{type:'button',onClick:()=>select('')},'恢复默认'))),
      h('div',{className:'cli-model-input'},
        h('input',{id,type:'text',value,maxLength,placeholder,title:value,onChange:event=>onChange(event.target.value)}),
        (!!models.length || !!onRefresh) && h('button',{type:'button','aria-expanded':open,onClick:toggleOpen},
          open ? '收起列表'
            : models.length ? `选择模型 · ${models.length}${refreshing ? '（更新中）' : ''}`
              : refreshing ? '获取模型中…' : '选择模型')),
      open && h('div',{className:'cli-model-menu'},
        h('input',{autoFocus:true,type:'search',placeholder:'搜索模型或渠道',value:filter,'aria-label':'搜索模型或渠道',
          onChange:e=>setFilter(e.target.value),onKeyDown:e=>{
            if(e.key==='Enter'){e.preventDefault();if(options.length)select(options[0])}
            if(e.key==='Escape'){e.preventDefault();e.stopPropagation();setOpen(false)}
          }}),
        refreshing && h('small',{style:{display:'block',padding:'4px 8px',opacity:0.75}},'正在同步最新可选模型…'),
        h('div',{className:'cli-model-options'},
          options.length ? options.map(name=>h('button',{type:'button',key:name,'aria-pressed':name===value,onClick:()=>select(name)},name))
            : h('small',null,refreshing ? '正在获取模型列表，请稍候…' : '没有匹配项，可点击“刷新模型”或直接在上方输入模型名。'))))
  }
}
