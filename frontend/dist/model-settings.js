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
    function commit(profile,remove=false,explicit=false,setup=null) {
      const next=remove?profiles.filter(p=>p.id!==profile.id):
        profiles.some(p=>p.id===profile.id)?profiles.map(p=>p.id===profile.id?profile:p):[...profiles,profile]
      const updated={profiles:next,activeId:remove?(activeId===profile.id?next[0].id:activeId):profile.id}
      changed.current=true
      let data
      saveProfiles({setItem:(_,value)=>{data=value}},updated)
      const fresh=explicit&&profile.key&&!profile.key.startsWith('fpkey_')
      if(!explicit){set(updated);edit(null)}
      const write=saves.current.then(async()=>{
        if(setup)await request('/settings/deepseek','PUT',{settings:JSON.parse(data),setup},profile.key)
        else await request('/settings/models'+(explicit&&profile.clearKey&&!fresh?'?clear_key=true':''),'PUT',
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
    const allowedModels = active.models && active.models.length > 0 ? active.models : modelIds(active)
    return h('div',{className:'model-selectors'},
      h(Choice,{'aria-label':'供应商',disabled,items:[
        ...providerItems(profiles),{value:'add',label:'＋ 自定义供应商'}],
        value:active.id,onValueChange:id=>id==='add'?edit(newProfile()):commit(profiles.find(p=>p.id===id))}),
      h(Choice,{'aria-label':'模型',disabled,placeholder:'选择模型',value:active.model,items:[
        ...modelItems(allowedModels),{value:null,label:'管理模型…'}],
        onValueChange:id=>id===null?edit(active):commit({...active,model:id})}))
  }

  function ModelSettingsForm({models,onSave,close}) {
    const {profiles,draft,edit,commit}=models
    const p = draft || models.active
    const [pending,setPending]=useState('')
    const [setup,setSetup]=useState(null)
    const dsModel='deepseek-v4.1-flash'
    async function quickStart(){
      setPending('setup')
      try{
        const data=await request('/settings/deepseek')
        const current=profiles.find(item=>item.id===data.profile_id&&item.protocol==='openai'&&item.custom)
          ||profiles.find(item=>item.custom&&item.protocol==='openai'&&item.models.includes(dsModel)&&/\.maas\.aliyuncs\.com\//i.test(item.base_url))
        const base=current||{...newProfile(),name:'阿里云百炼 · DeepSeek'}
        change({...base,model:dsModel,models:[...new Set([dsModel,...base.models])]})
        setSetup(data.setup)
      }catch(error){fail(error.message)}
      finally{setPending('')}
    }
    const [note,notify]=useState(null)
    const [deleting,askDelete]=useState(false)
    const [fetchedModels,setFetchedModels]=useState([])
    const [manualModelInput,setManualModelInput]=useState('')
    const [modelSearch,setModelSearch]=useState('')
    const inFlight=useRef(false)
    const busy=!!pending
    const existing=profiles.some(item=>item.id===p.id)
    const change=next=>{notify(null);askDelete(false);edit(next)}
    const patch=fields=>{
      const next=editProfile(p,fields)
      change(setup?{...next,model:dsModel,models:next.models.length?next.models:[dsModel]}:next)
    }
    const fail=text=>notify({error:true,text})

    const allCandidateModels = [...new Set([...(p.models || []), ...fetchedModels])]
    const filteredCandidateModels = allCandidateModels.filter(m => m.toLowerCase().includes(modelSearch.toLowerCase()))

    async function save(e) {
      if(e&&e.preventDefault)e.preventDefault()
      if(busy)return
      const problem=validateProfile(p,profiles,setup?'test':'save')
      if(problem)return fail(problem)
      const saved={...p,...connectionFor(p),name:p.name.trim()}
      saved.models=modelIds(saved)
      if (!saved.model && saved.models.length > 0) {
        saved.model = saved.models[0]
      }
      setPending('save')
      try{
        const res = await commit(saved,false,true,setup)
        onSave && onSave(res)
        close && close()
      }
      catch(error){fail(error.message)}
      finally{setPending('')}
    }
    async function probe(action) {
      if(inFlight.current)return
      const problem=validateProfile(p,profiles,action)
      if(problem)return fail(problem)
      if(setup){
        const url=new URL(connectionFor(p).base_url)
        if(!url.hostname.endsWith('.maas.aliyuncs.com')||url.pathname!=='/compatible-mode/v1')
          return fail('请填写百炼工作空间的 OpenAI 兼容地址。')
      }
      inFlight.current=true
      setPending(action);notify(null)
      try {
        const data=await request('/providers/'+action,'POST',{connection:connectionFor(p)},p.key)
        if(action==='models') {
          const ids=[...new Set(data.models)]
          if(!ids.length)return fail('没有获取到模型，请手动填写模型 ID。')
          setFetchedModels(ids)
          const curModels = p.models && p.models.length > 0 ? p.models : ids
          const firstModel = p.model || curModels[0] || ids[0]
          edit({...p, models: curModels, model: firstModel})
          notify({text:'获取到 '+ids.length+' 个模型，请勾选启用。'})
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
    if(setup){
      const choice=(label,key,items)=>h('label',null,label,h(Choice,{
        'aria-label':label,disabled:busy,value:setup[key],items:items.map(([value,label])=>({value,label})),
        onValueChange:value=>setSetup({...setup,[key]:value})}))
      const check=(label,key)=>h('label',{style:{display:'flex',alignItems:'center',gap:8}},
        h('input',{type:'checkbox',style:{accentColor:'#3874e9',width:16,height:16,flex:'0 0 16px',margin:0},checked:setup[key],
          disabled:busy||(key==='auto_route'&&!setup.as_child),
          onChange:e=>{
            const next={...setup,[key]:e.target.checked}
            if(!next.as_child)next.auto_route=false
            setSetup(next)
          }}),label)
      return h('div',{className:'model-settings-form-container'},
        h('form',{id:'model-form',onSubmit:save,className:'deepseek-setup'},
          h('strong',null,'阿里云百炼 · DeepSeek V4.1 Flash'),
          field('Base URL','base_url','粘贴百炼的 OpenAI 兼容地址（以 /compatible-mode/v1 结尾）'),
          field('API Key','key',stored?'本机已加密保存，留空沿用':'输入自己的百炼密钥','password'),
          h('div',{className:'provider-fields'},
            choice('默认思考强度','effort',[['low','低'],['high','高'],['max','最高']]),
            choice('默认权限','default_mode',[['readonly','只读'],['code','工作区修改']])),
          check('注册为主 Agent 执行器','as_main'),check('允许作为子 Agent 执行器','as_child'),
          check('自动配置空白子任务路由','auto_route'),
          h('small',null,'测试和保存各会发送一次简短请求，可能产生少量费用。密钥仅在本机加密保存。'),
          note&&h('div',{role:note.error?'alert':'status'},note.text),
          h('div',{className:'model-settings-footer-actions',style:{display:'flex',justifyContent:'flex-end',gap:10}},
            btn('返回',()=>{setSetup(null);change(models.active)}),
            btn('测试连接',()=>probe('test'),{loading:pending==='test'}),
            btn('保存并启用',save,{disabled:busy||(!setup.as_main&&!setup.as_child),variant:'filled',loading:pending==='save'}))))
    }
    return h('div',{className:'model-settings-form-container'},
      h('form',{id:'model-form',onSubmit:save},
        btn('百炼 DeepSeek 快速接入',quickStart,{loading:pending==='setup'}),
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

        allCandidateModels.length > 0 && h('div',{className:'model-multi-section',style:{margin:'12px 0',padding:'10px',background:'rgba(255,255,255,0.03)',borderRadius:'8px',border:'1px solid rgba(255,255,255,0.08)'}},
          h('div',{style:{display:'flex',justifyContent:'space-between',alignItems:'center',marginBottom:'8px'}},
            h('span',{style:{fontSize:'13px',fontWeight:'600'}},'启用模型（可多选，勾选后可在首页对话框直接切换）'),
            h('span',{style:{fontSize:'12px',opacity:0.7}},'已选 ' + (p.models || []).length + ' 个')
          ),
          allCandidateModels.length > 6 && h('div',{style:{marginBottom:'8px'}},
            h(Input,{placeholder:'搜索模型...',value:modelSearch,onValueChange:setModelSearch})
          ),
          h('div',{style:{maxHeight:'150px',overflowY:'auto',display:'flex',flexDirection:'column',gap:'4px'}},
            filteredCandidateModels.map(mId => {
              const selected = (p.models || []).includes(mId)
              return h('label',{key:mId,style:{display:'flex',alignItems:'center',gap:'8px',fontSize:'13px',cursor:'pointer',padding:'2px 4px',borderRadius:'4px'}},
                h('input',{type:'checkbox',checked:selected,onChange:e => {
                  const checked = e.target.checked
                  let nextModels = checked ? [...new Set([...(p.models || []), mId])] : (p.models || []).filter(id => id !== mId)
                  if (!nextModels.length && checked) nextModels = [mId]
                  let nextModel = p.model
                  if (!checked && p.model === mId) {
                    nextModel = nextModels[0] || ''
                  } else if (!p.model && nextModels.length) {
                    nextModel = nextModels[0]
                  }
                  patch({models: nextModels, model: nextModel})
                }}),
                h('span',{style:{flex:1}},mId),
                p.model === mId && h('span',{style:{fontSize:'11px',opacity:0.7,background:'rgba(255,255,255,0.1)',padding:'1px 4px',borderRadius:'3px'}},'默认')
              )
            })
          )
        ),

        h('div',{className:'model-field-row'},
          h('div',{style:{display:'flex',gap:'8px',width:'100%',alignItems:'flex-end'}},
            h('div',{style:{flex:1}},
              h('label',null,'手动添加模型 ID',
                h(Input,{placeholder:'例如：gpt-4o',value:manualModelInput,onValueChange:setManualModelInput,disabled:busy})
              )
            ),
            btn('＋ 加入列表',() => {
              const trimmed = manualModelInput.trim()
              if(!trimmed)return
              const nextModels = [...new Set([...(p.models || []), trimmed])]
              patch({models: nextModels, model: p.model || trimmed})
              setManualModelInput('')
            })
          )
        ),

        h('div',{className:'model-field-row'},
          h('label',null,'默认模型',
            h(Choice,{disabled:busy,'aria-label':'默认模型',
              value:p.model,items:modelItems(p.models.length > 0 ? p.models : (p.model ? [p.model] : [])),placeholder:'选择默认模型',
              onValueChange:model=>patch({model})})
          ),
          btn('测试连接',()=>probe('test'),{title:'发送一条测试消息，可能产生少量费用',loading:pending==='test'})
        ),

        note&&h('div',{role:note.error?'alert':'status'},note.text)),
      h('div',{className:'model-settings-footer-actions',style:{marginTop:'20px',display:'flex',justifyContent:'flex-end',gap:'10px'}},
        p.custom&&existing&&btn(deleting?'确认移除':'移除配置',()=>deleting?commit(p,true):askDelete(true)),
        stored&&btn('清除密钥',()=>patch({key:'',clearKey:true})),
        btn('取消',close),
        btn('保存并使用',save,{type:'button',variant:'filled'})
      )
    )
  }

  function Settings({models,onSave,close}) {
    return h(Modal,{className:'fp-dialog model-settings',size:'lg',open:true,title:'模型与密钥',
      dismissible:true,closeButton:true,onOpenChange:v=>{if(!v)close()},
      footer:null},
      h(ModelSettingsForm,{models,onSave,close})
    )
  }
  return {useModels,Selectors,Settings,ModelSettingsForm}
}
