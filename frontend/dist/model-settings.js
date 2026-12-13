import {connectionFor, editProfile, loadProfiles, newProfile, saveProfiles, validateProfile} from './model-profiles.js'

function storage() {
  try { return window.localStorage } catch { return null }
}

export function createModelSettings(React,glass,Choice,request) {
  const {createElement:h,useState,useRef}=React
  const {Button,Input,Modal}=glass
  const providerItems=profiles=>profiles.map(p=>({value:p.id,label:p.name}))
  const modelItems=ids=>ids.map(id=>({value:id,label:id}))
  const protocols=[{value:'openai',label:'OpenAI 兼容'},{value:'anthropic',label:'Anthropic Messages'}]
  const modelIds=p=>[...new Set([p.model,...p.models].filter(Boolean))]

  function savedKey(p,keys){
    const item=keys[p.id]
    return item?.protocol===p.protocol&&item.base_url===p.base_url?item.token:''
  }
  function useModels() {
    const [state,set]=useState(()=>loadProfiles(storage()))
    const [draft,edit]=useState(null)
    const [warning,warn]=useState('')
    const saves=useRef(Promise.resolve()),changed=useRef(false)
    React.useEffect(()=>{
      let mounted=true
      Promise.all([request('/settings/models'),request('/settings/keys')]).then(([saved,keys])=>{
        if(!saved||!mounted||changed.current)return
        const restored=loadProfiles({getItem:()=>JSON.stringify(saved)})
        for(const p of restored.profiles)p.key=savedKey(p,keys)
        set(restored)
      }).catch(()=>{if(mounted)warn('无法读取本机模型配置，请检查本地服务。')})
      return ()=>{mounted=false}
    },[])
    const {profiles,activeId}=state
    const active=profiles.find(p=>p.id===activeId)
    function commit(profile,remove=false,explicit=false) {
      const next=remove?profiles.filter(p=>p.id!==profile.id):
        profiles.some(p=>p.id===profile.id)?profiles.map(p=>p.id===profile.id?profile:p):[...profiles,profile]
      const updated={profiles:next,activeId:remove?(activeId===profile.id?next[0].id:activeId):profile.id}
      changed.current=true
      let data
      saveProfiles({setItem:(_,value)=>{data=value}},updated)
      const fresh=explicit&&profile.key&&!profile.key.startsWith('fpkey_')
      if(!explicit){set(updated);edit(null)}
      const write=saves.current.then(async()=>{
        await request('/settings/models'+(explicit&&profile.clearKey&&!fresh?'?clear_key=true':''),'PUT',
          JSON.parse(data),fresh?profile.key:undefined)
        try{storage()?.setItem('flowpilot.modelProfiles',data)}catch{}
        if(explicit){
          const keys=await request('/settings/keys')
          const saved={...profile,key:savedKey(profile,keys),clearKey:false}
          set({...updated,profiles:next.map(p=>p.id===saved.id?saved:p)})
          edit(null)
          return saved
        }
      })
      saves.current=write.then(()=>warn(''),()=>warn('配置保存失败，请检查本机服务。'))
      return write
    }
    return {active,profiles,draft,edit,commit,warning}
  }

  function Selectors({models,disabled}) {
    const {profiles,active,edit,commit}=models
    return h('div',{className:'model-selectors'},
      h(Choice,{'aria-label':'供应商',disabled,items:[
        ...providerItems(profiles),{value:'add',label:'＋ 自定义供应商'}],
        value:active.id,onValueChange:id=>id==='add'?edit(newProfile()):commit(profiles.find(p=>p.id===id))}),
      h(Choice,{'aria-label':'模型',disabled,placeholder:'选择模型',value:active.model,items:[
        ...modelItems(modelIds(active)),{value:null,label:'获取或手填模型…'}],
        onValueChange:id=>id===null?edit(active):commit({...active,model:id})}))
  }

  function Settings({models,onSave,close}) {
    const {profiles,draft:p,edit,commit}=models
    const [pending,setPending]=useState('')
    const [note,notify]=useState(null)
    const [deleting,askDelete]=useState(false)
    const inFlight=useRef(false)
    const busy=!!pending
    const existing=profiles.some(item=>item.id===p.id)
    const change=next=>{notify(null);askDelete(false);edit(next)}
    const patch=fields=>change(editProfile(p,fields))
    const fail=text=>notify({error:true,text})
    async function save(e) {
      e.preventDefault()
      if(busy)return
      const problem=validateProfile(p,profiles,'save')
      if(problem)return fail(problem)
      const saved={...p,...connectionFor(p),name:p.name.trim()}
      saved.models=modelIds(saved)
      setPending('save')
      try{onSave(await commit(saved,false,true))}
      catch(error){fail(error.message)}
      finally{setPending('')}
    }
    async function probe(action) {
      if(inFlight.current)return
      const problem=validateProfile(p,profiles,action)
      if(problem)return fail(problem)
      inFlight.current=true
      setPending(action);notify(null)
      try {
        const data=await request('/providers/'+action,'POST',{connection:connectionFor(p)},p.key)
        if(action==='models') {
          const ids=[...new Set(data.models)]
          if(!ids.length)return fail('没有获取到模型，请手动填写模型 ID。')
          edit({...p,models:ids,model:ids.includes(p.model)?p.model:ids[0]})
          notify({text:'获取到 '+ids.length+' 个模型，请选择支持对话的模型。'})
        } else notify({text:'连接成功，'+data.model+' 已返回文本。'})
      } catch(error) {
        const reason=error.message?.startsWith('[')?'请检查接口地址和格式。':error.message
        fail(reason+(action==='models'?' 也可以手动填写模型 ID。':''))
      } finally {inFlight.current=false;setPending('')}
    }
    const stored=p.key.startsWith('fpkey_')
    const field=(label,key,placeholder,type='text')=>h('label',null,label,
      h(Input,{type,autoComplete:'off',disabled:busy,'aria-label':label,placeholder,
        value:key==='key'&&stored?'':p[key],onValueChange:v=>patch({[key]:key==='key'?v.trim():v})}))
    const btn=(text,onClick,props={})=>h(Button,{type:'button',size:'md',disabled:busy,onClick,...props},text)
    return h(Modal,{className:'fp-dialog model-settings',size:'lg',open:true,title:'模型与密钥',
      dismissible:!busy,closeButton:!busy,onOpenChange:v=>{if(!v&&!busy)close()},
      footer:h(React.Fragment,null,
        p.custom&&existing&&btn(deleting?'确认移除':'移除配置',()=>deleting?commit(p,true):askDelete(true)),
        stored&&btn('清除密钥',()=>patch({key:'',clearKey:true})),
        btn('取消',close),btn('保存并使用',undefined,{type:'submit',form:'model-form',variant:'filled'}))},
      h('form',{id:'model-form',onSubmit:save},
        h('div',{className:'model-field-row'},
          h('label',null,'供应商',h(Choice,{'aria-label':'配置供应商',disabled:busy,value:p.id,
            items:providerItems(profiles),placeholder:'新供应商',
            onValueChange:id=>change(profiles.find(item=>item.id===id))})),
          btn('＋ 自定义',()=>change(newProfile()))),
        p.custom?h(React.Fragment,null,
          h('div',{className:'provider-fields'},field('供应商名称','name','例如：团队网关'),
            h('label',null,'接口格式',h(Choice,{disabled:busy,'aria-label':'接口格式',value:p.protocol,
              items:protocols,onValueChange:protocol=>patch({protocol})}))),
          field('基础地址','base_url','https://example.com/v1'),
          h('small',null,'更改地址或接口格式将清除原密钥和模型。')):
          h('small',null,p.base_url),
        h('div',{className:'model-field-row'},field('API Key','key',stored?'已加密保存，输入新密钥可替换':p.clearKey?'保存后清除密钥':'输入 API Key','password'),
          btn('获取模型',()=>probe('models'),{loading:pending==='models'})),
        p.models.length>0 && h('label',null,'可选模型',h(Choice,{disabled:busy,'aria-label':'可选模型',
          value:p.model,items:modelItems(p.models),placeholder:'选择模型或在下方手填',
          onValueChange:model=>patch({model})})),
        h('div',{className:'model-field-row'},field('模型 ID','model','可直接手动填写'),
          btn('测试连接',()=>probe('test'),{title:'发送一条测试消息，可能产生少量费用',loading:pending==='test'})),
        note&&h('div',{role:note.error?'alert':'status'},note.text)))
  }
  return {useModels,Selectors,Settings}
}
