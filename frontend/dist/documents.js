export const documentTypes='.txt,.md,.markdown,.pdf,.docx,.pptx'
export const documentHint='TXT、Markdown、PDF、Word (.docx)、PowerPoint (.pptx) · 最大 20 MiB'

export function documentError(file){
  const extension=file.name.slice(file.name.lastIndexOf('.')).toLowerCase()
  if(!documentTypes.split(',').includes(extension))
    return /\.(doc|ppt)$/i.test(file.name)?'请先另存为 .docx 或 .pptx 文件。':'支持 '+documentHint
  if(file.size>20*1024*1024)return '文件不能超过 20 MiB。'
  if(!file.size)return '文件为空，请重新选择。'
  return ''
}
