import { describe, expect, it } from "vitest";
import { createAtlas, shortestPath, type Atlas } from "./atlas";

describe("offline project atlas", () => {
  const atlas = createAtlas();
  const { groups, nodes, edges } = atlas;

  it("keeps a unique label and a stable, indexed identity for each vertex", () => {
    expect(nodes.length).toBeGreaterThanOrEqual(900);
    expect(nodes.length).toBeLessThanOrEqual(1300);
    expect(nodes[0]?.label).toBe("transformer.py");
    expect(nodes.every((node, id) => node.id === id && !!groups[node.group])).toBe(true);
    expect(new Set(nodes.map(n => n.label)).size).toBe(nodes.length);
    expect(createAtlas().nodes.map(n => n.label)).toEqual(nodes.map(n => n.label));
    expect(groups.length).toBe(10);
    for (const [index, group] of groups.entries()) {
      expect(group.color).toMatch(/^#[a-f0-9]{6}$/i);
      expect(nodes.filter(n => n.group === index && n.level === 0)).toHaveLength(1);
    }
    const leaves = nodes.filter(n => n.level > 0);
    expect(leaves.every(n => {
      const parent = nodes[n.neighbors[0]!]!;
      return parent.level === n.level - 1 && parent.group === n.group;
    })).toBe(true);
  });

  it("has unique, undirected links and no isolated components", () => {
    const keys = new Set(edges.map(([a, b]) => a + "-" + b));
    expect(keys.size).toBe(edges.length);
    expect(edges.every(([a, b]) => a < b && nodes[a]!.neighbors.includes(b) && nodes[b]!.neighbors.includes(a))).toBe(true);
    expect(nodes.every(n => new Set(n.neighbors).size === n.neighbors.length)).toBe(true);
    expect(nodes.reduce((total, n) => total + n.neighbors.length, 0)).toBe(edges.length * 2);
    expect(edges.length / nodes.length).toBeGreaterThan(2.3);
    expect(edges.length / nodes.length).toBeLessThan(3.5);
    const visited = new Set([0]);
    for (const id of visited) for (const next of nodes[id]!.neighbors) visited.add(next);
    expect(visited.size).toBe(nodes.length);
  });
});

describe("visible shortest path", () => {
  // 0 → 1 → 4 or the longer 0 → 2 → 3 → 4
  const graph: Atlas = {
    groups: [],
    nodes: [[1, 2], [0, 4], [0, 3], [2, 4], [3, 1]].map((neighbors, id) => ({
      neighbors, id, label: String(id), level: 0, group: id, kind: "",
    })),
    edges: [[0, 1], [1, 4], [0, 2], [2, 3], [3, 4]],
  };
  it("takes the shortest available route and honors hidden groups", () => {
    expect(shortestPath(graph, 0, 4, new Set())).toEqual([0, 1, 4]);
    expect(shortestPath(graph, 0, 4, new Set([1]))).toEqual([0, 2, 3, 4]);
    expect(shortestPath(graph, 0, 4, new Set([1, 3]))).toEqual([]);
  });
  it("handles identical, hidden or unknown endpoints", () => {
    expect(shortestPath(graph, 3, 3, new Set())).toEqual([3]);
    expect(shortestPath(graph, 0, 4, new Set([4]))).toEqual([]);
    expect(shortestPath(graph, 0, 4, new Set([0]))).toEqual([]);
    expect(shortestPath(graph, -1, 4, new Set())).toEqual([]);
    expect(shortestPath(graph, 0, 99, new Set())).toEqual([]);
  });
});