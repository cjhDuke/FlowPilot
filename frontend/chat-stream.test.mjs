import test from 'node:test';
import assert from 'node:assert/strict';
import { streamChat } from './dist/chat-stream.js';

function responseFrom(chunks, { status = 200, headers = {} } = {}) {
  return new Response(new ReadableStream({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(typeof chunk === 'string' ? new TextEncoder().encode(chunk) : chunk);
      controller.close();
    },
  }), { status, headers });
}

test('posts the expected payload, decodes split UTF-8 NDJSON and calls onDelta on arrival', async () => {
  const enc = new TextEncoder();
  const event = enc.encode('{"type":"delta","text":"你好🙂"}\n');
  const splitAt = event.indexOf(0xF0) + 2;
  const arrival = [];
  let resolveDelta;
  const deltaSeen = new Promise((resolve) => { resolveDelta = resolve; });
  let request;
  globalThis.fetch = async (url, options) => {
    request = { url, options };
    return new Response(new ReadableStream({
      async start(controller) {
        controller.enqueue(event.slice(0, splitAt));
        controller.enqueue(event.slice(splitAt));
        await deltaSeen;
        controller.enqueue(enc.encode('{"type":"done","status":"reply"}\n'));
        controller.close();
      },
    }));
  };
  const result = await streamChat({
    task: '任务', connection: { model: 'm' }, key: 'secret-token', projectId: undefined,
    history: [{ role: 'user', content: '之前' }], onDelta: (text) => { arrival.push(text); resolveDelta(); },
  });
  assert.deepEqual(arrival, ['你好🙂']);
  assert.equal(result.status, 'reply');
  assert.equal(request.url, '/api/chat');
  assert.equal(request.options.method, 'POST');
  assert.equal(request.options.headers.Authorization, 'Bearer secret-token');
  assert.deepEqual(JSON.parse(request.options.body), {
    task: '任务', connection: { model: 'm' }, project_id: null,
    history: [{ role: 'user', content: '之前' }],
  });
  assert.equal(request.options.body.includes('secret-token'), false);
});

test('returns a draft terminal event with workflow', async () => {
  globalThis.fetch = async () => responseFrom(['{"type":"done","status":"draft","workflow":{"nodes":[]}}']);
  assert.deepEqual(await streamChat({ task: 't', connection: {}, key: 'k' }), {
    type: 'done', status: 'draft', workflow: { nodes: [] },
  });
});

test('throws safe server error events and surfaces string HTTP detail only', async () => {
  globalThis.fetch = async () => responseFrom(['{"type":"error","message":"请补充任务信息"}\n']);
  await assert.rejects(streamChat({ task: '', connection: {}, key: 'never-show-this' }), /请补充任务信息/);
  globalThis.fetch = async () => new Response(JSON.stringify({ detail: '请求参数无效' }), { status: 422 });
  await assert.rejects(streamChat({ task: '', connection: {}, key: 'never-show-this' }), /请求参数无效/);
  globalThis.fetch = async () => new Response(JSON.stringify({ detail: { token: 'secret' } }), { status: 500 });
  await assert.rejects(streamChat({ task: '', connection: {}, key: 'never-show-this' }), (error) => {
    assert.match(error.message, /服务器暂时/);
    assert.equal(error.message.includes('secret'), false);
    return true;
  });
});

test('reports interrupted streams and missing terminal events', async () => {
  globalThis.fetch = async () => new Response(new ReadableStream({
    start(controller) { controller.enqueue(new TextEncoder().encode('{"type":"delta","text":"部分"}\n')); controller.error(new TypeError('socket dropped')); },
  }));
  await assert.rejects(streamChat({ task: 't', connection: {}, key: 'k' }), /网络连接失败/);
  globalThis.fetch = async () => responseFrom(['{"type":"delta","text":"部分"}\n']);
  await assert.rejects(streamChat({ task: 't', connection: {}, key: 'k' }), /意外结束/);
});

test('passes AbortSignal to fetch and preserves cancellation', async () => {
  const controller = new AbortController();
  let receivedSignal;
  globalThis.fetch = async (_url, options) => {
    receivedSignal = options.signal;
    return new Response(new ReadableStream({
      start(stream) { options.signal.addEventListener('abort', () => stream.error(new DOMException('Aborted', 'AbortError')), { once: true }); },
    }));
  };
  const pending = streamChat({ task: 't', connection: {}, key: 'k', signal: controller.signal });
  controller.abort();
  assert.equal(receivedSignal, controller.signal);
  await assert.rejects(pending, (error) => error.name === 'AbortError');
});
