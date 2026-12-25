/** Flow topology placement and concise labels. */
export function truncateBrief(text, maxLen = 15) {
  if (typeof text !== 'string') return '';
  const cleaned = text.replace(/[\r\n\t]+/g, ' ').trim();
  return cleaned.length <= maxLen ? cleaned : `${cleaned.slice(0, Math.max(0, maxLen - 1))}…`;
}

export function computeTopologyLayout(plan, options = {}) {
  const positions = {}, layers = {};
  if (!plan) return { positions, layers };
  const workstreams = Array.isArray(plan.workstreams) ? plan.workstreams : [];
  const compact = Boolean(options && options.compact);
  const COL_GAP = 370, ROW_GAP = 250, START_X = 60, CENTER_Y = 300;
  const COMPACT_X = 20, COMPACT_START_Y = 20, COMPACT_ROW_GAP = 320;
  const keys = workstreams.map((ws, i) => ws.ws_key || ws.id || `idx_${i}`);
  const known = new Set(keys), adjacency = new Map(keys.map(k => [k, []]));
  const indegree = new Map(keys.map(k => [k, 0]));
  workstreams.forEach((ws, i) => {
    const key = keys[i];
    for (const dep of Array.isArray(ws.depends_on) ? ws.depends_on : []) {
      if (known.has(dep)) { adjacency.get(dep).push(key); indegree.set(key, indegree.get(key) + 1); }
    }
  });
  const depths = new Map(keys.map(k => [k, 1]));
  const queue = keys.filter(k => indegree.get(k) === 0);
  const visited = new Set();
  while (queue.length) {
    const key = queue.shift(); visited.add(key);
    for (const next of adjacency.get(key)) {
      depths.set(next, Math.max(depths.get(next), depths.get(key) + 1));
      indegree.set(next, indegree.get(next) - 1);
      if (indegree.get(next) === 0) queue.push(next);
    }
  }
  // Cyclic components are placed in the first execute layer as a stable fallback.
  keys.forEach(k => { if (!visited.has(k)) depths.set(k, 1); });
  const groups = new Map();
  keys.forEach(k => { const layer = depths.get(k); if (!groups.has(layer)) groups.set(layer, []); groups.get(layer).push(k); });
  positions['node-assign'] = { x: START_X, y: CENTER_Y }; layers['node-assign'] = 0;
  let maxExecuteLayer = 0;
  for (const [layer, group] of groups) {
    maxExecuteLayer = Math.max(maxExecuteLayer, layer);
    group.forEach((key, i) => {
      const id = `node-ws-${key}`;
      layers[id] = layer;
      positions[id] = { x: START_X + layer * COL_GAP, y: Math.max(40, CENTER_Y - (group.length - 1) * ROW_GAP / 2 + i * ROW_GAP) };
    });
  }
  const verifyLayer = maxExecuteLayer + 1;
  layers['node-verify'] = verifyLayer;
  positions['node-verify'] = { x: START_X + verifyLayer * COL_GAP, y: CENTER_Y };

  if (compact) {
    // Narrow viewports: one readable vertical column (assign -> execute layers -> verify)
    // laid out in flow coordinates for zoom = 1.0, so cards stay full-width and titles legible.
    const sortedLayers = [...groups.keys()].sort((a, b) => a - b);
    const ordered = ['node-assign'];
    sortedLayers.forEach(layer => {
      groups.get(layer).forEach(key => ordered.push(`node-ws-${key}`));
    });
    ordered.push('node-verify');
    ordered.forEach((id, index) => {
      positions[id] = { x: COMPACT_X, y: COMPACT_START_Y + index * COMPACT_ROW_GAP };
    });
  }
  return { positions, layers };
}
