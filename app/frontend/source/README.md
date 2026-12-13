# React 工作流前端源码

这里保存了从项目本地 `main` 分支恢复的 React、TypeScript 和 Vite 源码。原始文件此前放在 `02-代码管理/frontend`，没有进入 v1.0.0 的 GitHub 仓库。

这份源码对应早期工作台。它能说明 React Flow 画布、节点参数、工具栏和后端请求的原始实现，但不是当前玻璃质感主界面的完整源代码，也不能单独重建仓库中的 `dist/assets/index-BZ97gVYu.js`。当前发布页面的 shell、rail、toolbar、controls、动效和液态玻璃适配器以 `../dist/` 下的 JavaScript/CSS 为可读源码，React Flow 主画布的最新版 TSX 源文件在桌面工程中没有找到。发行版保留了经过验证的完整编译页面。

如需单独构建这份早期工作台，在此目录执行：

```powershell
corepack pnpm install --frozen-lockfile
corepack pnpm build
```

输出写入本目录的 `dist/`，不会覆盖正式运行的 `app/frontend/dist/`。

