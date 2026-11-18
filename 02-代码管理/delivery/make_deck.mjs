import fs from 'node:fs/promises'
import path from 'node:path'
import {fileURLToPath,pathToFileURL} from 'node:url'

const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'../..')
const runtime=process.env.RUNTIME_DEPS
process.env.RUNTIME_NODE_MODULES=path.join(runtime,'node/node_modules')
const skill=process.env.PRESENTATION_SKILL
const {Presentation,PresentationFile}=await import(pathToFileURL(path.join(runtime,'node/node_modules/@oai/artifact-tool/dist/artifact_tool.mjs')))
const {finalizePresentation}=await import(pathToFileURL(path.join(skill,'container_tools/artifact_tool_utils.mjs')))
const stage=path.join(root,'02-代码管理/data/deck-qa',Date.now().toString())
await fs.mkdir(stage,{recursive:true})
const deck=Presentation.create({slideSize:{width:1280,height:720}})
const ink='#123F37',light='#F4F7F3',accent='#B9E3BD',gray='#48615B'
function shape(slide,left,top,width,height,fill){
  return slide.shapes.add({geometry:'rect',position:{left,top,width,height},fill,line:{fill:'none',width:0}})
}
function label(slide,value,left,top,width,height,size,color,bold=false){
  const box=shape(slide,left,top,width,height,'none');box.text=value
  box.text.style={fontFamily:'Microsoft YaHei',typeface:'Microsoft YaHei',fontSize:size,color,bold,wrap:'square',verticalAlignment:'middle'}
}
function page(title,kicker){
  const slide=deck.slides.add();slide.background.fill=light
  shape(slide,0,0,18,720,ink)
  label(slide,kicker,75,42,1090,42,22,gray)
  label(slide,title,70,108,1140,90,46,ink,true)
  return slide
}
function rows(slide,items){
  items.forEach(([key,value],index)=>{
    const top=230+index*123
    shape(slide,76,top,218,96,index%2? '#DDECE2':accent)
    label(slide,key,91,top+10,192,75,26,ink,true)
    label(slide,value,324,top+4,865,86,26,gray)
  })
}
let slide=deck.slides.add();slide.background.fill=ink
label(slide,'软件工程课程设计',85,80,1000,65,28,accent)
label(slide,'FlowPilot',78,205,1120,150,105,'#FFFFFF',true)
label(slide,'从一句话到可检查、可确认的工作流',82,400,1120,95,42,'#FFFFFF')
label(slide,'Windows 本地工作台   /   AI 规划与 DAG 执行',85,578,1100,60,25,accent)
slide=page('先看草稿，再决定是否执行','01   核心交互')
rows(slide,[['生成草稿','规划只使用任务、工具清单和文件元数据，不读取正文。'],['编辑与校验','画布允许修改节点；后端对手工、导入和模型草稿做相同校验。'],['执行与留痕','确认后创建运行快照；取消不产生运行，重跑不覆盖旧错误。']])
slide=page('同一引擎，两种不同的报告','02   业务用例')
rows(slide,[['软件需求','提取逐字需求和开发任务，以规则排序，汇总为开发计划。'],['课程讲义','保留章节标题，提炼知识点并附原文引用，生成复习提纲。'],['边界','只有提取和摘要向外部发送上游文本。引用不在原文，节点失败。']])
slide=page('排序可以解释，不靠模型打分','03   器材借用需求示例')
rows(slide,[['高优先级','R2 提交申请时必须校验可借数量。命中强制约束／校验规则。'],['中优先级','R1 按类别查询库存。不属于强制约束或统计类，归入一般功能。'],['低优先级','R3 管理员导出借用记录。命中导出规则，不影响前两项排序。']])
slide=page('失败不是删除现场，而是保留现场','04   现场演示')
rows(slide,[['第一次运行','用未绑定文件的读取节点启动。日志定位到 read1，下游标为跳过。'],['修复输入','重新选择当前项目文件，再次核对并确认。分支的结果在汇合处传递。'],['第二次运行','下载 Markdown，再切回旧运行；相同画布上的两次结果可以区分。']])
slide=page('测试证据分层，不互相替代','05   工程验证')
rows(slide,[['24 项 pytest','覆盖接口、类型、确认、历史、引文、排序及异常重试。受控回复不计真实模型成绩。'],['1 项 Vitest','按上游连线追溯外部节点会收到哪些文件，不将无关文件列作外发来源。'],['真实界面','无头浏览器录制成功／失败／修复，并断言实际下载内容；单机不等于异机复现。']])
slide=page('交付一套能独立核验的系统','06   复现与限制')
rows(slide,[['公开样例','器材借用开发计划和两章课程提纲均已真实生成、确认执行并下载。'],['固定集首轮','合法草稿 14/20，目标 16/20。16 道应生成题中，13 道跑完，8 道符合参考。'],['独立复现','提交包附离线依赖、输入与预期结果。异机 Windows 复现和成员贡献待本人登记。']])
const candidate=path.join(stage,'candidate.pptx')
await (await PresentationFile.exportPptx(deck)).save(candidate)
await fs.mkdir(path.join(stage,'final'))
const pptx=path.join(stage,'final','FlowPilot.pptx')
await finalizePresentation({workspaceDir:root,candidatePath:candidate,finalPath:pptx,
  pythonExecutable:path.join(runtime,'python/python.exe'),integrityValidatorPath:path.join(skill,'container_tools/inspect_presentation_package_integrity.py'),layoutValidatorPath:path.join(skill,'container_tools/inspect_presentation_layout_geometry.py'),
  explicitTotalSlideCount:7,layoutArgs:['--expected-slide-size-emu','12192000,6858000','--validate-heading-fit'],requiredNativeChartOwnerSlides:[],requiredNativeTableOwnerSlides:[],verifyArtifactToolImport:true,receiptPath:path.join(stage,'validation.json')})
await fs.copyFile(pptx,path.join(root,'06-演示与答辩/FlowPilot课程答辩.pptx'))
for(const [index,slide] of deck.slides.items.entries()){
  const png=await deck.export({slide,format:'png',scale:0.7})
  await fs.writeFile(path.join(stage,'slide-'+index+'.png'),new Uint8Array(await png.arrayBuffer()))
}
console.log(stage)
