// One left-nav module with two internal views: requirements and Git topology.
export function createCollaboration(React, glass, Kanban, GitTree) {
  const {createElement: h, useState} = React
  const {SegmentedControl} = glass
  return function Collaboration({models, onDispatchToWorkbench, onOpenMainAgent}) {
    const [view, setView] = useState('board')
    return h('section', {className: 'collab-page'},
      h('div', {className: 'collab-head'},
        h('div', {className: 'collab-title'},
          h('h1', null, '协作开发')),
        h(SegmentedControl, {className: 'collab-switch', size: 'lg',
          items: [{value: 'board', label: '需求看板'}, {value: 'git', label: 'Git 树'}],
          value: view, onValueChange: setView, 'aria-label': '协作开发视图'})),
      view === 'board'
        ? h(Kanban, {models, onDispatch: onDispatchToWorkbench, onOpenMainAgent})
        : h(GitTree, {models}))
  }
}
