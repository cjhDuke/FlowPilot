import test from "node:test";
import assert from "node:assert/strict";
import { createGuidedTask } from "./dist/guided-task.js";

const connection = { protocol: "openai", base_url: "https://api.deepseek.com", model: "ds" };
const file = { name: "需求.txt" };

function fixture({ uploadError = false, planReply, unsafeCollaboration = false } = {}) {
  const calls = [];
  let nextId = 0;
  const request = async (path, method = "GET", jsonBody, apiKey) => {
    calls.push({ path, method, jsonBody, apiKey });
    if (path.startsWith("/projects/guided/")) return { id: "project-1" };
    if (path === "/projects/project-1/files") return [{ id: "file-1", name: file.name }];
    if (path.includes("/collaboration")) return {
      version: 1,
      nodes: unsafeCollaboration
        ? [{ id: "e", tool: "extract", params: {} }]
        : [{ id: "read", tool: "read", params: { file_id: "file-1" } }],
      edges: [],
    };
    if (path.endsWith("/plan")) return planReply ?? {
      status: "draft",
      workflow: { version: 1, nodes: [{ id: "r", tool: "report", params: { title: "x" } }], edges: [] },
    };
    if (path.endsWith("/progress")) return { status: "RUNNING", steps: [] };
    if (path.startsWith("/runs/") && method === "GET") return { id: path.split("/")[2], status: "SUCCESS", steps: [] };
    if (path.endsWith("/runs")) return { id: jsonBody.run_id, status: "SUCCESS", steps: [] };
    return jsonBody;
  };
  const upload = async (path, selectedFile) => {
    calls.push({ path: `${path}/files`, method: "UPLOAD", file: selectedFile });
    if (uploadError) throw new Error("upload response lost");
    return { id: "file-1", name: selectedFile.name };
  };
  return { calls, task: createGuidedTask(request, upload, file) };
}

test("review mode uploads once and prepares local collaboration", async () => {
  const { calls, task } = fixture();
  const plan = await task.prepare({ mode: "review" });
  assert.equal(plan.status, "draft");
  assert.equal(plan.external, false);
  assert.equal(calls.filter(call => call.method === "UPLOAD").length, 1);
  assert.ok(calls.some(call => call.path.includes("/collaboration?file_id=file-1")));
  assert.equal(calls.at(-1).path, "/projects/project-1/workflow");
});

test("report mode builds read to report smartly without an external request", async () => {
  const { calls, task } = fixture();
  const plan = await task.prepare({ mode: "report" });
  assert.deepEqual(plan.workflow.nodes.map(node => node.tool), ["read", "report"]);
  assert.equal(plan.workflow.nodes[1].x > plan.workflow.nodes[0].x, true);
  assert.equal(plan.external, false);
  assert.equal(calls.some(call => call.path.endsWith("/plan")), false);
});

test("online mode uploads before planning and sends key only as request auth", async () => {
  const { calls, task } = fixture();
  const plan = await task.prepare({ mode: "online", task: "总结需求", connection, key: "secret" });
  const uploadIndex = calls.findIndex(call => call.method === "UPLOAD");
  const planIndex = calls.findIndex(call => call.path.endsWith("/plan"));
  assert.ok(uploadIndex >= 0 && uploadIndex < planIndex);
  assert.equal(calls[planIndex].apiKey, "secret");
  assert.equal(JSON.stringify(plan).includes("secret"), false);
  assert.equal(plan.external, false);
});

test("clarification is returned without saving a workflow", async () => {
  const { calls, task } = fixture({ planReply: { status: "clarify", message: "请说明范围" } });
  const reply = await task.prepare({ mode: "online", task: "整理", connection, key: "secret" });
  assert.deepEqual(reply, { id: "project-1", status: "clarify", message: "请说明范围" });
  assert.equal(calls.some(call => call.path.endsWith("/workflow")), false);
});

