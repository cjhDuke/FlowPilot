const randomId = () => crypto.randomUUID().replaceAll("-", "");

function validateConnection(connection) {
  if (!connection || typeof connection !== "object") throw new Error("请先配置模型连接。");
  const { protocol, base_url: baseUrl, model = "" } = connection;
  if (!["openai", "anthropic"].includes(protocol)) throw new Error("模型协议无效。");
  if (typeof baseUrl !== "string" || !baseUrl.trim()) throw new Error("请填写模型服务地址。");
  if (typeof model !== "string") throw new Error("模型名称无效。");
  return { protocol, base_url: baseUrl, model };
}

function flowUsesExternal(workflow) {
  return workflow.nodes.some(node =>
    node.tool === "extract" || node.tool === "summarize" ||
    (["risk", "acceptance"].includes(node.tool) && node.params?.mode !== "本地")
  );
}

function reportFlow(fileId, fileName) {
  const stem = fileName.replace(/\.[^.]+$/, "").trim() || "文档";
  return {
    version: 1,
    nodes: [
      { id: "source", tool: "read", params: { file_id: fileId }, x: 0, y: 96 },
      { id: "report", tool: "report", params: { title: `${stem}整理报告` }, x: 280, y: 96 },
    ],
    edges: [{ source: "source", target: "report" }],
  };
}

