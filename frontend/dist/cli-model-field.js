// Model identifiers can be long provider routes. Keep free text available even
// when a CLI has no readable catalog.
export function createCliModelField(React) {
  const {createElement:h, useState, useId} = React
  return function CliModelField({label='模型', models=[], value='', onChange, placeholder='留空跟随 CLI / Magpie 默认', maxLength}) {
    const [open,setOpen] = useState(false)
    const [filter,setFilter] = useState('')
    const id = useId()
    const options = models.filter(name=>name.toLowerCase().includes(filter.trim().toLowerCase()))
    const select = name => {onChange(name);setFilter('');setOpen(false)}
    return h('div',{className:'cli-model-field'},
      h('div',{className:'cli-model-label'},
        h('label',{htmlFor:id},label),
        value && h('button',{type:'button',onClick:()=>select('')},'恢复默认')),
      h('div',{className:'cli-model-input'},
        h('input',{id,type:'text',value,maxLength,placeholder,title:value,onChange:event=>onChange(event.target.value)}),
        !!models.length && h('button',{type:'button','aria-expanded':open,onClick:()=>{setFilter('');setOpen(!open)}},
          open?'收起列表':`选择模型 · ${models.length}`)),
      open && h('div',{className:'cli-model-menu'},
        h('input',{autoFocus:true,type:'search',placeholder:'搜索模型或渠道',value:filter,'aria-label':'搜索模型或渠道',
          onChange:e=>setFilter(e.target.value),onKeyDown:e=>{
            if(e.key==='Enter'){e.preventDefault();if(options.length)select(options[0])}
            if(e.key==='Escape'){e.preventDefault();e.stopPropagation();setOpen(false)}
          }}),
        h('div',{className:'cli-model-options'},
          options.length ? options.map(name=>h('button',{type:'button',key:name,'aria-pressed':name===value,onClick:()=>select(name)},name))
            : h('small',null,'没有匹配项，可在上方直接输入模型名。'))))
  }
}
