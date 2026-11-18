from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor

ROOT = Path(__file__).resolve().parents[2]
TARGET = ROOT / "05-实验报告" / "FlowPilot软件工程实验报告.docx"
document = Document()
section = document.sections[0]
section.page_height, section.page_width = Mm(297), Mm(210)
section.left_margin = section.right_margin = Mm(29)
section.top_margin = section.bottom_margin = Mm(24)
for name in ("Normal","Title","Heading 1","Heading 2"):
    style = document.styles[name]
    style.font.name = "Microsoft YaHei"
    style._element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"),"微软雅黑")
    style.font.color.rgb = RGBColor.from_string("173F39" if name.startswith("Heading") else "192521")
document.styles["Normal"].font.size = Pt(11)
document.styles["Normal"].paragraph_format.space_after = Pt(7)
document.styles["Normal"].paragraph_format.line_spacing = 1.35
section.header.paragraphs[0].text = "软件工程课程设计     /     FlowPilot"
footer = section.footer.paragraphs[0]
footer.alignment = WD_ALIGN_PARAGRAPH.RIGHT
footer.add_run("FlowPilot 软件工程实验报告     ·     ")
field = OxmlElement("w:fldSimple")
field.set(qn("w:instr"),"PAGE")
footer._p.append(field)


def paragraphs(*texts):
    for content in texts:
        document.add_paragraph(content)


def chapter(number,title):
    heading = document.add_heading(f"第{number}章　{title}",1)
    heading.paragraph_format.page_break_before = True


def table(headers,rows):
    grid = document.add_table(rows=0, cols=len(headers))
    grid.style = "Light Shading Accent 1"
    widths = (49,103) if len(headers)==2 else (34,48,70)
    grid.autofit = False
    for column,width in zip(grid.columns,widths):
        column.width = Mm(width)
    for values in [headers,*rows]:
        for cell,value,width in zip(grid.add_row().cells,values,widths):
            cell.width = Mm(width)
            cell.text = value
            para = cell.paragraphs[0]
            para.paragraph_format.space_after = Pt(3)
            para.paragraph_format.line_spacing = 1.15
            para.runs[0].font.size = Pt(10)


