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
    { page: 8, icon: '⑂', title: 'Git 树', description: '看分支、Worktree 和差异。' },
    { page: 5, icon: '▤', title: '需求看板', description: '领取需求并开始开发。' },
    { page: 7, icon: '⌘', title: 'Agent 规则', description: '管理执行器、路由和约束。' },
    { page: 6, icon: '◎', title: '主 Agent', description: '选权限并派发子任务。' },
    { page: 9, icon: '⇄', title: '冲突合并', description: '处理冲突并验证合并。' },
    { page: 11, icon: '◈', title: '需求分析', description: '整理需求并同步看板。' }
  ]

  const route = [
    ['01', '准备', '绑定仓库和执行器'],
    ['02', '发起', '领取并写清边界'],
    ['03', '协作', '分派任务和排队'],
    ['04', '交付', '验证、提交和合并']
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
        '绑定仓库和执行器，再做一次只读检查。'),
      h('div', { className: 'fp-guide-action-grid' },
        h(ActionCard, { label: '绑定代码', title: '选择或初始化 Git 仓库' },
          h('p', null, '在“项目设置”选择已有仓库；普通或空文件夹确认后才会初始化。')),
        h(ActionCard, { label: '左下角入口', title: '账号、指南和设置' },
          h('p', null, '左下角有账号、使用指南和设置；窄屏从顶部页签打开指南。')),
        h(ActionCard, { label: '主 Agent', title: '启用本机 CLI' },
          h('p', null, '在“Agent 规则 → 执行器”启用 CLI，并配置路由和全局硬约束。主 Agent 不使用“设置”里的模型。')),
        h(ActionCard, { label: '确认环境', title: '先做只读检查' },
          h('p', null, '绑定仓库或更换执行器后，先用只读权限确认能读取文件。'))),
      h('div', { className: 'fp-guide-check' },
        h('strong', null, '准备完成'),
        h('span', null, '仓库已绑定，模型可用于需求分析，CLI 执行器可用。')))

    const start = h('section', { id: 'usage-start', className: 'fp-guide-section' },
      h(StepHeading, { number: '02', title: '领取并写清任务' },
        '新建卡片后先领取，再写清目标、范围、约束和验收。'),
      h('div', { className: 'fp-guide-two-col' },
        h('div', { className: 'fp-guide-panel' },
          h('h3', null, '从想法到任务'),
          h('ul', null,
            h('li', null, h('b', null, '需求分析：'), '整理目标并拆分模块，确认后同步到看板。'),
            h('li', null, h('b', null, '需求看板：'), '新建卡片只是待办；点击“领取”会核对 main，并创建分支、Worktree 和主 Agent 会话。'),
            h('li', null, h('b', null, '主 Agent：'), '在会话中继续，发送前核对执行器、模型、思考强度和权限。'))),
        h('div', { className: 'fp-guide-prompt-example' },
          h('span', null, '任务示例'),
          h('p', null, '目标：修复登录页按钮溢出。'),
          h('p', null, '范围：仅改登录页样式与测试。'),
          h('p', null, '约束：保留视觉风格，不加依赖。'),
          h('p', null, '验收：375px 宽度无滚动，测试通过。'))),
      h('div', { className: 'fp-guide-tip' },
        h('b', null, '权限与确认'),
        h('span', null, '消息按当前会话权限执行。发送前选好只读、允许修改 Worktree 或完全访问（需确认），并写清范围。')))

    const flowItems = [
      ['核对执行器', '选择执行器、模型、思考强度和权限；完全访问需确认。'],
      ['分派子任务', '按可独立交付的功能派发；同一 Worktree 的写任务串行执行。'],
      ['跟踪执行', '展开子任务查看工具调用、输出、文件变更和异常。'],
      ['协作与排队', '排队消息可逐条撤销；只读侧边聊天继承上下文快照，不写回主会话。']
    ]

    const collaborate = h('section', { id: 'usage-collaborate', className: 'fp-guide-section' },
      h(StepHeading, { number: '03', title: '协作执行' },
        '看板管理状态，主 Agent 负责执行、子任务和排队。'),
      h('ol', { className: 'fp-guide-flow-list' }, flowItems.map(([title, description], index) =>
        h('li', { key: title },
          h('span', null, String(index + 1)),
          h('div', null, h('h3', null, title), h('p', null, description))))),
      h('div', { className: 'fp-guide-check' },
        h('strong', null, '调度上限'),
        h('span', null, '在“设置 → 高级设置”调整全局调度并发上限（1–15）；排队中的主 Agent 与子任务不占用执行槽。')),
      h('div', { className: 'fp-guide-tip' },
        h('b', null, '批量清理'),
        h('span', null, '左侧栏右上角的垃圾桶用于清理已完成工作树或对话。')),
      h('div', { className: 'fp-guide-shortcuts' }, shortcuts.map(item =>
        h(Shortcut, { key: item.page, ...item, onNavigate }))))

    const deliveryCards = [
      ['检查', '核对真实差异', '在 Git 树核对分支、Worktree 和文件差异。'],
      ['验证', '运行测试与独立审查', '验证结果需与当前改动一致；改动或环境变化后重新验证。'],
      ['提交', '确认 Commit / PR 预览', '可生成 Commit 或 PR 预览；提交前核对未提交改动。'],
      ['交付', '一键 PR', '确认后依次生成 Commit 文案、提交、生成 PR 文案、推送并创建或更新 PR。']
    ]

    const endShortcuts = [
      { page: 8, icon: '⑂', title: '打开 Git 树', description: '检查本次分支和文件差异' },
      { page: 6, icon: '◎', title: '打开主 Agent', description: '继续协作、提交或创建 PR' },
      { page: 9, icon: '⇄', title: '打开冲突合并', description: '处理远端 PR 与分支冲突' }
    ]

    const deliver = h('section', { id: 'usage-deliver', className: 'fp-guide-section' },
      h(StepHeading, { number: '04', title: '核对改动并完成交付' },
        '先看差异和验证结果，再提交或创建 PR。'),
      h('div', { className: 'fp-guide-delivery-grid' }, deliveryCards.map(([label, title, description]) =>
        h('article', { key: label },
          h('span', null, label),
          h('h3', null, title),
          h('p', null, description)))),
      h('div', { className: 'fp-guide-check' },
        h('strong', null, '冲突合并'),
        h('span', null, '远端 PR 由单 Agent 在隔离集成分支自主处理，整批验证并验收后统一更新远端。本机 Worktree 从本地目标创建候选，按勾选顺序试合并和验证，无需 PR 或推送。')),
      h('div', { className: 'fp-guide-tip' },
        h('b', null, '验收与清理'),
        h('span', null, '本机合并逐条人工验收后只快进本地目标，源工作树保留。远端批次整体验收一次。清理候选时保留分支、提交、会话记录和恢复引用。')),
      h('div', { className: 'fp-guide-shortcuts fp-guide-shortcuts-end' }, endShortcuts.map(item =>
        h(Shortcut, { key: item.page, ...item, onNavigate }))))

    const faqs = [
      ['为什么主 Agent 只分析，不改文件？', '检查权限与任务范围：只读只能分析；允许修改 Worktree 才能改任务工作树；完全访问可超出工作树，需确认。'],
      ['修改会不会直接影响原仓库？', '领取需求后会在独立 Worktree 开发；若绑定主工作树或开启完全访问，改动可能超出该 Worktree。交付前在 Git 树核对差异。'],
      ['任务排队或执行失败怎么办？', '先检查“设置 → 高级设置”的全局调度并发（1–15），再查看“Agent 规则”的执行器与路由；失败时展开工具调用、命令和异常，修正后重试。'],
      ['在 Git 树看到意外改动怎么办？', '先停止接受、提交或一键 PR。核对会话绑定的 Worktree、权限和子 Agent 写入，只保留需求相关文件后重新验证。'],
      ['什么时候进入“冲突合并 Agent”？', '合并本地开发分支或处理远端 PR 时使用。两种模式都在隔离目录处理冲突并运行固定交付检查。源或目标分支发生变化后需要重新验证。']
    ]

    const faq = h('section', { id: 'usage-faq', className: 'fp-guide-section' },
      h(StepHeading, { number: '05', title: '常见问题' },
        '先检查模型、权限和任务边界。'),
      h('div', { className: 'fp-guide-faq-list' }, faqs.map(([question, answer]) =>
        h('details', { key: question },
          h('summary', null, question),
          h('p', null, answer)))))

    const hero = h('header', { className: 'fp-guide-hero' },
      h('div', { className: 'fp-guide-hero-copy' },
        h('h1', { id: 'usage-guide-title' }, '从需求到交付'),
        h('p', { className: 'fp-guide-lead' },
          '绑定仓库、领取任务、协作执行，最后验证并交付。'),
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
