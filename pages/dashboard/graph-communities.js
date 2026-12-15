/**
 * Group only the current snapshot. Using the worker keeps graph exploration
 * independent of the Python runtime and never writes clusters to the database.
 * Each Louvain level works on a weighted, undirected graph with symmetric arcs.
 */
export function assignCommunities({ nodes, links }) {
  let adjacency = nodes.map(() => new Map());
  const add = (row, neighbor, weight) => row.set(neighbor, (row.get(neighbor) || 0) + weight);
  for (const { source, target, weight } of links) {
    if (source === target || !adjacency[source] || !adjacency[target]) continue;
    const w = Number.isFinite(weight) && weight > 0 ? weight : 1;
    add(adjacency[source], target, w);
    add(adjacency[target], source, w);
  }
  const original = nodes.map((_, i) => adjacency[i].size ? i : -1);
  for (let level = 0; level < 8 && adjacency.length; level++) {
    const degree = adjacency.map(row => Array.from(row.values()).reduce((a, b) => a + b, 0));
    const total = degree.reduce((a, b) => a + b, 0);
    if (!total) break;
    const membership = adjacency.map((_, i) => i);
    const volume = degree.slice();
    for (let pass = 0; pass < 12; pass++) {
      let changed = false;
      for (let i = 0; i < adjacency.length; ++i) {
        const current = membership[i];
        const weights = new Map();
        for (const [j, w] of adjacency[i]) if (i !== j) add(weights, membership[j], w);
        volume[current] -= degree[i];
        const gain = group => (weights.get(group) || 0) - degree[i] * volume[group] / total;
        let best = current, score = gain(best);
        for (const group of weights.keys()) {
          const next = gain(group);
          if (next > score + 1e-10) { best = group; score = next; }
        }
        membership[i] = best;
        volume[best] += degree[i];
        if (best !== current) changed = true;
      }
      if (!changed) break;
    }
    const ids = new Map();
    const remap = membership.map(group => {
      if (!ids.has(group)) ids.set(group, ids.size);
      return ids.get(group);
    });
    if (ids.size === adjacency.length) break;
    original.forEach((index, i) => { if (index !== -1) original[i] = remap[index]; });
    const merged = Array.from(ids, () => new Map());
    adjacency.forEach((row, i) => {
      for (const [j, w] of row) add(merged[remap[i]], remap[j], w);
    });
    adjacency = merged;
  }
  // Contiguous IDs are required by the gravity buffers. Keep singletons together.
  const groups = new Map();
  nodes.forEach((node, i) => {
    if (!groups.has(original[i])) groups.set(original[i], groups.size);
    node.community = groups.get(original[i]);
  });
}