test("retries reuse created project and recover an ambiguous upload by filename", async () => {
  const { calls, task } = fixture({ uploadError: true });
  await task.prepare({ mode: "report" });
  await task.prepare({ mode: "report" });
  assert.equal(calls.filter(call => call.path.startsWith("/projects/guided/")).length, 1);
  assert.equal(calls.filter(call => call.method === "UPLOAD").length, 1);
  assert.ok(calls.filter(call => call.path === "/projects/project-1/files").length >= 1);
});

test("run is explicitly invoked, reports run id and prevents duplicate submissions", async () => {
  const { calls, task } = fixture();
  const plan = await task.prepare({ mode: "report" });
  let runId;
  const first = await task.run(plan, { onStart: id => { runId = id; } });
  const second = await task.run(plan);
  assert.equal(first.id, runId);
  assert.equal(second, first);
  assert.equal(calls.filter(call => call.path.endsWith("/runs") && call.method === "POST").length, 1);
});

test("local modes reject external workflows and run requires explicit external authorization", async () => {
  const unsafe = {
    status: "draft", id: "p", external: false,
    workflow: { version: 1, nodes: [{ id: "e", tool: "extract", params: {} }], edges: [] },
  };
  const { task } = fixture({ unsafeCollaboration: true });
  await assert.rejects(task.prepare({ mode: "review" }), /本地任务包含外发节点/);
  await assert.rejects(task.run(unsafe, { connection, key: "secret" }), /尚未获得授权/);
  assert.equal(JSON.stringify(unsafe).includes("secret"), false);
});

test("ambiguous run retries check progress and reuse the exact run id", async () => {
  const calls = [];
  let posting = true;
  const request = async (path, method = "GET", body) => {
    calls.push({ path, method, body });
    if (path.endsWith("/runs") && method === "POST" && posting) {
      posting = false;
      throw new Error("response lost");
    }
    if (path.endsWith("/progress")) return { status: 204 };
    if (path.startsWith("/runs/") && method === "GET") return { id: path.split("/")[2], status: "SUCCESS" };
    return { id: body.run_id, status: "SUCCESS" };
  };
  const task = createGuidedTask(request, async () => ({ id: "f", name: "f.txt" }), null);
  const plan = { status: "draft", id: "p", external: false,
    workflow: { version: 1, nodes: [{ id: "r", tool: "report", params: { title: "x" } }], edges: [] } };
  await assert.rejects(task.run(plan));
  const runId = calls.find(call => call.method === "POST").body.run_id;
  const result = await task.run(plan);
  assert.equal(result.id, runId);
  const posts = calls.filter(call => call.method === "POST");
  assert.equal(posts.length, 2);
  assert.deepEqual(posts.map(call => call.body.run_id), [runId, runId]);
  assert.ok(calls.some(call => call.path === `/runs/${runId}/progress`));
});


test("后台查询断开时恢复同一次运行，明确重试才会生成新记录", async () => {
  const ids = [];
  const plan = { status: "draft", id: "p", external: false,
    workflow: { nodes: [{ id: "r", tool: "report" }], edges: [] } };
  let offline = true;
  const task = createGuidedTask(async (path, method, body) => {
    if (method === "POST") {
      assert.equal(body.background, true);
      ids.push(body.run_id);
      return { id: body.run_id, status: ids.length === 1 ? "RUNNING" : "SUCCESS" };
    }
    if (offline) throw new Error("offline");
    assert.ok(path.startsWith("/runs/" + ids[0]));
    return { id: ids[0], status: "FAILED" };
  }, async () => {}, null);
  await assert.rejects(task.run(plan), /查询本次运行/);
  offline = false;
  assert.equal((await task.run(plan)).status, "FAILED");
  assert.equal((await task.run(plan)).status, "FAILED");
  assert.equal(ids.length, 1);
  const [a, b] = await Promise.all([task.run(plan, {retry:true}), task.run(plan, {retry:true})]);
  assert.equal(a.id, b.id);
  assert.equal(ids.length, 2);
  assert.notEqual(ids[0], ids[1]);
  assert.equal((await task.run(plan, {retry:true})).id, a.id);
});
