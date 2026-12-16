import { describe, expect, it } from "vitest";
import { graphEventToAtlas, type GraphActivationEvent } from "./memory";

const sampleEvent: GraphActivationEvent = {
  session_id: "s1",
  turn_id: 12,
  engine_id: "system_c",
  anchor_node_ids: [1],
  retrieved_node_ids: [2],
  active_node_ids: [1, 2],
  superseded_node_ids: [3],
  traversed_edge_ids: [10],
  superseded_edge_ids: [11],
  hop_distances: { "1": 0, "2": 1 },
  ppr_scores: { "1": 0.62, "2": 0.38 },
  nodes: [
    {
      id: 1, canonical_name: "authgateway", label: "AuthGateway", entity_type: "Service",
      aliases: ["gateway"], summary: "", status: "active", importance: 0.9, access_count: 3,
      first_turn_id: 1, last_turn_id: 12, valid_from: 1000, ppr_score: 0.62, activation_role: "anchor",
    },
    {
      id: 2, canonical_name: "postgresql", label: "PostgreSQL", entity_type: "Tech",
      aliases: ["il DB", "pg"], summary: "", status: "active", importance: 0.88, access_count: 2,
      first_turn_id: 8, last_turn_id: 12, valid_from: 1005, ppr_score: 0.38, activation_role: "retrieved",
    },
    {
      id: 3, canonical_name: "sqlite", label: "SQLite", entity_type: "Tech",
      aliases: ["sqlite3"], summary: "", status: "superseded", importance: 0.5, access_count: 1,
      first_turn_id: 1, last_turn_id: 8, valid_from: 1000, invalidated_at: 1005, superseded_by: 2,
      ppr_score: 0.0, activation_role: "superseded",
    },
  ],
  edges: [
    {
      id: 10, source_id: 1, target_id: 2, source_label: "AuthGateway", target_label: "PostgreSQL",
      relation_type: "USES_DATABASE", confidence: 0.95, weight: 1.0, evidence_text: "",
      status: "active", source_turn_id: 8, valid_from_turn: 8, traversed: true,
    },
    {
      id: 11, source_id: 1, target_id: 3, source_label: "AuthGateway", target_label: "SQLite",
      relation_type: "USES_DATABASE", confidence: 0.9, weight: 1.0, evidence_text: "",
      status: "superseded", source_turn_id: 1, valid_from_turn: 1, invalidated_turn: 8, superseded_by: 10, traversed: false,
    },
  ],
};

describe("Graphify active memory atlas conversion", () => {
  it("maps anchors, retrieved, superseded nodes and traversed edges cleanly", () => {
    const res = graphEventToAtlas(sampleEvent, true);
    expect(res).not.toBeNull();
    expect(res!.atlas.nodes).toHaveLength(3);
    expect(res!.atlas.edges).toHaveLength(2);
    expect(res!.overlay.anchors.size).toBe(1);
    expect(res!.overlay.retrieved.size).toBe(1);
    expect(res!.overlay.superseded.size).toBe(1);
    expect(res!.overlay.traversedEdges.size).toBe(1);
    expect(res!.overlay.supersededEdges.size).toBe(1);
  });

  it("hides superseded nodes and edges when showSuperseded is false", () => {
    const res = graphEventToAtlas(sampleEvent, false);
    expect(res).not.toBeNull();
    expect(res!.atlas.nodes).toHaveLength(2);
    expect(res!.atlas.edges).toHaveLength(1);
    expect(res!.overlay.superseded.size).toBe(0);
    expect(res!.overlay.supersededEdges.size).toBe(0);
  });
});
