import test from 'node:test';
import assert from 'node:assert';
import { truncateBrief, computeTopologyLayout } from './workbench/flow-layout.js';

test('truncateBrief truncates correctly and removes newlines', () => {
  assert.strictEqual(truncateBrief('Short text', 15), 'Short text');
  assert.strictEqual(truncateBrief('This is a very long goal description that exceeds fifteen characters', 15), 'This is a very…');
  assert.strictEqual(truncateBrief('  alpha\n beta  ', 15), 'alpha  beta');
  assert.strictEqual(truncateBrief('Hello\nWorld\tTest', 20), 'Hello World Test');
});

test('computeTopologyLayout places assign, execute and verify nodes correctly in DAG', () => {
  const plan = {
    id: 'test-plan-1',
    goal: 'Build test app',
    workstreams: [
      { ws_key: 'w1', name: 'Task 1', depends_on: [] },
      { ws_key: 'w2', name: 'Task 2', depends_on: ['w1'] },
      { ws_key: 'w3', name: 'Task 3', depends_on: [] }
    ]
  };

  const { positions, layers } = computeTopologyLayout(plan);
  
  assert.strictEqual(layers['node-assign'], 0);
  assert.strictEqual(layers['node-ws-w1'], 1);
  assert.strictEqual(layers['node-ws-w3'], 1);
  assert.strictEqual(layers['node-ws-w2'], 2);
  assert.strictEqual(layers['node-verify'], 3);

  assert.ok(positions['node-assign'].x < positions['node-ws-w1'].x);
  assert.ok(positions['node-ws-w1'].x < positions['node-ws-w2'].x);
  assert.ok(positions['node-ws-w2'].x < positions['node-verify'].x);
  
  // Same layer nodes should have distinct Y or at least valid coordinates
  assert.ok(typeof positions['node-ws-w1'].y === 'number');
  assert.ok(typeof positions['node-ws-w3'].y === 'number');
});
