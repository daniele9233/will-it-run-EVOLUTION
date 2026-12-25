import { describe, expect, it } from "vitest";
import { t } from "./i18n";
import { graphEventToAtlas, projectName, relationLabel, sessionProjectKey, type GraphActivationEvent } from "./memory";

const sampleEvent: GraphActivationEvent = {
  session_id: "s1",
  turn_id: 12,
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

const code = (id: number, path: string, area: string) => ({
  id, canonical_name: path, label: path.split("/").at(-1)!, entity_type: "Code", area,
  aliases: [], summary: "vat_for", status: "active" as const, importance: 0.5, access_count: 0,
  first_turn_id: 0, last_turn_id: 0, valid_from: 0, ppr_score: 0, activation_role: "active" as const,
});

describe("project graph", () => {
  it("lights up what the last answer used", () => {
    const res = graphEventToAtlas(sampleEvent)!;
    expect(res.nodeByIdx.map(n => n.label)).toEqual(["AuthGateway", "PostgreSQL"]);
    expect([...res.overlay.anchors, ...res.overlay.retrieved].map(i => res.nodeByIdx[i]!.label)).toEqual(["AuthGateway", "PostgreSQL"]);
    expect(res.overlay.traversedEdges.size).toBe(1);
  });

  it("leaves out facts that were replaced later", () => {
    const res = graphEventToAtlas(sampleEvent)!;
    expect(res.atlas.nodes.some(n => n.label === "SQLite")).toBe(false);
    expect(res.atlas.edges).toHaveLength(1);
  });

  it("groups the code by folder, apart from the memories", () => {
    const event: GraphActivationEvent = {
      ...sampleEvent,
      nodes: [...sampleEvent.nodes, code(-1, "shop/cart.py", "shop"), code(-2, "shop/tax.py", "shop"), code(-3, "web/api.ts", "web")],
      edges: [...sampleEvent.edges, { ...sampleEvent.edges[0]!, id: -1, source_id: -1, target_id: -2, relation_type: "USES", evidence_text: "vat_for", traversed: false }],
    };
    const res = graphEventToAtlas(event)!;
    const groupOf = (label: string) => res.atlas.groups[res.atlas.nodes.find(n => n.label === label)!.group]!.label;
    expect(groupOf("cart.py")).toBe("shop");
    expect(groupOf("tax.py")).toBe("shop");
    expect(groupOf("api.ts")).toBe("web");
    expect(groupOf("PostgreSQL")).not.toBe("shop");
    const colors = res.atlas.groups.map(g => g.color);
    expect(new Set(colors).size).toBe(colors.length);
    expect(res.idxByEntityId.get(-2)).toBe(res.atlas.nodes.find(n => n.label === "tax.py")!.id);
  });

  it("is empty when there is nothing to show", () => {
    expect(graphEventToAtlas({ ...sampleEvent, nodes: [], edges: [] })).toBeNull();
    expect(graphEventToAtlas({ ...sampleEvent, nodes: [sampleEvent.nodes[2]!], edges: [] })).toBeNull();
  });
});

describe("words a person understands", () => {
  it("calls the person and the project by their names in the graph", () => {
    const own = (id: number, name: string) => ({ ...sampleEvent.nodes[0]!, id, canonical_name: name.toLowerCase(), label: name, entity_type: "Goal" });
    const labels = graphEventToAtlas({ ...sampleEvent, nodes: [own(1, "Project"), own(2, "User"), { ...own(3, "User"), entity_type: "Tech" }] })!.nodeByIdx.map(n => n.label);
    expect(labels).toEqual([t("This project"), t("You"), "User"]);
  });

  it("names a project like its folder", () => {
    expect(projectName("folder:D:\\Lavoro\\negozio\\")).toBe("negozio");
    expect(projectName("folder:/home/ada/blog")).toBe("blog");
    expect(projectName("folder:Blender")).toBe("Blender");
    expect(projectName("github:ada/blog")).toBe("ada/blog");
    expect(projectName("default")).toBe("");
  });

  it("never shows a relation as a code", () => {
    for (const relation of ["USES", "USES_DATABASE", "REPLACED_BY", "NAMED", "MODIFIES", "MENTIONS", "DEPENDS_ON", "SOMETHING_NEW"]) {
      expect(relationLabel(relation)).not.toMatch(/[A-Z]{2}|_/);
    }
  });

  it("finds the memory a chat belongs to", () => {
    const chat = { folder: "", project: null };
    expect(sessionProjectKey(chat)).toBe("default");
    expect(sessionProjectKey({ ...chat, folder: "Generale" })).toBe("default");
    expect(sessionProjectKey({ ...chat, folder: "Blender" })).toBe("folder:Blender");
    expect(sessionProjectKey({ folder: "negozio", project: { kind: "folder", location: "D:\\negozio" } })).toBe("folder:D:\\negozio");
  });

  it("knows the folder of a project even before the project is loaded", () => {
    const projects = [{ name: "negozio", source: { kind: "folder", location: "D:\\negozio" } }, { name: "Idee", source: null }];
    expect(sessionProjectKey({ folder: "negozio", project: null }, projects)).toBe("folder:D:\\negozio");
    expect(sessionProjectKey({ folder: "Idee", project: null }, projects)).toBe("folder:Idee");
    expect(sessionProjectKey({ folder: "", project: null }, projects)).toBe("default");
    expect(sessionProjectKey({ folder: "negozio", project: { kind: "folder", location: "E:\\altro" } }, projects)).toBe("folder:E:\\altro");
  });
});