/** Create a stateful, canvas-free guided task request flow. */
export function createGuidedTask(request, upload, file) {
  if (typeof request !== "function" || typeof upload !== "function") {
    throw new TypeError("request 和 upload 必须是函数。");
  }

  let project = file?.projectId ? {id:file.projectId} : null;
  let uploaded = project ? file : null;
  const operationId = randomId();
  let activeRun = null;
  let completedRun = null;
  let runPromise = null;

  async function ensureProject(task = "") {
    if (project) return project;
    const name = (file?.name || task.trim().slice(0, 80) || "新任务").slice(0, 100);
    const created = await request(`/projects/guided/${operationId}`, "PUT", { name });
    if (!created?.id) throw new Error("创建项目失败：响应中缺少项目 ID。");
    project = { id: created.id, name };
    return project;
  }

  async function ensureFile() {
    if (!file) throw new Error("请先选择文件。");
    const currentProject = await ensureProject();
    if (uploaded) return uploaded;
    const path = `/projects/${currentProject.id}`;
    try {
      uploaded = await upload(path, file);
    } catch (error) {
      // A lost upload response is recoverable by looking up the original filename.
      let files;
      try { files = await request(`${path}/files`); } catch { throw error; }
      uploaded = files.find(item => item.name === file.name);
      if (!uploaded) throw error;
    }
    if (!uploaded?.id) {
      const files = await request(`${path}/files`);
      uploaded = files.find(item => item.name === file.name);
    }
    if (!uploaded?.id) throw new Error("文件上传完成但无法确认文件记录。");
    return uploaded;
  }

  async function prepare({ mode, task = "", connection, key, chat, signal } = {}) {
    if (!["review", "report", "online"].includes(mode)) throw new Error("请选择有效的任务类型。");
    if ((mode === "review" || mode === "report") && !file) throw new Error("此任务需要先选择文件。");
    if (mode === "online") {
      if (!task.trim()) throw new Error("请填写任务描述。");
      validateConnection(connection);
      if (!key) throw new Error("请填写本次使用的 API Key。");
      if (chat && !file) return chat(null);
    }
    const currentProject = await ensureProject(task);
    let workflow;
    let external = false;
    let result;

    if (mode === "review") {
      const asset = await ensureFile();
      workflow = await request(`/projects/${currentProject.id}/collaboration?file_id=${encodeURIComponent(asset.id)}`);
    } else if (mode === "report") {
      const asset = await ensureFile();
      workflow = reportFlow(asset.id, asset.name || file.name);
    } else {
      if (file) await ensureFile();
      signal?.throwIfAborted();
      result = chat ? await chat(currentProject.id, uploaded) : await request(`/projects/${currentProject.id}/plan`, "POST", {
        task: task.trim(), connection: validateConnection(connection),
      }, key);
      if (result?.status !== "draft") return { id: currentProject.id, ...result };
      workflow = result.workflow;
      if (!workflow || !Array.isArray(workflow.nodes) || !Array.isArray(workflow.edges)) {
        throw new Error("模型草稿缺少有效工作流。");
      }
    }

    // Local modes must never send the supplied credentials or request an external workflow.
    external = flowUsesExternal(workflow);
    if (mode !== "online" && external) {
      throw new Error("本地任务包含外发节点，已阻止执行。");
    }
    signal?.throwIfAborted();
    const local = !!result?.local;
    // A resumed chat can use the existing asset, but its canvas may have been edited.
    if (file?.projectId || result?.resumed) return { id:currentProject.id, status:"draft", workflow, external, local, resumed:true };
    await request(`/projects/${currentProject.id}/workflow`, "PUT", workflow);
    return { id: currentProject.id, status: "draft", workflow, external, local };
  }

  async function run(plan, { connection, key, onStart, onProgress, retry = false } = {}) {
    if (!plan || plan.status !== "draft" || !plan.id || !plan.workflow) {
      throw new Error("请先准备有效的任务草稿。");
    }
    const needsExternal = flowUsesExternal(plan.workflow);
    if (needsExternal && plan.external !== true) throw new Error("此工作流需要外发，但尚未获得授权。");
    if (!needsExternal && plan.external === true) throw new Error("本地工作流不能授权外发。");
    if (needsExternal) {
      validateConnection(connection);
      if (!key) throw new Error("请填写本次使用的 API Key。");
    }
    if (completedRun && completedRun.projectId === plan.id && completedRun.workflow === plan.workflow) {
      if (!retry || !['FAILED', 'INTERRUPTED'].includes(completedRun.result.status)) return completedRun.result;
      completedRun = null;
    }
    if (runPromise) return runPromise;
    if (!activeRun || activeRun.projectId !== plan.id || activeRun.workflow !== plan.workflow) {
      activeRun = { id: randomId(), projectId: plan.id, workflow: plan.workflow };
    }
    const runPath = `/projects/${plan.id}/runs`;
    const body = {
      confirmed: true, background: true,
      allow_external: needsExternal,
      workflow: plan.workflow,
      run_id: activeRun.id,
      ...(needsExternal ? { connection: validateConnection(connection) } : {}),
    };
    const chosenRun = activeRun;
    async function record(result) {
      if (result.status === 'RUNNING') {
        chosenRun.uncertain = true;
        let errors = 0;
        while (true) {
          await new Promise(resolve => setTimeout(resolve, 500));
          try {
            const progress = await request('/runs/' + chosenRun.id + '/progress');
            if (!progress || progress.status === 204) throw new Error();
            onProgress?.(progress);
            if (progress.status !== 'RUNNING') {
              result = await request('/runs/' + chosenRun.id);
              break;
            }
            errors = 0;
          } catch {
            if (++errors >= 3) throw new Error('暂时无法获取进度，请查询本次运行。');
          }
        }
      }
      completedRun = {projectId: plan.id, workflow: plan.workflow, result};
      activeRun = null;
      return result;
    }
    runPromise = (async () => {
      onStart?.(chosenRun.id);
      // A prior invocation may have committed while losing its response.
      if (chosenRun.uncertain) {
        const progress = await request(`/runs/${chosenRun.id}/progress`);
        if (progress && progress.status !== 204 && progress.status !== 404) {
          return record(await request(`/runs/${chosenRun.id}`));
        }
        chosenRun.uncertain = false;
      }
      try {
        const completed = await request(runPath, "POST", body, needsExternal ? key : undefined);
        return record(completed);
      } catch (error) {
        // Keep the same UUID. A later explicit retry checks progress before any POST.
        chosenRun.uncertain = true;
        try {
          const progress = await request(`/runs/${chosenRun.id}/progress`);
          if (!progress || progress.status === 204 || progress.status === 404) throw error;
          return record(await request(`/runs/${chosenRun.id}`));
        } catch { throw error; }
      }
    })();
    try { return await runPromise; }
    finally { runPromise = null; }
  }

  return { prepare, run };
}
