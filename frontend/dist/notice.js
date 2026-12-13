// Use a fresh timer even when the same error occurs twice in a row.
export function useNotice(React,ms=5000){
  const [entry,set]=React.useState(null)
  const show=React.useCallback(text=>set(text?{text}:null),[])
  React.useEffect(()=>{
    if(!entry)return
    const timer=setTimeout(()=>set(null),ms)
    return ()=>clearTimeout(timer)
  },[entry,ms])
  return [entry?.text||'',show]
}