document.add_heading("《软件工程》实验报告",0)
document.add_heading("FlowPilot 智能工作流生成与执行平台",1)
paragraphs("研究对象：自然语言规划、可编辑的有向无环图，以及确认后的本地工具执行。","本报告按课程模板的生命周期顺序组织。部署和测试事实取自源码、接口回归、后台浏览器运行记录及实际下载产物；不以截图替代业务正确性。")
document.add_heading("阅读索引",2)
table(("章节","需要回答的问题"),[("一　可行性研究","七周内能做什么，成本在哪里？"),("二　需求分析","用户要完成什么，哪些操作需要授权？"),("三　总体设计","定义、运行、文件和外部服务如何分开？"),("四　详细设计","如何拒绝非法图、传递参数并恢复错误？"),("五　系统实现","两个场景如何共享一套引擎？"),("六　软件测试","哪些结果实测，哪些还需独立验证？"),("七　维护与总结","如何复现、定位故障并登记真实贡献？")])
paragraphs("组长、组员、指导教师：待课程小组根据实际情况填写。未收到签字的岗位不作为个人完成证明。")
chapter("一","可行性研究")
paragraphs("手动连线能提供控制，但用户需要了解每个工具；模型直接生成最终答案则难以解释中间步骤。本项目让模型先给出可检查的图，而不是直接执行模型返回的动作。","首版服务个人和小型团队，在 Windows 本机运行。输入限定为 UTF-8 TXT 和含文本层的 PDF；输出为节点记录和 Markdown。项目不实现多人协同、任意脚本执行、OCR、分布式调度或模型训练。")
table(("条件","判断与依据"),[("技术","本地 FastAPI 和 SQLite 已通过项目隔离与重开测试；React Flow 画布可以保存和恢复节点参数、位置和边。"),("经济","本地确定性工具不调用模型。规划、提取和摘要产生外部 API 用量；未测量人工工时和实际账单，不编造成本金额。"),("进度","第 3 周先完成不依赖模型的手工闭环；第 4 周接入规划；第 5 周引入语义工具；第 6 周对照固定任务；第 7 周交付复现材料。"),("操作","双击桌面启动器即可使用；它不是独立单文件发行版。换机须安装 Python 与 WebView2，并按部署说明准备虚拟环境。")])
document.add_heading("主要风险",2)
paragraphs("不把“JSON 可解析”当作满足业务要求：先做工具、类型和 DAG 校验，再核对业务报告中的逐字引用。网络不可用时不生成伪草稿；历史结果可以浏览，但不得作为新模型调用成绩。")
chapter("二","需求分析")
paragraphs("主要使用者是文档提交者和课堂演示人员。用例一要求从需求原文得到可追溯的开发任务及规则优先级；用例二要求保留课程章节并提炼复习知识点。维护者通过节点记录复查两者，而不是从终端猜测错误。")
table(("编号","业务动作","验收证据"),[("U1","建项目，上传输入","项目内文件 ID 和名称；跨项目读取失败。"),("U2","用一句话生成草稿","模型只接收任务、文件清单与工具说明；不自动保存或执行。"),("U3","编辑、保存、重开","节点、参数、位置和前后依赖保留。"),("U4","检查并确认执行","未确认拒绝建运行；语义节点还需明确允许正文外发。"),("U5","下载并追踪结果","成功报告可下载；修复后新旧运行和错误分别保留。")])
document.add_heading("业务流程与数据流",2)
paragraphs("用户提交文件 → 项目文件区 → 元数据进入规划请求 → 草稿进入画布 → 用户修改及确认 → 调度器按入边取值 → 运行记录 → 用户下载。","正文与元数据有不同去向：规划阶段不读取文件正文；读取节点从本地文件区取出正文。只有明确列出的语义节点把其上游文本传给模型，其余节点在本机处理数据。")
chapter("三","总体设计")
paragraphs("交互层负责确认，不自行调度。FastAPI 维护项目边界和持久化；规划器与执行器共享注册表和图校验器。Windows 外壳在随机回环端口启动服务，通过 WebView2 显示同源页面；关闭窗口会关闭与后端的管道。")
document.add_heading("逻辑数据模型与数据字典",2)
table(("实体与关系","字段与含义"),[("project 1:N asset","project.id 是项目键；name、flow 保存名称与当前图。asset.id、project、name、content 分别表示资产、归属、文件名与 BLOB。"),("project 1:N run","run.id、project、created、snapshot、status 表示一次执行、归属、UTC 时间、图快照与结果。"),("run 1:N step","(run,node) 联合主键。inputs 是按入边顺序排列的输入；output、error、ms 分别用于追踪产物、错误与耗时。")])
document.add_heading("模块 IPO（输入／处理／输出）",2)
table(("输入","处理","输出"),[("用户任务＋项目文件 ID","DeepSeek 规划、模型结构校验、拓扑检查","可编辑草稿或澄清／不支持原因"),("工作流＋确认","校验参数类型、检查外发授权、按依赖执行","运行快照和节点记录"),("已完成报告节点","检查节点类型和成功状态","Markdown 附件")])
paragraphs("ER 图、架构图和接口清单见 03-需求与设计；SQLite 表内外键确保删除项目时不遗留其文件和历史。")
chapter("四","详细设计")
paragraphs("Workflow JSON 版本为 1。节点记录 id、tool、params 和坐标；边以 source、target 表示数据依赖。读文件的参数是当前项目文件 ID，而不是磁盘路径。串行执行不是只能画一条直线：独立分支可依次运行，汇合节点需等待全部前置成功。")
document.add_heading("调度与状态",2)
paragraphs("建立入度及父子邻接表 → 将零入度节点入队 → 取出并减少每个后继入度 → 若处理数小于节点总数则拒绝环路。再检查每个节点的输入个数与上游输出类型。拓扑遍历为 O(V+E)，重复边检测另含列表查找开销。","确认时先写运行快照和 PENDING 记录。依赖成功后写 RUNNING，再写 SUCCESS 或 FAILED；缺失必要上游的节点写 SKIPPED，其余独立分支继续。常规工具失败不等于所有节点都失败。")
document.add_heading("规则优先级",2)
paragraphs("优先级计算只看提取时保留的原文，不接受模型直接给分。含“必须、阻塞、校验、不得”为高；不满足高且含“统计、报表、导出”为低；其余为中。同级保留原顺序。汇总节点先统计全部任务，再按全部／高／中／低筛选。此规则适用于样例，并非通用需求价值模型。")
document.add_heading("边界与异常",2)
paragraphs("提取结果中的证据必须是输入的连续子串；章节摘要的标题和知识点引文也需能回到原文。该检查不能证明解释一定正确，仍需人工核对。对语义调用的连接失败、超时、429 和选定的临时服务错误最多重试一次；无效引用、参数错误、认证失败不重试。报告读取成功节点已存输出，不重复调用模型。")
chapter("五","系统实现")
table(("工作流与节点","节点之间传递什么"),[("需求：read → extract","TXT/PDF 正文 → 需求原文及开发任务组成的结构化记录。"),("prioritize → aggregate → report","按规则排序的 JSON → 包含统计、任务及引用的文本 → Markdown 开发计划。"),("学习：read → summarize → report","带章节的正文 → 每章知识点与原文引用 → Markdown 复习提纲。"),("公共工具：section、join","在文本前加小节标题，或按入边顺序合并文本；不冒充语义提炼。")])
paragraphs("前端采用 React、TypeScript、Ant Design 和 React Flow。生成草稿后可替换画布，但不覆盖已保存流程；确认区展示当前图的参数和关联文件，改参使原确认区失效。")
image = next((ROOT/"04-测试与验收").glob("浏览器验收-*/工作台.png"))
document.add_picture(str(image),width=Mm(108))
paragraphs("图 1　手工闭环阶段实测画面。此图仅展示可视化工作台，不作为后续 Agent 效果证据。")
chapter("六","软件测试")
paragraphs("测试按三个层次组织：工具与 API 针对确定性规则和异常；后台浏览器走实际页面到下载；固定集逐题保留 Agent 第一次反馈，不能用重试结果替换首次结果。")
table(("测试","实测范围与结论"),[("pytest：24 项通过","覆盖图校验、文件边界、保存重开、原运行不变、草稿确认、外发授权、优先级及临时错误重试。语义边界测试使用受控模型回复。"),("Vitest：1 项通过","确认传输提示只列出可到达该外部节点的来源文件；无外部工具时列表为空。"),("无头浏览器","第 4 周一次真实规划生成 read → report，改标题、取消，再确认后形成唯一成功记录。另有第 3 周顺序、分支、下载与失败定位证据。"),("验收分母","20 题固定集：合法率分母为 20；澄清和不支持不算合法 DAG。结构正确、工具正确、参数正确和无需人工修正执行成功分别核算。")])
paragraphs("第 4 周冻结的第 19 题以当时缺少提取与排序工具为依据。扩充工具后题目仍保留原参考，结果应同时说明能力变化，不改写历史参考。第 20 题的发邮件能力仍不受支持。")
evidence = ROOT/"04-测试与验收"/"第六周实测摘要.txt"
if evidence.exists():
    paragraphs(evidence.read_text(encoding="utf-8"))
