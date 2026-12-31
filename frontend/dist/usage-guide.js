export function createUsageGuide(React, glass) {
  const h = React.createElement
  const { Button } = glass
  const { useEffect, useRef, useState } = React

  const sections = [
    { id: 'usage-prepare', label: '完成准备', number: '01' },
    { id: 'usage-start', label: '发起任务', number: '02' },
    { id: 'usage-collaborate', label: '协作推进', number: '03' },
    { id: 'usage-deliver', label: '验证交付', number: '04' },
    { id: 'usage-faq', label: '常见问题', number: '05' }
  ]

  const shortcuts = [
    { page: 8, icon: '⑂', title: 'Git 树', description: '核对分支、Worktree 与真实差异。' },
    { page: 5, icon: '▤', title: '需求看板', description: '点击“领取”后进入开发。' },
    { page: 7, icon: '⌘', title: 'Agent 规则', description: '管理执行器、路由与全局硬约束。' },
    { page: 6, icon: '◎', title: '主 Agent', description: '选择权限并派发子任务。' },
    { page: 9, icon: '⇄', title: '冲突合并', description: '批量同步、处理冲突并验证。' },
    { page: 11, icon: '◈', title: '需求分析', description: '整理目标并同步到需求看板。' }
  ]

  const route = [
    ['01', '准备', '绑定仓库与执行器'],
    ['02', '发起', '领取并说明边界'],
    ['03', '协作', '分派与控制并发'],
    ['04', '交付', '验证、提交与合并']
  ]

  function StepHeading({ number, title, children }) {
    return h('div', { className: 'fp-guide-section-head' },
      h('span', null, number),
      h('div', null, h('h2', null, title), h('p', null, children)))
  }

  function ActionCard({ label, title, children }) {
    return h('article', { className: 'fp-guide-action-card' },
      h('span', null, label),
      h('h3', null, title),
      h('div', null, children))
  }

  function Shortcut({ page, icon, title, description, onNavigate }) {
    return h('button', { type: 'button', onClick: () => onNavigate?.(page) },
      h('span', { 'aria-hidden': true }, icon),
      h('b', null, title),
      h('small', null, description))
  }

  return function UsageGuide({ onNavigate }) {
    const pageRef = useRef(null)
    const [active, setActive] = useState(sections[0].id)

    useEffect(() => {
      const root = pageRef.current
      if (!root) return undefined
      const update = () => {
        const rootTop = root.getBoundingClientRect().top
        let current = sections[0].id
        for (const section of sections) {
          const element = root.querySelector('#' + section.id)
          if (element && element.getBoundingClientRect().top - rootTop <= 150) current = section.id
        }
        setActive(current)
      }
      root.addEventListener('scroll', update, { passive: true })
      update()
      return () => root.removeEventListener('scroll', update)
    }, [])

    function jump(id) {
      const root = pageRef.current
      const target = root?.querySelector('#' + id)
      if (!root || !target) return
      const toc = root.querySelector('.fp-guide-toc-dock') || root.querySelector('.fp-guide-toc')
      const stickyTop = toc
        ? (parseFloat(getComputedStyle(toc).top) || 0) + (parseFloat(getComputedStyle(root).paddingTop) || 0)
        : 0
      const offset = stickyTop + (toc?.getBoundingClientRect().height || 48) + 16
      const top = root.scrollTop + target.getBoundingClientRect().top - root.getBoundingClientRect().top - offset
      setActive(id)
      root.scrollTo({ top: Math.max(0, top), behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' })
    }

    const prepare = h('section', { id: 'usage-prepare', className: 'fp-guide-section' },
      h(StepHeading, { number: '01', title: '完成首次准备' },
        '先绑定代码仓库，分清模型任务与主 Agent 执行器，再做一次只读检查。'),
      h('div', { className: 'fp-guide-action-grid' },
        h(ActionCard, { label: '绑定代码', title: '选择或初始化 Git 仓库' },
          h('p', null, '打开左上角“项目设置”选择已有 Git 仓库；普通或空文件夹不会静默初始化，确认后由 FlowPilot 初始化 Git 仓库并绑定。')),
        h(ActionCard, { label: '左下角入口', title: '区分账号、指南与设置' },
          h('p', null, '桌面左下角依次为账号、使用指南、设置，账号入口的 GitHub 状态灯在钥匙图标前；窄屏从顶部页签末尾打开使用指南。“设置”分为“内置模型与密钥”和“高级设置”：前者供需求分析与需求拆解使用，后者调整并发上限等运行设置。')),
        h(ActionCard, { label: '主 Agent', title: '启用本机通用 CLI 执行器' },
          h('p', null, '在“Agent 规则 → 执行器”中启用本机通用 CLI 执行器，并按需配置子任务路由与全局硬约束。主 Agent 不使用左下角“设置”里的模型；具体执行器、模型、思考强度与权限在会话中选择。')),
        h(ActionCard, { label: '确认环境', title: '先做一次只读检查' },
          h('p', null, '首次绑定仓库或更换执行器后，先在主 Agent 以只读权限提问，确认能读取文件并定位代码，再允许修改 Worktree。'))),
      h('div', { className: 'fp-guide-check' },
        h('strong', null, '准备完成的标志'),
        h('span', null, '项目设置已绑定目标仓库，设置中的内置模型可供需求分析使用，Agent 规则中已有可用 CLI 执行器。')))

    const start = h('section', { id: 'usage-start', className: 'fp-guide-section' },
      h(StepHeading, { number: '02', title: '先领取，再说清任务' },
        '新建卡片不等于已领取；明确目标、范围、约束与验收标准。'),
      h('div', { className: 'fp-guide-two-col' },
        h('div', { className: 'fp-guide-panel' },
          h('h3', null, '从想法到任务'),
          h('ul', null,
            h('li', null, h('b', null, '需求分析：'), '整理目标、拆分模块，确认后同步到需求看板。'),
            h('li', null, h('b', null, '需求看板：'), '新建卡片只是待办；点击“领取”会核对本地与远端 main，再创建任务分支、独立 Worktree 和主 Agent 会话。'),
            h('li', null, h('b', null, '主 Agent：'), '在已有任务会话中继续，发送前核对执行器、模型、思考强度和会话权限。'))),
        h('div', { className: 'fp-guide-prompt-example' },
          h('span', null, '推荐写法'),
          h('p', null, '目标：修复登录页按钮溢出。'),
          h('p', null, '范围：仅改登录页样式与测试。'),
          h('p', null, '约束：保留视觉风格，不加依赖。'),
          h('p', null, '验收：375px 宽度无滚动，测试通过。'))),
      h('div', { className: 'fp-guide-tip' },
        h('b', null, '权限与确认'),
        h('span', null, '普通会话消息按当前会话权限执行，不会每次额外弹出修改范围确认；发送前选好只读、允许修改 Worktree 或完全访问（完全访问需确认），并写清边界。')))

    const flowItems = [
      ['核对执行器', '在主 Agent 会话中选择执行器、模型、思考强度和权限：只读、允许修改 Worktree，或经确认后使用完全访问。'],
      ['分派子任务', '按可独立交付的功能切片派发子任务；同一 Worktree 的写任务串行执行，避免互相覆盖。'],
      ['跟踪执行', '展开子任务可查看工具调用、命令输出、文件变更与异常；协作工作台支持筛选和聚焦。'],
      ['协作与排队', '支持附件与视图切换；运行中排队的消息可逐条撤销。只读侧边聊天继承上下文快照，不写回主会话，删除后可随最新主对话重建。']
    ]

    const collaborate = h('section', { id: 'usage-collaborate', className: 'fp-guide-section' },
      h(StepHeading, { number: '03', title: '用看板与主 Agent 推进' },
        '看板负责状态与领取，主 Agent 负责执行、子任务、排队和只读侧边聊天。'),
      h('ol', { className: 'fp-guide-flow-list' }, flowItems.map(([title, description], index) =>
        h('li', { key: title },
          h('span', null, String(index + 1)),
          h('div', null, h('h3', null, title), h('p', null, description))))),
      h('div', { className: 'fp-guide-check' },
        h('strong', null, '调度上限'),
        h('span', null, '打开左下角“设置 → 高级设置”，可分别调整全局调度并发上限（1–15）、子任务执行并发（1–15，默认 4）和单会话未完成子任务上限（1–64，默认 16）。')),
      h('div', { className: 'fp-guide-tip' },
        h('b', null, '批量清理'),
        h('span', null, '主 Agent 左侧栏右上角的垃圾桶图标用于一键清除已完成工作树或对话，不是“更多”三点菜单。')),
      h('div', { className: 'fp-guide-shortcuts' }, shortcuts.map(item =>
        h(Shortcut, { key: item.page, ...item, onNavigate }))))

    const deliveryCards = [
      ['检查', '核对真实差异', '在 Git 树检查分支、Worktree 与文件差异，确认没有无关或敏感内容。'],
      ['验证', '运行测试与独立审查', '核对验证结果与当前改动一致；代码、基线或环境变化后需重新验证。'],
      ['提交', '确认 Commit / PR 预览', '可生成 Commit 或 PR 预览并确认；绑定主工作树时，提交全部未提交改动前会要求确认。'],
      ['交付', '一键 PR', '确认后依次执行 Commit 文案 → Commit → PR 文案 → Push → 创建或更新 PR。']
    ]

    const endShortcuts = [
      { page: 8, icon: '⑂', title: '打开 Git 树', description: '检查本次分支和文件差异' },
      { page: 6, icon: '◎', title: '打开主 Agent', description: '继续协作、提交或创建 PR' },
      { page: 9, icon: '⇄', title: '打开冲突合并', description: '处理远端 PR 与分支冲突' }
    ]

    const deliver = h('section', { id: 'usage-deliver', className: 'fp-guide-section' },
      h(StepHeading, { number: '04', title: '核对改动并完成交付' },
        '先看真实差异和验证结果，再决定是否接受、提交和创建 PR。'),
      h('div', { className: 'fp-guide-delivery-grid' }, deliveryCards.map(([label, title, description]) =>
        h('article', { key: label },
          h('span', null, label),
          h('h3', null, title),
          h('p', null, description)))),
      h('div', { className: 'fp-guide-check' },
        h('strong', null, '冲突合并'),
        h('span', null, '远端 PR 合并按仓库锁逐条处理，在长期集成工作树核对最新目标。本机 Worktree 合并从本地 main 或所选目标创建候选，按勾选顺序试合并和验证。人工验收后才快进本地目标，源工作树保留，全程不建 PR、不推送。')),
      h('div', { className: 'fp-guide-tip' },
        h('b', null, '验收与清理'),
        h('span', null, '本机合并需要逐条人工验收。远端 PR 默认逐条人工验收，也可仅对本批次选择自动合并。每条 PR 受修复轮次与时间预算约束。清理工作树时保留分支、提交、恢复引用、会话记录和长期集成工作树。')),
      h('div', { className: 'fp-guide-shortcuts fp-guide-shortcuts-end' }, endShortcuts.map(item =>
        h(Shortcut, { key: item.page, ...item, onNavigate }))))

    const faqs = [
      ['为什么主 Agent 只分析，不改文件？', '查看主 Agent 会话当前权限：只读只能分析，允许修改 Worktree 才能改任务工作树；完全访问可触及工作树外内容，开启前需要确认。权限正确时，再检查任务是否写明目标文件和修改范围。'],
      ['修改会不会直接影响原仓库？', '领取需求后创建的任务在独立 Worktree 中开发；但若会话绑定主工作树或开启完全访问，改动可能超出该 Worktree。交付前应在 Git 树核对真实差异。'],
      ['任务排队或执行失败怎么办？', '先查看“设置 → 高级设置”里的全局调度并发（1–15）、子任务执行并发（1–15）和单会话未完成子任务上限（默认 16，可调 1–64），再查看“Agent 规则”的执行器与路由。失败时展开工具调用、命令与异常，修正配置或任务范围后重试。'],
      ['在 Git 树看到意外改动怎么办？', '先停止接受、提交或一键 PR。核对会话绑定的工作树路径、当前权限模式和子 Agent 的写入结果，只保留需求相关文件后重新验证。'],
      ['什么时候进入“冲突合并 Agent”？', '合并本地开发分支或处理远端 PR 时使用。两种模式都在隔离目录处理冲突并运行固定交付检查。源或目标分支发生变化后需要重新验证。']
    ]

    const faq = h('section', { id: 'usage-faq', className: 'fp-guide-section' },
      h(StepHeading, { number: '05', title: '常见问题' },
        '多数问题来自模型、权限或任务边界没有选对，先检查这三项。'),
      h('div', { className: 'fp-guide-faq-list' }, faqs.map(([question, answer]) =>
        h('details', { key: question },
          h('summary', null, question),
          h('p', null, answer)))))

    const hero = h('header', { className: 'fp-guide-hero' },
      h('div', { className: 'fp-guide-hero-copy' },
        h('h1', { id: 'usage-guide-title' }, '把一条需求，稳妥地送到可审查的交付'),
        h('p', { className: 'fp-guide-lead' },
          '对话、需求、Agent、Git 分支与独立 Worktree 在同一条工作流里；默认只读，会话权限、提交、推送与合并由你确认。'),
        h('div', { className: 'fp-guide-hero-actions' },
          h(Button, { variant: 'filled', onClick: () => onNavigate?.(8) }, '打开 Git 树'),
          h(Button, { onClick: () => jump('usage-prepare') }, '先完成准备'))),
      h('div', { className: 'fp-guide-route', 'aria-label': '使用流程' }, route.map(([number, title, description]) =>
        h('div', { key: number, className: 'fp-guide-route-step' },
          h('strong', null, number),
          h('span', null, h('b', null, title), h('small', null, description))))))

    const nav = h('nav', { className: 'fp-guide-toc', 'aria-label': '使用指南目录' },
      h('span', { className: 'fp-guide-toc-title' }, '本页目录'),
      sections.map(section =>
        h('button', {
          type: 'button',
          key: section.id,
          'aria-current': active === section.id ? 'location' : undefined,
          onClick: () => jump(section.id)
        }, h('span', null, section.number), section.label)))

    return h('section', { className: 'fp-guide-page', ref: pageRef, 'aria-labelledby': 'usage-guide-title' },
      h('div', { className: 'fp-guide-shell' },
        hero,
        h('div', { className: 'fp-guide-layout' },
          h('div', { className: 'fp-guide-toc-dock' }, nav),
          h('div', { className: 'fp-guide-content' }, prepare, start, collaborate, deliver, faq))))
  }
}
