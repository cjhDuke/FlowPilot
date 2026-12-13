type Definition = {nodes:{id:string,tool:string,params:Record<string,string>}[],edges:{source:string,target:string}[]}

export function externalTransfers(flow:Definition, tools:Record<string,{external?:boolean}>, files:{id:string,name:string}[]){
  return flow.nodes.filter(node=>tools[node.tool]?.external).map(node=>{
    const seen=new Set<string>(), sources=new Set<string>()
    const visit=(id:string)=>{
      if(seen.has(id))return
      seen.add(id)
      const upstream=flow.nodes.find(item=>item.id===id)
      if(upstream?.tool==='read'){
        sources.add(files.find(file=>file.id===upstream.params.file_id)?.name??upstream.params.file_id)
      }
      flow.edges.filter(edge=>edge.target===id).forEach(edge=>visit(edge.source))
    }
    visit(node.id)
    return {id:node.id,sources:[...sources]}
  })
}

