/* ==========================================================================
   FlowPilot - A 阶段交互原型业务逻辑 (app.js)
   ========================================================================== */

document.addEventListener('DOMContentLoaded', () => {
  // 状态与数据管理
  let currentState = '2'; // 默认状态 2: 已选项目
  let currentNavScheme = 'A'; // 默认方案 A
  let currentViewport = 'desktop'; // 默认桌面宽屏
  let currentProject = 'personal-portfolio-website-2026-redesign';
  let currentMode = 'read'; // read, debug, modify
  let currentTool = 'codex'; // codex, aliyun
  
  // 验收状态跟踪
  let autoTestPassed = false;
  let manualPassed = false;

  // 项目草稿隔离存储
  const projectDrafts = {
    'personal-portfolio-website-2026-redesign': {
      prompt: '',
      mode: 'read',
      tool: 'codex',
      recentTasks: [
        { title: '手机导航菜单折叠', type: '副本修改', status: '等你验收', stateTarget: '5', btnText: '查看改动', badgeClass: 'badge-modify' },
        { title: '手机上导航菜单太宽，帮我看看', type: '只读分析', status: '已有分析', stateTarget: '4', btnText: '查看建议', badgeClass: 'badge-read' }
      ]
    },
    'flowpilot-desktop-app': {
      prompt: '',
      mode: 'read',
      tool: 'codex',
      recentTasks: [
        { title: '桌面托盘图标适配 Windows 11 黑暗模式', type: '只读分析', status: '已有分析', stateTarget: '4', btnText: '查看建议', badgeClass: 'badge-read' }
      ]
    }
  };

  // DOM 元素引用
  const viewportWrapper = document.getElementById('viewportWrapper');
  const sidebarNavList = document.getElementById('sidebarNavList');
  const toastContainer = document.getElementById('toastContainer');
  
  // 状态面板集合
  const panels = {
    '1': document.getElementById('panel-state-1'),
    '2': document.getElementById('panel-state-2'),
    '3': document.getElementById('panel-state-3'),
    '4': document.getElementById('panel-state-4'),
    '5': document.getElementById('panel-state-5'),
    '6': document.getElementById('panel-state-6'),
    'docHome': document.getElementById('panel-doc-home')
  };

  // 控制条按钮
  const stateButtons = document.querySelectorAll('#stateSwitchButtons .ctrl-btn');
  const schemeButtons = document.querySelectorAll('#navSchemeButtons .ctrl-btn');
  const viewportButtons = document.querySelectorAll('#viewportButtons .ctrl-btn');

  // Toast 提示函数
  function showToast(msg) {
    if (!toastContainer) return;
    const toast = document.createElement('div');
    toast.className = 'toast-item';
    toast.textContent = msg;
    toastContainer.appendChild(toast);
    setTimeout(() => {
      toast.remove();
    }, 2500);
  }

  // ================= 1. 顶部控制条交互 =================
  
  // 状态快捷切换
  stateButtons.forEach(btn => {
    btn.addEventListener('click', () => {
      const targetState = btn.getAttribute('data-state');
      switchState(targetState);
    });
  });

  // 导航方案切换
  schemeButtons.forEach(btn => {
    btn.addEventListener('click', () => {
      currentNavScheme = btn.getAttribute('data-scheme');
      schemeButtons.forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      renderSidebar();
    });
  });

  // 视口预览切换
  viewportButtons.forEach(btn => {
    btn.addEventListener('click', () => {
      currentViewport = btn.getAttribute('data-viewport');
      viewportButtons.forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      
      if (currentViewport === '390') {
        viewportWrapper.className = 'viewport-wrapper mobile-390-view';
      } else {
        viewportWrapper.className = 'viewport-wrapper desktop-view';
      }
    });
  });

  // 切换状态核心函数放在前面
  window.switchState = function(targetState) {
    currentState = targetState;
    
    // 更新控制条高亮
    stateButtons.forEach(b => {
      if (b.getAttribute('data-state') === targetState) {
        b.classList.add('active');
      } else {
        b.classList.remove('active');
      }
    });

    // 切换面板显隐
    Object.keys(panels).forEach(key => {
      if (panels[key]) {
        if (key === targetState) {
          panels[key].style.display = 'block';
        } else {
          panels[key].style.display = 'none';
        }
      }
    });

    // 滚动回顶部
    const mainArea = document.querySelector('.app-main');
    if (mainArea) mainArea.scrollTop = 0;
  };

  // 恢复目标项目的草稿与最近任务定义
  function loadProjectDraft(projectKey) {
    const draft = projectDrafts[projectKey];
    if (!draft) return;

    if (mainPromptInput) {
      mainPromptInput.value = draft.prompt;
      if (previewTaskBtn) {
        previewTaskBtn.disabled = draft.prompt.trim().length === 0;
      }
    }
    setMode(draft.mode, false);
    setTool(draft.tool, false);

    // 渲染对应项目的最近任务
    renderRecentTasks(draft.recentTasks);
  }

  // 渲染侧边导航栏 (方案 A / 方案 B)
  function renderSidebar() {
    sidebarNavList.innerHTML = '';

    if (currentNavScheme === 'A') {
      // 方案 A：保留原首页（5 项：新建任务、工作台、我的项目、对话历史、代码工作台）
      sidebarNavList.innerHTML = `
        <button class="nav-item" id="nav-new-task">新建任务</button>
        <button class="nav-item" id="nav-workbench">工作台</button>
        <button class="nav-item" id="nav-my-projects">我的项目</button>
        <button class="nav-item" id="nav-history">对话历史</button>
        <button class="nav-item active" id="nav-code-workbench">代码工作台</button>
      `;
    } else {
      // 方案 B：代码工作台优先 + 文档工作流分组
      sidebarNavList.innerHTML = `
        <button class="nav-item active" id="nav-code-workbench">代码工作台</button>
        <div class="nav-group-title">文档工作流</div>
        <button class="nav-item" id="nav-doc-new">文档新建</button>
        <button class="nav-item" id="nav-doc-workbench">文档工作台</button>
        <button class="nav-item" id="nav-my-projects">我的项目</button>
        <button class="nav-item" id="nav-history">对话历史</button>
      `;
    }

    bindSidebarEvents();
  }

  function bindSidebarEvents() {
    const navNewTask = document.getElementById('nav-new-task');
    const navDocNew = document.getElementById('nav-doc-new');
    const navCodeWorkbench = document.getElementById('nav-code-workbench');
    const navWorkbench = document.getElementById('nav-workbench');
    const navDocWorkbench = document.getElementById('nav-doc-workbench');
    const navMyProjects = document.getElementById('nav-my-projects');
    const navHistory = document.getElementById('nav-history');
    const gotoCodeWorkbenchFromDoc = document.getElementById('gotoCodeWorkbenchFromDoc');

    if (navNewTask) navNewTask.addEventListener('click', () => switchState('docHome'));
    if (navDocNew) navDocNew.addEventListener('click', () => switchState('docHome'));
    if (gotoCodeWorkbenchFromDoc) gotoCodeWorkbenchFromDoc.addEventListener('click', () => switchState('2'));

    if (navCodeWorkbench) {
      navCodeWorkbench.addEventListener('click', () => {
        switchState('2');
        showToast('已进入：代码工作台');
      });
    }

    if (navWorkbench) navWorkbench.addEventListener('click', () => showToast('已切换至：工作台视图'));
    if (navDocWorkbench) navDocWorkbench.addEventListener('click', () => showToast('已切换至：文档工作台'));
    if (navMyProjects) navMyProjects.addEventListener('click', () => showToast('已打开：我的项目列表'));
    if (navHistory) navHistory.addEventListener('click', () => showToast('已加载：对话历史记录'));
  }

  // (初始化移至 DOMContentLoaded 末尾，避免 const TDZ 问题)

  // ================= 3. 状态 1 交互 (空状态) =================
  const selectGitProjectBtn = document.getElementById('selectGitProjectBtn');
  const selectNonGitFolderBtn = document.getElementById('selectNonGitFolderBtn');
  const nonGitAlert = document.getElementById('nonGitAlert');
  const togglePathInputBtn = document.getElementById('togglePathInputBtn');
  const pathInputDropdown = document.getElementById('pathInputDropdown');
  const confirmPathBtn = document.getElementById('confirmPathBtn');

  if (selectGitProjectBtn) {
    selectGitProjectBtn.addEventListener('click', () => switchState('2'));
  }
  if (selectNonGitFolderBtn) {
    selectNonGitFolderBtn.addEventListener('click', () => {
      nonGitAlert.style.display = 'block';
    });
  }
  if (togglePathInputBtn) {
    togglePathInputBtn.addEventListener('click', () => {
      const isHidden = pathInputDropdown.style.display === 'none';
      pathInputDropdown.style.display = isHidden ? 'block' : 'none';
    });
  }
  if (confirmPathBtn) {
    confirmPathBtn.addEventListener('click', () => switchState('2'));
  }

  // ================= 4. 状态 2 交互 (已选项目与草稿隔离) =================
  const projectDropdownToggle = document.getElementById('projectDropdownToggle');
  const projectDropdownMenu = document.getElementById('projectDropdownMenu');
  const currentProjectNameText = document.getElementById('currentProjectNameText');
  const uncommittedNotice = document.getElementById('uncommittedNotice');
  const mainPromptInput = document.getElementById('mainPromptInput');
  const previewTaskBtn = document.getElementById('previewTaskBtn');
  const readModeHint = document.getElementById('readModeHint');
  const recentTasksContainer = document.querySelector('.recent-tasks-section .task-cards-list');

  // 保存当前项目的草稿
  function saveCurrentProjectDraft() {
    if (!projectDrafts[currentProject]) return;
    projectDrafts[currentProject].prompt = mainPromptInput ? mainPromptInput.value : '';
    projectDrafts[currentProject].mode = currentMode;
    projectDrafts[currentProject].tool = currentTool;
  }

  // 恢复目标项目的草稿与最近任务
  function loadProjectDraft(projectKey) {
    const draft = projectDrafts[projectKey];
    if (!draft) return;

    if (mainPromptInput) {
      mainPromptInput.value = draft.prompt;
      previewTaskBtn.disabled = draft.prompt.trim().length === 0;
    }
    setMode(draft.mode, false);
    setTool(draft.tool, false);

    // 渲染对应项目的最近任务
    renderRecentTasks(draft.recentTasks);
  }

  function renderRecentTasks(tasks) {
    if (!recentTasksContainer) return;
    recentTasksContainer.innerHTML = '';
    
    if (tasks.length === 0) {
      recentTasksContainer.innerHTML = `<div style="font-size: 12px; color: var(--muted); padding: 10px 0;">该项目暂无最近任务。</div>`;
      return;
    }

    tasks.forEach(t => {
      const item = document.createElement('div');
      item.className = 'task-card-item';
      item.innerHTML = `
        <div class="task-item-left">
          <span class="task-title-text">${t.title}</span>
          <div class="task-tags">
            <span class="badge ${t.badgeClass}">${t.type}</span>
            <span class="badge badge-warn">${t.status}</span>
          </div>
        </div>
        <button class="btn btn-sm btn-outline">${t.btnText}</button>
      `;
      const btn = item.querySelector('button');
      btn.addEventListener('click', () => switchState(t.stateTarget));
      recentTasksContainer.appendChild(item);
    });
  }

  if (projectDropdownToggle && projectDropdownMenu) {
    projectDropdownToggle.addEventListener('click', (e) => {
      e.stopPropagation();
      const isHidden = projectDropdownMenu.style.display === 'none';
      projectDropdownMenu.style.display = isHidden ? 'block' : 'none';
    });

    document.addEventListener('click', () => {
      projectDropdownMenu.style.display = 'none';
    });

    const dropdownItems = projectDropdownMenu.querySelectorAll('.dropdown-item');
    dropdownItems.forEach(item => {
      item.addEventListener('click', () => {
        // 先保存当前项目草稿
        saveCurrentProjectDraft();

        dropdownItems.forEach(i => i.classList.remove('active'));
        item.classList.add('active');
        currentProject = item.getAttribute('data-project');
        const name = item.querySelector('.name').textContent;
        currentProjectNameText.textContent = name;
        currentProjectNameText.title = name;

        // 切换未提交改动提示
        if (currentProject === 'flowpilot-desktop-app') {
          if (uncommittedNotice) uncommittedNotice.style.display = 'none';
        } else {
          if (uncommittedNotice) uncommittedNotice.style.display = 'flex';
        }

        // 加载新项目草稿
        loadProjectDraft(currentProject);
        showToast(`已切换至项目：${name}`);
      });
    });
  }

  // 输入监听
  if (mainPromptInput && previewTaskBtn) {
    mainPromptInput.addEventListener('input', () => {
      const val = mainPromptInput.value.trim();
      previewTaskBtn.disabled = val.length === 0;

      if ((val.includes('改') || val.includes('修复') || val.includes('折叠')) && currentMode === 'read') {
        readModeHint.style.display = 'inline-block';
      } else {
        readModeHint.style.display = 'none';
      }
    });
  }

  // 示例芯片
  const exChips = document.querySelectorAll('.ex-chip');
  exChips.forEach(chip => {
    chip.addEventListener('click', () => {
      const text = chip.getAttribute('data-text');
      if (mainPromptInput) {
        mainPromptInput.value = text;
        previewTaskBtn.disabled = false;
        if (text.includes('排查')) setMode('debug');
      }
    });
  });

  // 模式切换
  const modeChips = document.querySelectorAll('.mode-chip');
  modeChips.forEach(chip => {
    chip.addEventListener('click', () => {
      const mode = chip.getAttribute('data-mode');
      setMode(mode, true);
    });
  });

  function setMode(mode, updateGlobal = true) {
    currentMode = mode;
    modeChips.forEach(c => {
      if (c.getAttribute('data-mode') === mode) {
        c.classList.add('active');
      } else {
        c.classList.remove('active');
      }
    });

    if (previewTaskBtn) {
      previewTaskBtn.textContent = (mode === 'modify') ? '预览修改任务 →' : '预览只读任务 →';
    }
  }

  // 更多选项与工具选择
  const toggleMoreOptionsBtn = document.getElementById('toggleMoreOptionsBtn');
  const moreOptionsDrawer = document.getElementById('moreOptionsDrawer');
  const fileSpecifyRow = document.getElementById('fileSpecifyRow');

  if (toggleMoreOptionsBtn && moreOptionsDrawer) {
    toggleMoreOptionsBtn.addEventListener('click', () => {
      const isHidden = moreOptionsDrawer.style.display === 'none';
      moreOptionsDrawer.style.display = isHidden ? 'flex' : 'none';
    });
  }

  const toolButtons = document.querySelectorAll('.tool-btn');
  toolButtons.forEach(btn => {
    btn.addEventListener('click', () => {
      const tool = btn.getAttribute('data-tool');
      setTool(tool, true);
    });
  });

  function setTool(tool, updateGlobal = true) {
    currentTool = tool;
    toolButtons.forEach(b => {
      if (b.getAttribute('data-tool') === tool) {
        b.classList.add('active');
      } else {
        b.classList.remove('active');
      }
    });

    if (fileSpecifyRow) {
      fileSpecifyRow.style.display = (tool === 'aliyun') ? 'flex' : 'none';
    }
  }

  // 预览任务弹窗
  const taskPreviewModal = document.getElementById('taskPreviewModal');
  const closePreviewModalBtn = document.getElementById('closePreviewModalBtn');
  const cancelPreviewBtn = document.getElementById('cancelPreviewBtn');
  const confirmAndStartBtn = document.getElementById('confirmAndStartBtn');
  const previewModalTitle = document.getElementById('previewModalTitle');
  const previewModalBody = document.getElementById('previewModalBody');

  if (previewTaskBtn) {
    previewTaskBtn.addEventListener('click', () => {
      const promptText = mainPromptInput ? mainPromptInput.value : '';
      const isModify = currentMode === 'modify';
      
      previewModalTitle.textContent = isModify ? '修改任务确认预览' : '只读分析任务确认预览';
      previewModalBody.innerHTML = `
        <div style="display: flex; flex-direction: column; gap: 12px;">
          <div><strong>当前项目：</strong><code>${currentProject}</code></div>
          <div><strong>任务类型：</strong>${isModify ? '隔离副本修改任务（将新建本地分支并修改代码）' : '只读分析任务（不修改仓库文件）'}</div>
          <div><strong>执行工具：</strong>${currentTool === 'codex' ? '本机 Codex CLI' : '阿里云在线通道'}</div>
          <div><strong>用户诉求：</strong><q>${promptText}</q></div>
          <div style="background: rgba(65,118,230,0.06); padding: 12px; border-radius: 10px; font-size: 12px; color: var(--navy); line-height: 1.6;">
            <strong>作用范围与边界：</strong>基于最近一次提交（HEAD）在独立副本中执行，不包含原仓库未提交修改。副本隔离文件改动，但进程仍具本机账户权限（非操作系统沙箱），且不会静默切换到其他外发通道。
          </div>
        </div>
      `;
      taskPreviewModal.style.display = 'flex';
    });
  }

  if (closePreviewModalBtn) closePreviewModalBtn.addEventListener('click', () => taskPreviewModal.style.display = 'none');
  if (cancelPreviewBtn) cancelPreviewBtn.addEventListener('click', () => taskPreviewModal.style.display = 'none');
  if (confirmAndStartBtn) {
    confirmAndStartBtn.addEventListener('click', () => {
      taskPreviewModal.style.display = 'none';
      if (currentMode === 'modify') {
        switchState('5');
      } else {
        switchState('4');
      }
    });
  }

  // 项目设置与最近任务跳转
  const openSettingsModalBtn = document.getElementById('openSettingsModalBtn');
  const settingsModal = document.getElementById('settingsModal');
  const closeSettingsModalBtn = document.getElementById('closeSettingsModalBtn');
  const saveSettingsBtn = document.getElementById('saveSettingsBtn');
  const unbindProjectBtn = document.getElementById('unbindProjectBtn');
  const settingsProjectName = document.getElementById('settingsProjectName');

  if (openSettingsModalBtn) {
    openSettingsModalBtn.addEventListener('click', () => {
      if (settingsProjectName) settingsProjectName.textContent = currentProject;
      settingsModal.style.display = 'flex';
    });
  }
  if (closeSettingsModalBtn) closeSettingsModalBtn.addEventListener('click', () => settingsModal.style.display = 'none');
  if (saveSettingsBtn) saveSettingsBtn.addEventListener('click', () => settingsModal.style.display = 'none');
  if (unbindProjectBtn) {
    unbindProjectBtn.addEventListener('click', () => {
      settingsModal.style.display = 'none';
      switchState('1');
    });
  }

  // ================= 5. 状态 3、4、6 基础交互 =================
  const retryCodexLoginBtn = document.getElementById('retryCodexLoginBtn');
  const switchToAliyunBtn = document.getElementById('switchToAliyunBtn');
  const goToSettingsBtn = document.getElementById('goToSettingsBtn');

  if (retryCodexLoginBtn) {
    retryCodexLoginBtn.addEventListener('click', () => {
      showToast('本机 Codex 登录状态检测成功！');
      switchState('2');
    });
  }
  if (switchToAliyunBtn) {
    switchToAliyunBtn.addEventListener('click', () => {
      switchState('2');
      const drawer = document.getElementById('moreOptionsDrawer');
      if (drawer) drawer.style.display = 'flex';
      setTool('aliyun', true);
    });
  }
  if (goToSettingsBtn) {
    goToSettingsBtn.addEventListener('click', () => settingsModal.style.display = 'flex');
  }

  const backToHomeFromState4 = document.getElementById('backToHomeFromState4');
  const applySuggestionsBtn = document.getElementById('applySuggestionsBtn');
  const continueAskingBtn = document.getElementById('continueAskingBtn');

  if (backToHomeFromState4) backToHomeFromState4.addEventListener('click', () => switchState('2'));
  if (continueAskingBtn) continueAskingBtn.addEventListener('click', () => switchState('2'));
  if (applySuggestionsBtn) {
    applySuggestionsBtn.addEventListener('click', () => {
      const checked = Array.from(document.querySelectorAll('#panel-state-4 .report-checkbox:checked'))
        .map(cb => cb.parentElement ? cb.parentElement.textContent.trim() : '')
        .filter(Boolean);
      currentMode = 'modify';
      previewModalTitle.textContent = '按分析建议修改 · 确认预览';
      previewModalBody.innerHTML = `
        <div style="display: flex; flex-direction: column; gap: 12px;">
          <div><strong>当前项目：</strong><code>${currentProject}</code></div>
          <div><strong>任务类型：</strong>隔离副本修改（确认后在副本中修改代码，不影响原分支与线上网站）</div>
          <div><strong>执行工具：</strong>${currentTool === 'codex' ? '本机 Codex CLI' : '阿里云在线通道'}</div>
          <div><strong>原始需求：</strong>手机上导航菜单太宽，帮我看看</div>
          <div><strong>已选建议 (${checked.length} 项)：</strong>
            <ul style="margin: 6px 0 0 18px; padding: 0; font-size: 13px; color: var(--text);">
              ${checked.length ? checked.map(c => `<li>${c}</li>`).join('') : '<li>（未勾选特定建议，按原始需求修改）</li>'}
            </ul>
          </div>
          <div>
            <label style="display: block; font-size: 12px; font-weight: 600; margin-bottom: 4px;">补充验收要求（确认前可修改）：</label>
            <input type="text" class="form-input" value="桌面布局不变" />
          </div>
          <div style="background: rgba(65,118,230,0.06); padding: 12px; border-radius: 10px; font-size: 12px; color: var(--navy); line-height: 1.6;">
            <strong>作用范围与边界：</strong>基于 HEAD 创建独立副本，不含原仓库未提交修改。进程仍具本机账户权限，确认后才开始修改。
          </div>
        </div>
      `;
      taskPreviewModal.style.display = 'flex';
    });
  }

  const backToHomeFromState6 = document.getElementById('backToHomeFromState6');
  const viewEvidenceBtn = document.getElementById('viewEvidenceBtn');
  const copyBranchBtn = document.getElementById('copyBranchBtn');

  if (backToHomeFromState6) backToHomeFromState6.addEventListener('click', () => switchState('2'));
  if (viewEvidenceBtn) viewEvidenceBtn.addEventListener('click', () => switchState('5'));
  if (copyBranchBtn) {
    copyBranchBtn.addEventListener('click', () => {
      navigator.clipboard.writeText('flowpilot/mobile-nav-collapse').then(() => {
        copyBranchBtn.textContent = '已复制！';
        setTimeout(() => copyBranchBtn.textContent = '复制分支名', 2000);
      }).catch(() => showToast('已复制分支名：flowpilot/mobile-nav-collapse'));
    });
  }

  // ================= 6. 状态 5 交互与交付二次确认模态框 =================
  const backToHomeFromState5 = document.getElementById('backToHomeFromState5');
  const toggleChecklistConfigBtn = document.getElementById('toggleChecklistConfigBtn');
  const checklistConfigDrawer = document.getElementById('checklistConfigDrawer');
  const toggleDiffViewBtn = document.getElementById('toggleDiffViewBtn');
  const openFeedbackBoxBtn = document.getElementById('openFeedbackBoxBtn');
  const feedbackInputDrawer = document.getElementById('feedbackInputDrawer');
  const returnAndReverifyBtn = document.getElementById('returnAndReverifyBtn');
  const cancelFeedbackBtn = document.getElementById('cancelFeedbackBtn');
  const toggleTechDetailsBtn = document.getElementById('toggleTechDetailsBtn');
  const techDetailsContent = document.getElementById('techDetailsContent');

  const manualNoteInput = document.getElementById('manualNoteInput');
  const registerManualPassBtn = document.getElementById('registerManualPassBtn');
  const manualStatusDot = document.getElementById('manualStatusDot');
  const manualBadge = document.getElementById('manualBadge');
  const acceptDeliveryBtn = document.getElementById('acceptDeliveryBtn');
  const deliveryStatusMsg = document.getElementById('deliveryStatusMsg');
  const state5StatusBadge = document.getElementById('state5StatusBadge');
  const autoTestCheckCard = document.getElementById('autoTestCheckCard');
  const exitCodeVal = document.getElementById('exitCodeVal');

  // 交付二次确认弹窗元素
  const deliveryConfirmModal = document.getElementById('deliveryConfirmModal');
  const closeDeliveryModalBtn = document.getElementById('closeDeliveryModalBtn');
  const cancelDeliveryModalBtn = document.getElementById('cancelDeliveryModalBtn');
  const confirmDeliveryModalBtn = document.getElementById('confirmDeliveryModalBtn');

  if (backToHomeFromState5) backToHomeFromState5.addEventListener('click', () => switchState('2'));

  if (toggleChecklistConfigBtn && checklistConfigDrawer) {
    toggleChecklistConfigBtn.addEventListener('click', () => {
      const isHidden = checklistConfigDrawer.style.display === 'none';
      checklistConfigDrawer.style.display = isHidden ? 'block' : 'none';
    });
  }

  if (toggleTechDetailsBtn && techDetailsContent) {
    toggleTechDetailsBtn.addEventListener('click', () => {
      const isHidden = techDetailsContent.style.display === 'none';
      techDetailsContent.style.display = isHidden ? 'block' : 'none';
    });
  }

  if (openFeedbackBoxBtn && feedbackInputDrawer) {
    openFeedbackBoxBtn.addEventListener('click', () => {
      feedbackInputDrawer.style.display = 'block';
    });
  }

  if (cancelFeedbackBtn && feedbackInputDrawer) {
    cancelFeedbackBtn.addEventListener('click', () => {
      feedbackInputDrawer.style.display = 'none';
    });
  }

  if (returnAndReverifyBtn) {
    returnAndReverifyBtn.addEventListener('click', () => {
      feedbackInputDrawer.style.display = 'none';
      autoTestPassed = true;
      
      if (autoTestCheckCard) {
        autoTestCheckCard.className = 'check-item-card passed-item';
        autoTestCheckCard.querySelector('.item-title-box').innerHTML = `
          <span class="status-dot green"></span>
          <strong>必选 · 自动测试 · Node 导航断点测试</strong>
        `;
        autoTestCheckCard.querySelector('.badge').className = 'badge badge-success';
        autoTestCheckCard.querySelector('.badge').textContent = '通过 (Passed)';
        
        const sumBox = autoTestCheckCard.querySelector('.failure-summary-box');
        if (sumBox) sumBox.style.display = 'none';
        
        const btnsBox = autoTestCheckCard.querySelector('.check-item-btns');
        if (btnsBox) btnsBox.innerHTML = '<span style="font-size: 12px; color: var(--success); font-weight: 600;">已修正并通过验证</span>';
      }

      if (exitCodeVal) {
        exitCodeVal.className = 'text-success';
        exitCodeVal.textContent = '0 (Success)';
      }

      checkDeliveryReady();
      showToast('修正意见已提交，检查重新运行并通过！');
    });
  }

  if (registerManualPassBtn) {
    registerManualPassBtn.addEventListener('click', () => {
      const val = manualNoteInput ? manualNoteInput.value.trim() : '';
      if (!val) {
        showToast('请先填写人工检查观察结果！');
        return;
      }

      manualPassed = true;
      if (manualStatusDot) manualStatusDot.className = 'status-dot green';
      if (manualBadge) {
        manualBadge.className = 'badge badge-success';
        manualBadge.textContent = '人工已登记通过';
      }
      if (manualNoteInput) manualNoteInput.disabled = true;
      registerManualPassBtn.disabled = true;
      registerManualPassBtn.textContent = '已登记通过';

      checkDeliveryReady();
      showToast('人工检查结果已成功登记！');
    });
  }

  function checkDeliveryReady() {
    if (autoTestPassed && manualPassed) {
      if (state5StatusBadge) {
        state5StatusBadge.className = 'badge badge-success-soft';
        state5StatusBadge.textContent = '必选项已全部通过 · 可接受交付';
      }
      if (deliveryStatusMsg) {
        deliveryStatusMsg.style.color = 'var(--success)';
        deliveryStatusMsg.textContent = '所有必选自动检查与人工检查均已通过。';
      }
      if (acceptDeliveryBtn) {
        acceptDeliveryBtn.disabled = false;
      }
    }
  }

  // 点击“接受并交付到本地分支” -> 弹出二次确认弹窗（而非原生 confirm）
  if (acceptDeliveryBtn) {
    acceptDeliveryBtn.addEventListener('click', () => {
      if (deliveryConfirmModal) deliveryConfirmModal.style.display = 'flex';
    });
  }

  if (closeDeliveryModalBtn) closeDeliveryModalBtn.addEventListener('click', () => deliveryConfirmModal.style.display = 'none');
  if (cancelDeliveryModalBtn) cancelDeliveryModalBtn.addEventListener('click', () => deliveryConfirmModal.style.display = 'none');

  if (confirmDeliveryModalBtn) {
    confirmDeliveryModalBtn.addEventListener('click', () => {
      if (deliveryConfirmModal) deliveryConfirmModal.style.display = 'none';
      switchState('6');
      showToast('成功写入本地分支：flowpilot/mobile-nav-collapse');
    });
  }

  // 所有变量与事件绑定完成后执行初始化渲染
  renderSidebar();
  loadProjectDraft(currentProject);
  switchState(currentState);
});
