import {expect,it} from 'vitest'
import {externalTransfers} from './transfers'
it('names only files that feed each external call',()=>{
  const graph={nodes:[{id:'a',tool:'read',params:{file_id:'one'}},{id:'b',tool:'read',params:{file_id:'two'}},{id:'s',tool:'section',params:{heading:'课'}},{id:'m',tool:'summarize',params:{}}],edges:[{source:'a',target:'s'},{source:'s',target:'m'}]}
  expect(externalTransfers(graph as Parameters<typeof externalTransfers>[0],{summarize:{external:true}},[{id:'one',name:'讲义.pdf'},{id:'two',name:'无关文件.txt'}])).toEqual([{id:'m',sources:['讲义.pdf']}])
  expect(externalTransfers(graph as Parameters<typeof externalTransfers>[0],{},[])).toEqual([])
})