else:
    paragraphs("两个语义场景与 20 题的真实模型批次未在本版报告中计为通过。实测后应根据归档 JSON 更新此章，不将离线测试折算为模型成功率。")
chapter("七","维护与总结")
paragraphs("部署顺序是检查 Windows x64、Python 3.12 和 WebView2，解压完整提交包，用离线 wheels 建立虚拟环境，再双击 FlowPilot.exe。前端已构建，不要求演示机安装 Node。目录中包含中文，不把固定用户路径写入应用。","密钥从后端环境变量读取，不进入前端或源码。不要把个人资料、实际工作数据库、虚拟环境、依赖缓存或聊天记录直接装入提交包。保留公开演示材料与源码即可复现主要路径。")
table(("症状","排查顺序"),[("提示未配置或认证失败","核对 DEEPSEEK_API_KEY 后重开进程，不打印该变量。手工流程不需要密钥。"),("图不能保存或执行","按错误定位工具、必填参数、引用、环路和输入类型，再检查当前项目的文件绑定。"),("模型输出被拒绝","核对来源文档中的逐字引文；不要用伪造成功替代引用验证。"),("修正后与旧历史不一致","按 run.id 和 snapshot 比对；修改当前定义不会回写旧运行。")])
paragraphs("限制：单机串行执行，不支持任意代码、扫描件 OCR、多人实时编辑、断点续跑或大规模调度。历史输入输出保存在本机，应使用公开演示数据。","成员贡献与独立复现：原计划的 A–G 岗位不等同于实际姓名与个人贡献。实际实施者与复现者应按运行 ID、修改记录和复现环境填写“06-演示与答辩/独立复现与成员确认.md”；未签收时不得写作已通过。")
chapter("八","附录：流程与数据模型")
def draw_flow(name, lanes):
    work = ROOT / "02-代码管理" / "data" / "report-figures"
    work.mkdir(parents=True,exist_ok=True)
    canvas = Image.new("RGB",(1400,len(lanes)*126+10),"white")
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.truetype("msyh.ttc",31)
    for index,labels in enumerate(lanes):
        width = 1400 / len(labels)
        top = index * 126 + 8
        for col,label in enumerate(labels):
            left = int(col*width)+3
            right = int((col+1)*width)-42
            draw.rounded_rectangle((left,top,right,top+89),radius=13,fill="#e5f1eb",outline="#367363",width=3)
            draw.text(((left+right)//2,top+44),label,font=font,anchor="mm",fill="#183d35")
            if col<len(labels)-1:
                draw.line((right,top+44,right+37,top+44),fill="#245749",width=3)
                draw.polygon([(right+37,top+44),(right+26,top+37),(right+26,top+51)],fill="#245749")
    image = work / (name+".png")
    canvas.save(image)
    document.add_picture(str(image),width=Mm(151))

document.add_heading("业务流程图",2)
draw_flow("business",[["任务与文件","草稿","用户改参","确认执行","查看报告"]])
document.add_heading("数据流图",2)
draw_flow("data",[["项目文件元数据","外部规划器","草稿校验","本地画布"],["已授权的上游正文","提取或摘要","引文校验","运行记录"]])
document.add_heading("实体关系图",2)
draw_flow("entity",[["Project（1）","归属关系","Asset（多）"],["Project（1）","Run（多）","Step（每次多条）"]])
document.add_heading("执行状态图",2)
draw_flow("state",[["PENDING","上游成功","RUNNING","SUCCESS 或 FAILED"],["PENDING","上游未成功","SKIPPED"]])
paragraphs("箭头表示处理／数据传递方向；实体关系图中的 1 与多为基数。运行实例保存快照，因此报告和错误可与旧定义一一对应。")
document.save(TARGET)
print(TARGET)
