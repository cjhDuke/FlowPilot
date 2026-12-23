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
    { page: 5, icon: '▤', title: '需求看板', description: '领取需求，把任务推进到开发与待合并。' },
    { page: 7, icon: '⌘', title: 'Agent 规则', description: '配置可用执行器及其读写权限。' },
    { page: 8, icon: '⑂', title: 'Git 树', description: '查看分支、工作树、改动和差异。' },
    { page: 6, icon: '◎', title: '主 Agent', description: '让主 Agent 规划、分派并整合子任务。' }
  ]

  const route = [
    ['01', '准备', '绑定仓库与执行器'],
    ['02', '发起', '说明目标与边界'],
    ['03', '协作', '分派、执行与追踪'],
    ['04', '交付', '验证、提交与 PR']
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
      const top = root.scrollTop + target.getBoundingClientRect().top - root.getBoundingClientRect().top - 22
      setActive(id)
      root.scrollTo({ top, behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' })
    }

    const prepare = h('section', { id: 'usage-prepare', className: 'fp-guide-section' },
      h(StepHeading, { number: '01', title: '完成首次准备' },
        '先让 FlowPilot 知道代码在哪里、由谁执行，以及能修改哪些文件。'),
      h('div', { className: 'fp-guide-action-grid' },
        h(ActionCard, { label: '绑定代码', title: '选择本地 Git 仓库' },
          h('p', null, '打开左上角“项目设置”，填写 Git 仓库路径并保存。目录应包含 ',
            h('code', null, '.git'),
            '，FlowPilot 不会替普通文件夹初始化仓库。')),
        h(ActionCard, { label: '连接模型', title: '配置供应商与模型' },
          h('p', null, '打开左下角“设置”，在“模型与密钥”中选择供应商、填写密钥并获取或指定模型。任务开始前请确认当前选中的模型。')),
        h(ActionCard, { label: '设定权限', title: '检查 Agent 规则' },
          h('p', null, '在“Agent 规则”中维护可用执行器。只读执行器用于分析代码；需要改文件时，明确选择可写执行器，并限定允许修改的范围和验收条件。')),
        h(ActionCard, { label: '确认环境', title: '先做一次只读检查' },
          h('p', null, '首次绑定仓库时，先在主 Agent 中提出只读问题。确认能读取文件、定位代码后，再进入修改任务。'))),
      h('div', { className: 'fp-guide-check' },
        h('strong', null, '准备完成的标志'),
        h('span', null, '项目设置能看到目标仓库，设置中显示可用模型，Agent 规则中有合适的执行器。')))

    const start = h('section', { id: 'usage-start', className: 'fp-guide-section' },
      h(StepHeading, { number: '02', title: '清楚地说出任务' },
        '好的任务说明应包含目标、范围、约束和验收标准，而不是只写“帮我改一下”。'),
      h('div', { className: 'fp-guide-two-col' },
        h('div', { className: 'fp-guide-panel' },
          h('h3', null, '在保留的协作入口发起'),
          h('ul', null,
            h('li', null, h('b', null, '需求分析：'), '先确定项目目标和范围，再把确认后的需求同步到需求看板。'),
            h('li', null, h('b', null, '需求看板：'), '管理待办与任务拆解，按需求在独立工作树中推进开发。'),
            h('li', null, h('b', null, '主 Agent：'), '说明目标、范围、写权限和验收条件，组织调研、实现与审查。'))),
        h('div', { className: 'fp-guide-prompt-example' },
          h('span', null, '推荐写法'),
          h('p', null, '目标：修复登录页在窄屏下按钮溢出的问题。'),
          h('p', null, '范围：只修改登录页样式与对应测试，不改接口。'),
          h('p', null, '约束：保留现有视觉风格，不新增依赖。'),
          h('p', null, '验收：375px 宽度无横向滚动，现有测试通过。'))),
      h('div', { className: 'fp-guide-tip' },
        h('b', null, '涉及写入或外发前'),
        h('span', null, 'FlowPilot 会先展示计划或确认范围。核对仓库、文件、执行器和发送内容后再确认，不要把密钥、数据库或无关文件放进任务范围。')))

    const flowItems = [
      ['领取需求', '在“需求看板”打开待办卡片，核对目标、分支名和工作树根目录后领取。每条需求在独立工作树中开发，互不影响。'],
      ['配置执行路线', '在“主 Agent”中确认执行器、模型和权限；需要拆分工作时，检查任务路由是否给每类子任务分配了合适的执行器。'],
      ['发送明确的协作指令', '说明目标、允许修改的路径、必须遵守的约束和验证方式。需要调研、实现、审查时，可以让主 Agent 并行处理互不依赖的部分。'],
      ['跟踪并处理结果', '查看子任务状态、运行日志和最终回复。失败时先看具体错误与影响范围，再补充指令重试，不要直接扩大修改范围。']
    ]

    const collaborate = h('section', { id: 'usage-collaborate', className: 'fp-guide-section' },
      h(StepHeading, { number: '03', title: '用看板与主 Agent 推进' },
        '需求进入开发后，用“需求看板”管理状态，用“主 Agent”组织执行和子任务。'),
      h('ol', { className: 'fp-guide-flow-list' }, flowItems.map(([title, description], index) =>
        h('li', { key: title },
          h('span', null, String(index + 1)),
          h('div', null, h('h3', null, title), h('p', null, description))))),
      h('div', { className: 'fp-guide-shortcuts' }, shortcuts.map(item =>
        h(Shortcut, { key: item.page, ...item, onNavigate }))))

    const deliveryCards = [
      ['检查', '在 Git 树查看分支与差异', '打开“Git 树”，核对需求对应分支、工作树路径和每个文件的改动。确认没有把密钥、本地数据或无关文件带入变更。'],
      ['验证', '运行检查并人工复核', '执行项目测试和需求验收步骤。失败时查看失败日志，退回修改并重新验证；不要仅凭 Agent 的文字总结判断通过。'],
      ['提交', '在主 Agent 会话生成 Commit', '确认差异和测试结果后，再让主 Agent 基于当前真实差异生成提交信息。提交前核对暂存范围，避免夹带其他工作。'],
      ['交付', '创建或更新 PR', '在主 Agent 中创建 PR，写清功能变化、兼容性和测试结果。远端分支有冲突时，进入“冲突合并 Agent”同步并处理。']
    ]

    const endShortcuts = [
      { page: 8, icon: '⑂', title: '打开 Git 树', description: '检查本次分支和文件差异' },
      { page: 6, icon: '◎', title: '打开主 Agent', description: '继续协作、提交或创建 PR' },
      { page: 9, icon: '⑂', title: '打开冲突合并', description: '处理远端 PR 与分支冲突' }
    ]

    const deliver = h('section', { id: 'usage-deliver', className: 'fp-guide-section' },
      h(StepHeading, { number: '04', title: '核对改动并完成交付' },
        '先看真实差异和验证结果，再决定是否接受、提交和创建 PR。'),
      h('div', { className: 'fp-guide-delivery-grid' }, deliveryCards.map(([label, title, description]) =>
        h('article', { key: label },
          h('span', null, label),
          h('h3', null, title),
          h('p', null, description)))),
      h('div', { className: 'fp-guide-shortcuts fp-guide-shortcuts-end' }, endShortcuts.map(item =>
        h(Shortcut, { key: item.page, ...item, onNavigate }))))

    const faqs = [
      ['为什么 Agent 只分析，不改文件？', '当前执行器很可能处于只读权限。到“Agent 规则”核对权限，并在任务中明确允许修改的目录和文件；修改任务会先展示范围并等待确认。'],
      ['修改会不会直接影响我的原仓库？', 'FlowPilot 的修改任务在独立 Git 工作树中执行。你仍应在验收前查看 Git 树和差异，确认改动只包含本次需求内容。'],
      ['任务卡住或执行失败怎么办？', '展开失败详情，查看缺失的权限、命令、模型连接或测试错误。修正配置或任务说明后重试；如果换了执行器，也要重新核对它的写权限。'],
      ['在 Git 树看到意外改动怎么办？', '先停止接受或提交。核对工作树路径、任务范围和子 Agent 的写入结果，只保留需求相关文件，再重新运行验证。'],
      ['什么时候需要“冲突合并 Agent”？', '当两个分支修改了同一区域，或远端 PR 已落后于主线时使用。它用于同步远端 PR、定位冲突并提出合并处理；合并前仍需核对差异和测试。']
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
        h('span', { className: 'fp-guide-eyebrow' }, 'FLOWPILOT 使用指南'),
        h('h1', { id: 'usage-guide-title' }, '把一条需求，稳妥地送到可审查的交付'),
        h('p', { className: 'fp-guide-lead' },
          'FlowPilot 把对话、需求、Agent、Git 分支与工作树放在同一条工作流里。按下面的四个阶段操作，你可以在不干扰原仓库的前提下完成分析、修改和验收。'),
        h('div', { className: 'fp-guide-hero-actions' },
          h(Button, { variant: 'filled', onClick: () => onNavigate?.(8) }, '打开 Git 树'),
          h(Button, { onClick: () => jump('usage-prepare') }, '先完成准备')),
        h('p', { className: 'fp-guide-principle' }, '默认只读 · 写操作先确认 · 修改进入独立工作树 · 提交与 PR 由你决定')),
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
        }, h('span', null, section.number), section.label)),
      h('button', { type: 'button', className: 'fp-guide-back-top', onClick: () => jump('usage-guide-title') }, '回到顶部 ↑'))

    return h('section', { className: 'fp-guide-page', ref: pageRef, 'aria-labelledby': 'usage-guide-title' },
      h('div', { className: 'fp-guide-shell' },
        hero,
        h('div', { className: 'fp-guide-layout' },
          nav,
          h('div', { className: 'fp-guide-content' }, prepare, start, collaborate, deliver, faq))))
  }
}
