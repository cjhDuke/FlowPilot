const FRIENDLY_NETWORK_ERROR = '网络连接失败，请检查网络后重试。';
const FRIENDLY_RESPONSE_ERROR = '服务器暂时无法处理请求，请稍后重试。';

function responseError(detail) {
  if (typeof detail === 'string' && detail.trim()) return new Error(detail);
  return new Error(FRIENDLY_RESPONSE_ERROR);
}

async function readError(response) {
  try {
    const body = await response.json();
    return responseError(body?.detail);
  } catch {
    return responseError();
  }
}

export async function streamChat({ task, connection, key, projectId, localOnly = false, history = [], summary = '', signal, onDelta }) {
  let response;
  try {
    response = await fetch('/api/chat', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Accept: 'application/x-ndjson',
        Authorization: `Bearer ${key}`,
      },
      body: JSON.stringify({
        task,
        ...(localOnly ? {local_only:true} : {}),
        connection,
        project_id: projectId ?? null,
        history: history.map(({ role, content }) => ({ role, content })),
        ...(summary ? {summary} : {}),
      }),
      signal,
    });
  } catch (error) {
    if (signal?.aborted || error?.name === 'AbortError') throw error;
    throw new Error(FRIENDLY_NETWORK_ERROR);
  }

  if (!response.ok) throw await readError(response);
  if (!response.body) throw new Error('服务器未返回可读取的响应流。');

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let pending = '';
  let terminal;

  const processLine = (line) => {
    if (!line.trim()) return;
    let event;
    try {
      event = JSON.parse(line);
    } catch {
      throw new Error('服务器返回了无法识别的响应。');
    }
    if (event?.type === 'delta' && typeof event.text === 'string') {
      onDelta?.(event.text);
    } else if (event?.type === 'done' && (event.status === 'reply' || event.status === 'draft')) {
      terminal = event;
    } else if (event?.type === 'error' && typeof event.message === 'string') {
      throw new Error(event.message);
    } else if (event?.type === 'done' || event?.type === 'error') {
      throw new Error(FRIENDLY_RESPONSE_ERROR);
    }
  };

  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      pending += decoder.decode(value, { stream: true });
      let newline;
      while ((newline = pending.indexOf('\n')) !== -1) {
        const line = pending.slice(0, newline).replace(/\r$/, '');
        pending = pending.slice(newline + 1);
        processLine(line);
        if (terminal) return terminal;
      }
    }
    pending += decoder.decode();
    if (pending) processLine(pending.replace(/\r$/, ''));
    if (terminal) return terminal;
    throw new Error('响应流意外结束，请重试。');
  } catch (error) {
    if (signal?.aborted || error?.name === 'AbortError') throw error;
    if (error instanceof TypeError) throw new Error(FRIENDLY_NETWORK_ERROR);
    throw error;
  } finally {
    try { await reader.cancel(); } catch { /* stream may already be closed */ }
    reader.releaseLock();
  }
}

export async function summarizeHistory({ connection, key, previous, turns, signal }) {
  let response;
  try {
    response = await fetch('/api/chat/summary', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Accept: 'application/json',
        Authorization: `Bearer ${key}`,
      },
      body: JSON.stringify({
        connection,
        previous: previous || '',
        turns: turns.map(({ role, content }) => ({ role, content })),
      }),
      signal,
    });
  } catch (error) {
    if (signal?.aborted || error?.name === 'AbortError') throw error;
    throw new Error(FRIENDLY_NETWORK_ERROR);
  }
  if (!response.ok) throw await readError(response);
  const data = await response.json();
  return data.summary;
}
