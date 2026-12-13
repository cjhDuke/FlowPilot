// Each confirmed trial runs a new copy. Only the read-only preview uses the sample snapshot.
export function createTrial(request) {
  const operation = crypto.randomUUID();
  const runId = crypto.randomUUID().replaceAll('-', '');
  let previewPromise;
  let previewData;
  let projectId;
  let runPromise;
  let terminalResult;
  let runIdWasSubmitted = false;

  const say = (callback, message) => {
    if (typeof callback === 'function') callback(message);
  };
  const localSnapshot = (run) => {
    const snapshot = run?.snapshot;
    if (!snapshot || snapshot.nodes?.length !== 6 || !Array.isArray(snapshot.edges)) return false;
    const expectedTools = ['read', 'identify', 'risk', 'acceptance', 'review', 'report'];
    const tools = new Map(snapshot.nodes.map(node => [node.tool, node]));
    return expectedTools.every(tool => tools.has(tool)) &&
      ['risk','acceptance'].every(tool => tools.get(tool).params?.mode === '本地');
  };
  const sameLocalWorkflow = (expected, actual) => {
    if (!localSnapshot({ snapshot: actual }) || expected.nodes.length !== actual.nodes.length || expected.edges.length !== actual.edges.length) return false;
    const clean = (flow) => ({
      ...flow,
      nodes: flow.nodes.map((node) => {
        const copy = { ...node, params: { ...node.params } };
        if (copy.tool === 'read') delete copy.params.file_id;
        return copy;
      }),
    });
    return JSON.stringify(clean(expected)) === JSON.stringify(clean(actual));
  };
  const preview = () => {
    if (!previewPromise) {
      previewPromise = (async () => {
        const run = await request('/samples/team');
        if (!localSnapshot(run)) throw new Error('示例不是预期的六节点本地流程，已停止。');
        previewData = run;
        return run;
      })().catch((error) => { previewPromise = undefined; throw error; });
    }
    return previewPromise;
  };
  const getSubmittedRun = async () => {
    try {
      const progress = await request(`/runs/${runId}/progress`);
      if (progress == null) return null;
      return await request(`/runs/${runId}`);
    } catch {
      throw new Error('还无法确认试跑状态。请检查本地服务后重新查询，系统不会重复运行。');
    }
  };

  return {
    preview,
    async run(onProgress) {
      if (!previewData) throw new Error('请先成功预览本地示例，再手动开始试跑。');
      if (terminalResult) return terminalResult;
      if (runPromise) return runPromise;
      runPromise = (async () => {
        try {
          if (runIdWasSubmitted) {
            say(onProgress, '正在查询上次试跑结果…');
            const existing = await getSubmittedRun();
            if (existing) return existing;
          }
          if (!projectId) {
            say(onProgress, '正在准备示例文件…');
            const copy = await request(`/samples/team/copies/${operation}`, 'PUT');
            if (!copy?.id) throw new Error('创建副本后未收到项目编号。');
            projectId = copy.id;
          }
          say(onProgress, '正在检查是否可以离线运行…');
          const workflow = await request(`/projects/${projectId}/workflow`);
          if (!sameLocalWorkflow(previewData.snapshot, workflow)) throw new Error('副本工作流与本地示例不一致，已停止执行。');
          await request('/validate', 'POST', workflow);
          say(onProgress, '正在评审需求并整理报告…');
          runIdWasSubmitted = true;
          try {
            return await request(`/projects/${projectId}/runs`, 'POST', {
              workflow, confirmed: true, allow_external: false, run_id: runId,
            });
          } catch (error) {
            const existing = await getSubmittedRun();
            if (existing) return existing;
            throw error;
          }
        } catch (error) {
          throw error instanceof TypeError || /fetch|network/i.test(String(error?.message || error))
            ? new Error('试跑遇到网络问题。请检查本地服务，然后选择“重新检查”继续。')
            : error;
        }
      })().then(run => {
        const result = { projectId, run };
        if (run.status !== 'RUNNING') terminalResult = result;
        return result;
      }).finally(() => { runPromise = undefined; });
      return runPromise;
    },
  };
}
