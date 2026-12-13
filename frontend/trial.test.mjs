import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { createTrial } from './dist/trial.js';

const sample = JSON.parse(await readFile(new URL('../examples/样例/需求协作回放.json', import.meta.url), 'utf8')).run;
const copyFlow = structuredClone(sample.snapshot);
copyFlow.nodes.find((node) => node.tool === 'read').params.file_id = 'new-file-id';
const goodRun = { id: 'run', status: 'SUCCESS', steps: [], snapshot: copyFlow };
const notFound = () => Object.assign(new Error('404 not found'), { status: 404 });

function mockRequest(overrides = {}) {
  const calls = [];
  const request = async (path, method = 'GET', body) => {
    calls.push({ path, method, body });
    if (overrides[path]) return overrides[path]({ path, method, body, calls });
    if (path === '/samples/team') return sample;
    if (path.startsWith('/samples/team/copies/')) return { id: 'project' };
    if (path === '/projects/project/workflow') return copyFlow;
    if (path === '/validate') return { order: [] };
    if (path.startsWith('/runs/') && path.endsWith('/progress')) return overrides[path]?.({ path, method, body, calls }) ?? null;
    if (path.startsWith('/runs/')) return overrides[path]?.({ path, method, body, calls }) ?? (() => { throw notFound(); })();
    if (path === '/projects/project/runs') return overrides[path]?.({ path, method, body, calls }) ?? { ...goodRun, id: body.run_id };
    throw new Error(`unexpected request ${path}`);
  };
  return { request, calls };
}

test('成功预览后执行本地副本，明确禁止外发', async () => {
  const { request, calls } = mockRequest();
  const trial = createTrial(request);
  assert.equal(await trial.preview(), sample);
  const messages = [];
  const result = await trial.run((message) => messages.push(message));
  const post = calls.find((call) => call.method === 'POST' && call.path.endsWith('/runs'));
  assert.equal(result.run.id, post.body.run_id);
  assert.equal(result.run.status, goodRun.status);
  assert.equal(post.body.confirmed, true);
  assert.equal(post.body.allow_external, false);
  assert.match(post.body.run_id, /^[0-9a-f]{32}$/i);
  assert.ok(messages.length);
  assert.equal(calls.some((call) => call.path.includes('/workflow') && call.method === 'PUT'), false);
});

test('外部或不匹配流程被拒绝，且不会创建运行', async () => {
  const externalFlow = structuredClone(copyFlow);
  externalFlow.nodes.find((node) => node.tool === 'risk').params.mode = 'DeepSeek';
  const { request, calls } = mockRequest({ '/projects/project/workflow': async () => externalFlow });
  const trial = createTrial(request);
  await trial.preview();
  await assert.rejects(trial.run(), /不一致|本地/);
  assert.equal(calls.some((call) => call.path.endsWith('/runs') && call.method === 'POST'), false);
});

test('网络失败后重试复用副本操作和 run_id，并先查询既有运行', async () => {
  let failed = false;
  const { request, calls } = mockRequest({
    '/projects/project/runs': async () => {
      if (!failed) { failed = true; throw new TypeError('fetch failed'); }
      return goodRun;
    },
  });
  const trial = createTrial(request);
  await trial.preview();
  await assert.rejects(trial.run(), /网络问题/);
  const firstPost = calls.find((call) => call.method === 'POST' && call.path.endsWith('/runs'));
  const result = await trial.run();
  const posts = calls.filter((call) => call.method === 'POST' && call.path.endsWith('/runs'));
  const copies = calls.filter((call) => call.method === 'PUT');
  assert.equal(result.run, goodRun);
  assert.equal(posts.length, 2);
  assert.ok(posts.every((call) => call.body.run_id === firstPost.body.run_id));
  assert.equal(copies.length, 1);
  assert.equal(calls.filter((call) => call.path === `/runs/${firstPost.body.run_id}/progress`).length, 2);
});

test('提交成功但响应丢失时，按后端的运行编号找回并缓存报告', async () => {
  let persisted;
  const { request, calls } = mockRequest({
    '/projects/project/runs': async ({ body }) => {
      persisted = { ...goodRun, id: body.run_id };
      throw new TypeError('fetch failed');
    },
  });
  const queries = [];
  const wrapped = async (path, method, body) => {
    if (!path.startsWith('/runs/')) return request(path, method, body);
    queries.push(path);
    return path.endsWith('/progress') ? { status: persisted.status, steps: [] } : persisted;
  };
  const trial = createTrial(wrapped);
  await trial.preview();
  const result = await trial.run();
  assert.equal(result.run, persisted);
  const id = calls.find((call) => call.method === 'POST' && call.path.endsWith('/runs')).body.run_id;
  assert.equal(await trial.run(), result);
  assert.deepEqual(queries,[`/runs/${id}/progress`, `/runs/${id}`]);
  assert.equal(calls.filter((call) => call.method === 'POST' && call.path.endsWith('/runs')).length, 1);
});

test('没有成功预览时不能写入，缺少验收步骤的样例不能试跑', async () => {
  const invalid = structuredClone(sample);
  invalid.snapshot.nodes.find(n => n.tool==='acceptance').tool='risk';
  const {request,calls}=mockRequest({'/samples/team':async()=>invalid});
  const trial=createTrial(request);
  await assert.rejects(trial.run(),/预览/);
  await assert.rejects(trial.preview(),/本地流程/);
  await assert.rejects(trial.run(),/预览/);
  assert.equal(calls.filter(call=>call.method!=='GET').length,0);
});

test('并发 run 共用同一请求，不重复提交', async () => {
  let release;
  const gate = new Promise((resolve) => { release = resolve; });
  const { request, calls } = mockRequest({
    '/projects/project/runs': async ({ body }) => { await gate; return { ...goodRun, id: body.run_id }; },
  });
  const trial = createTrial(request);
  await trial.preview();
  const first = trial.run();
  const second = trial.run();
  release();
  assert.deepEqual(await first, await second);
  assert.equal(calls.filter((call) => call.method === 'POST' && call.path.endsWith('/runs')).length, 1);
});

test('后端业务失败作为完整 run 返回，不冒充成功', async () => {
  const failedRun = { ...goodRun, status: 'FAILED', error: '业务错误' };
  const { request } = mockRequest({ '/projects/project/runs': async () => failedRun });
  const trial = createTrial(request);
  await trial.preview();
  const result = await trial.run();
  assert.equal(result.run, failedRun);
  assert.equal(result.run.status, 'FAILED');
});
