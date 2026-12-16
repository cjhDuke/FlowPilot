// One left-nav module with two internal views: requirements and Git topology.
export function createCollaboration(React, glass, Kanban, GitTree) {
  const {createElement: h, useState} = React
  const {SegmentedControl} = glass
  return function Collaboration({models, proMode}) {
    // 默认视图改为 'git'（Git 树）
    const [view, setView] = useState('git')
    return h('section', {className: 'collab-page'},
      h('div', {className: 'collab-head'},
        h('div', {className: 'collab-title'},
          h('h1', null, proMode ? '协作开发' : 'Git 树')),
        proMode && h(SegmentedControl, {className: 'collab-switch', size: 'lg',
          items: [{value: 'git', label: 'Git 树'}, {value: 'board', label: '需求看板'}],
          value: view, onValueChange: setView, 'aria-label': '协作开发视图'})),
      view === 'board' && proMode ? h(Kanban, {models}) : h(GitTree, {models}))
  }
}
