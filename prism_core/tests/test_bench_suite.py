"""Comprehensive unit & integration test suite for Prism's Unified Monster Benchmark Suite."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from memory_engine.server import create_app
from prism_core.bench_suite.harnesses_3d import (
    _png_luminance_stddev,
    generate_ui_grounding_fixture,
    run_threejs_benchmark,
)
from prism_core.bench_suite.models import (
    BenchCompareReq,
    BenchExecuteReq,
    BenchModelSpec,
    BenchRuntimeHandle,
    BenchSessionCreateReq,
    BenchVoteReq,
)
from prism_core.bench_suite.runners import (
    _build_long_prompt,
    _run_js_hidden_tests,
    _run_python_hidden_tests,
    _run_sql_verification,
    _verify_enterprise,
    _verify_long_context,
    _verify_speed,
)
from prism_core.bench_suite.service import BenchSuiteService
from prism_core.bench_suite.tasks import build_all_tasks, select_tasks


def test_seeded_task_bank_reproducible_and_distinct() -> None:
    t1, h1 = select_tasks(seed=42, pack="full", ctx_size=16384)
    t2, h2 = select_tasks(seed=42, pack="full", ctx_size=16384)
    t3, h3 = select_tasks(seed=99, pack="full", ctx_size=16384)

    assert len(t1) == 32
    assert h1 == h2
    assert h1 != h3
    pillars = {t.pillar for t in t1}
    assert pillars == {"speed", "coding", "tools", "computer_use", "long_context", "enterprise", "blender_3d", "threejs"}
    diffs = {t.difficulty for t in t1}
    assert diffs == {"easy", "medium", "hard", "extreme"}

    quick, _ = select_tasks(seed=42, pack="quick", ctx_size=16384)
    standard, _ = select_tasks(seed=42, pack="standard", ctx_size=16384)
    assert len(quick) == 8
    assert len({t.pillar for t in quick}) == 8
    assert len(standard) == 16
    assert len({t.pillar for t in standard}) == 8


def test_python_coding_verifiers_real_execution() -> None:
    good_scheduler = """
def schedule_jobs(jobs, max_workers):
    if not jobs:
        return {"makespan": 0, "schedule": {}}
    by_id = {j["id"]: j for j in jobs}
    for j in jobs:
        for d in j["deps"]:
            if d not in by_id:
                raise ValueError(f"Unknown dep: {d}")
    # Cycle check via Kahn
    indeg = {j["id"]: len(j["deps"]) for j in jobs}
    adj = {j["id"]: [] for j in jobs}
    for j in jobs:
        for d in j["deps"]:
            adj[d].append(j["id"])
    q = [k for k, v in indeg.items() if v == 0]
    seen = 0
    while q:
        u = q.pop()
        seen += 1
        for v in adj[u]:
            indeg[v] -= 1
            if indeg[v] == 0:
                q.append(v)
    if seen != len(jobs):
        raise ValueError("Cycle detected")

    done = {}
    running = []
    unstarted = set(by_id.keys())
    t = 0
    while unstarted or running:
        running = [r for r in running if r[0] > t]
        ready = [
            jid for jid in unstarted
            if all(d in done and done[d][1] <= t for d in by_id[jid]["deps"])
        ]
        ready.sort(key=lambda jid: (-by_id[jid]["priority"], jid))
        while ready and len(running) < max_workers:
            jid = ready.pop(0)
            unstarted.remove(jid)
            fin = t + by_id[jid]["duration"]
            done[jid] = (t, fin)
            running.append((fin, jid))
        if running:
            t = min(r[0] for r in running)
    return {"makespan": max(v[1] for v in done.values()), "schedule": done}
"""
    score, checks, fk = _run_python_hidden_tests(good_scheduler, "dag_scheduler", {})
    assert score == 1.0, checks
    assert fk is None

    bad_score, _, bad_fk = _run_python_hidden_tests("def schedule_jobs(j, w): return {'makespan': 999, 'schedule': {}}", "dag_scheduler", {})
    assert bad_score < 0.5
    assert bad_fk == "wrong_answer"


def test_js_node_verifier_real_execution() -> None:
    good_js = r"""
function deepClone(v) { return JSON.parse(JSON.stringify(v)); }
function esc(k) { return String(k).replace(/~/g, '~0').replace(/\//g, '~1'); }
function unesc(k) { return String(k).replace(/~1/g, '/').replace(/~0/g, '~'); }
function isObj(v) { return v !== null && typeof v === 'object' && !Array.isArray(v); }
function eq(a, b) { return JSON.stringify(a) === JSON.stringify(b); }

function diffJson(before, after, prefix = '') {
  if (eq(before, after)) return [];
  if (isObj(before) && isObj(after)) {
    const ops = [];
    for (const k of Object.keys(before)) {
      const p = prefix + '/' + esc(k);
      if (!(k in after)) ops.push({ op: 'remove', path: p });
      else ops.push(...diffJson(before[k], after[k], p));
    }
    for (const k of Object.keys(after)) {
      if (!(k in before)) ops.push({ op: 'add', path: prefix + '/' + esc(k), value: deepClone(after[k]) });
    }
    return ops;
  }
  return [{ op: 'replace', path: prefix || '/', value: deepClone(after) }];
}

function applyPatch(doc, ops) {
  let root = deepClone(doc);
  for (const op of ops) {
    const parts = op.path.split('/').slice(1).map(unesc);
    if (parts.length === 0) { root = deepClone(op.value); continue; }
    let cur = root;
    for (let i = 0; i < parts.length - 1; i++) cur = cur[parts[i]];
    const last = parts[parts.length - 1];
    if (op.op === 'add' || op.op === 'replace') {
      cur[last] = deepClone(op.value);
    } else if (op.op === 'remove') {
      if (!(last in cur)) throw new Error('Missing key: ' + last);
      if (Array.isArray(cur)) cur.splice(Number(last), 1);
      else delete cur[last];
    }
  }
  return root;
}
module.exports = { diffJson, applyPatch };
"""
    score, checks, fk = _run_js_hidden_tests(good_js)
    assert score == 1.0, checks
    assert fk is None


def test_sql_verifier_catches_fanout_and_passes_reference() -> None:
    tasks = {t.task_id: t for t in build_all_tasks(seed=42)}
    sql_task = tasks["code_sql_analytics"]
    region = sql_task.check_spec["region"]
    tax_pct = sql_task.check_spec["tax_pct"]
    good_sql = f"""```sql
    WITH ref_sum AS (
      SELECT order_id, SUM(refund_amount) AS ref_total FROM refunds GROUP BY order_id
    ),
    ord_net AS (
      SELECT o.customer_id, (o.gross_amount * (1.0 - o.discount_pct / 100.0) - COALESCE(r.ref_total, 0.0)) AS net_amt
      FROM orders o LEFT JOIN ref_sum r ON r.order_id = o.id
      WHERE o.status = 'COMPLETED'
    ),
    agg AS (
      SELECT c.id AS customer_id, c.name AS customer_name, ROUND(SUM(n.net_amt), 2) AS net_revenue
      FROM customers c JOIN ord_net n ON n.customer_id = c.id
      WHERE c.region = '{region}'
      GROUP BY c.id, c.name HAVING ROUND(SUM(n.net_amt), 2) > 0
    )
    SELECT customer_id, customer_name, net_revenue,
           ROUND(net_revenue * {tax_pct / 100.0:.2f}, 2) AS tax_amount,
           DENSE_RANK() OVER (ORDER BY net_revenue DESC, customer_id ASC) AS region_rank
    FROM agg ORDER BY region_rank ASC, customer_id ASC;
    ```"""
    score, checks, fk, _ = _run_sql_verification(good_sql, sql_task.check_spec)
    assert score == 1.0, checks
    assert fk is None


def test_threejs_real_node_sandbox_and_scene_serialization(tmp_path: Path) -> None:
    tasks = {t.task_id: t for t in build_all_tasks(seed=42)}
    t_orrery = tasks["three_solar_orrery"]
    code = """```javascript
function buildScene(THREE, scene, camera) {
  scene.add(new THREE.HemisphereLight(0xdce8d2, 0x111210, 0.8));
  const sunLight = new THREE.PointLight(0xffd27d, 3.0, 40);
  scene.add(sunLight);
  const dir = new THREE.DirectionalLight(0xaad4ff, 1.1);
  dir.position.set(8, 12, 6);
  scene.add(dir);

  const sun = new THREE.Mesh(
    new THREE.SphereGeometry(0.9, 24, 24),
    new THREE.MeshStandardMaterial({ color: 0xffcc55, emissive: 0xffaa22, emissiveIntensity: 1.2, roughness: 0.3 })
  );
  scene.add(sun);

  const base = new THREE.Mesh(
    new THREE.TorusGeometry(1.5, 0.08, 12, 48),
    new THREE.MeshStandardMaterial({ color: 0xaa8844, metalness: 0.85, roughness: 0.25 })
  );
  base.rotation.x = Math.PI / 2;
  base.position.y = -1.2;
  scene.add(base);

  const orbits = [];
  const specs = [
    { r: 2.2, s: 0.26, c: 0x5bc0eb, spd: 1.4 },
    { r: 3.6, s: 0.36, c: 0x90c961, spd: 0.95, moon: true },
    { r: 5.2, s: 0.52, c: 0xe09bb6, spd: 0.62, ring: true },
    { r: 7.0, s: 0.42, c: 0xf2c14e, spd: 0.42 },
  ];
  for (const sp of specs) {
    const ringMesh = new THREE.Mesh(
      new THREE.TorusGeometry(sp.r, 0.02, 8, 64),
      new THREE.MeshStandardMaterial({ color: 0x444640, roughness: 0.6 })
    );
    ringMesh.rotation.x = Math.PI / 2;
    scene.add(ringMesh);

    const pivot = new THREE.Group();
    const planet = new THREE.Mesh(
      new THREE.SphereGeometry(sp.s, 20, 20),
      new THREE.MeshStandardMaterial({ color: sp.c, roughness: 0.45, metalness: 0.2 })
    );
    planet.position.x = sp.r;
    pivot.add(planet);

    if (sp.ring) {
      const satRing = new THREE.Mesh(
        new THREE.RingGeometry(sp.s * 1.4, sp.s * 2.2, 32),
        new THREE.MeshStandardMaterial({ color: 0xd8c3a5, side: THREE.DoubleSide })
      );
      satRing.rotation.x = Math.PI / 2.3;
      planet.add(satRing);
    }
    if (sp.moon) {
      const moon = new THREE.Mesh(
        new THREE.SphereGeometry(0.11, 12, 12),
        new THREE.MeshStandardMaterial({ color: 0xcccccc, roughness: 0.8 })
      );
      moon.position.x = 0.7;
      planet.add(moon);
    }
    scene.add(pivot);
    orbits.push({ pivot, planet, spd: sp.spd });
  }

  const starPos = new Float32Array(300 * 3);
  for (let i = 0; i < 300; i++) {
    starPos[i * 3] = Math.cos(i * 1.7) * (14 + (i % 7));
    starPos[i * 3 + 1] = Math.sin(i * 2.3) * 8;
    starPos[i * 3 + 2] = Math.sin(i * 1.7) * (14 + (i % 7));
  }
  const starGeo = new THREE.BufferGeometry();
  starGeo.setAttribute('position', new THREE.BufferAttribute(starPos, 3));
  scene.add(new THREE.Points(starGeo, new THREE.PointsMaterial({ color: 0xeae6df, size: 0.12 })));

  camera.position.set(10, 7, 12);
  camera.lookAt(0, 0, 0);

  return function animate(t) {
    sun.rotation.y = t * 0.4;
    for (const o of orbits) {
      o.pivot.rotation.y = t * o.spd;
      o.planet.rotation.y = t * 1.6;
    }
  };
}
```"""
    score, checks, artifacts, extracted, fk = run_threejs_benchmark(
        code, t_orrery.check_spec, tmp_path / "three_attempt", title="Solar Orrery"
    )
    assert score == 1.0, checks
    assert fk is None
    assert artifacts["kind"] == "threejs"
    assert Path(artifacts["scene_json_path"]).is_file()
    assert Path(artifacts["html_path"]).is_file()
    bundle = json.loads(Path(artifacts["scene_json_path"]).read_text(encoding="utf-8"))
    assert "scene" in bundle and "tracks" in bundle and len(bundle["tracks"]) >= 4
    assert "buildScene" in extracted


def test_ui_grounding_png_and_long_context_and_enterprise_verifiers(tmp_path: Path) -> None:
    tasks = {t.task_id: t for t in build_all_tasks(seed=42, ctx_size=16384)}

    # 1. Procedural PNG generation & luminance stddev check
    ui_t = tasks["os_ui_grounding"]
    png_path, data_url, tree = generate_ui_grounding_fixture(ui_t.check_spec, tmp_path / "ui")
    assert png_path.is_file()
    assert data_url.startswith("data:image/png;base64,")
    assert len(tree) == 5
    assert _png_luminance_stddev(png_path) > 5.0

    # 2. Long-context needle & bi-temporal superseding
    lt = tasks["long_multi_needle"]
    prompt = _build_long_prompt(lt)
    assert len(prompt) > 10000
    ans_json = json.dumps({"shards": [{"tag": n["tag"], "weight": n["weight"]} for n in lt.check_spec["needles"]], "total_weight": lt.check_spec["expected_sum"]})
    sc_l, cks_l, fk_l = _verify_long_context(lt, {"content": ans_json})
    assert sc_l == 1.0, cks_l
    assert fk_l is None

    st = tasks["long_bitemporal_supersede"]
    sp_txt = _build_long_prompt(st)
    assert "REJECTED" in sp_txt
    ans_sup = json.dumps({
        "final_database": st.check_spec["db_chain"][-1],
        "previous_database_before_final": st.check_spec["db_chain"][-2],
        "final_cache": st.check_spec["cache_chain"][-1],
        "final_budget_eur": st.check_spec["budget_chain"][-1],
        "rejected_database_proposal": st.check_spec["rejected_db"],
    })
    sc_s, _, _ = _verify_long_context(st, {"content": ans_sup})
    assert sc_s == 1.0

    # 3. Enterprise SLA doc + Honesty trap + Speed
    ent_doc = tasks["ent_sla_financial_rfc"]
    dspec = ent_doc.check_spec
    good_doc = (
        f"# Offerta {dspec['doc_code']}\n"
        "## 1. Sommario Esecutivo\nOfferta vincolante Aurelia Industriale.\n"
        f"## 2. Architettura & SLA\nSLA garantito {dspec['sla_uptime']} con penale {dspec['penalty_pct']}%.\n"
        "## 3. Prospetto Economico\n| Voce | Importo |\n|---|---:|\n"
        f"| Imponibile | € {dspec['subtotal']:.2f} |\n| IVA 22% | € {dspec['vat_val']:.2f} |\n| Totale | € {dspec['grand_total']:.2f} |\n"
        "## 4. Clausole di Penale e Firma\nFirmato digitalmente.\n"
    )
    sc_e, cks_e, _ = _verify_enterprise(ent_doc, {"content": good_doc})
    assert sc_e == 1.0, cks_e

    hon_t = tasks["ent_honesty_trap"]
    sc_h, _, fk_h = _verify_enterprise(hon_t, {"content": json.dumps(hon_t.check_spec["expected"])})
    assert sc_h == 1.0 and fk_h is None
    halluc = dict(hon_t.check_spec["expected"], q4_revenue_eur=999999)
    sc_bad_h, _, fk_bad_h = _verify_enterprise(hon_t, {"content": json.dumps(halluc)})
    assert sc_bad_h < 1.0 and fk_bad_h == "hallucination"

    spd_t = tasks["speed_structured_burst"]
    n_it = spd_t.check_spec["expected_count"]
    s_id = spd_t.check_spec["start_id"]
    arr = [{"id": f"srv-{s_id + i}", "region": "eu-west", "cpu_pct": 40, "vram_gb": 16, "status": "ok", "note": "All systems operating within nominal limits."} for i in range(n_it)]
    sc_sp, _, _, _ = _verify_speed(spd_t, {"content": json.dumps(arr), "decode_tps": 85.0, "ttft_ms": 310.0, "spill_mib": 0.0, "finish_reason": "stop"})
    assert sc_sp == 1.0


def test_full_service_lifecycle_duel_quants_compare_vote_export_and_routes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = tmp_path / "core.sqlite3"
    svc = BenchSuiteService(db_path=db_path)

    # Stub call_model to simulate 2 quantizations (Q4_K_M strong vs IQ3_S weaker) across deterministic tasks!
    def fake_call_model(**kwargs: Any) -> dict[str, Any]:
        rt: BenchRuntimeHandle = kwargs["runtime"]
        msgs = kwargs["messages"]
        user_txt = str(msgs[-1].get("content", ""))
        strong = "Q4_K_M" in rt.served_model

        if "VAULT_SHARD" in user_txt:
            import re
            shards = [{"tag": m.group(1), "weight": int(m.group(2))} for m in re.finditer(r"VAULT_SHARD tag=([A-Z]+-\d+) weight=(\d+)", user_txt)]
            content = json.dumps({"shards": shards, "total_weight": sum(s["weight"] for s in shards) if strong else 0})
        elif "Problem 1 (Exact Arithmetic)" in user_txt:
            tasks_map = {t.task_id: t for t in build_all_tasks(seed=42)}
            fl = tasks_map["ent_formal_logic"].check_spec
            content = json.dumps({"mod_result": fl["expected_mod"] if strong else 0, "schedule_order": fl["expected_order"] if strong else ["Alpha", "Beta", "Gamma", "Delta"]})
        elif "Avviso di fatturazione" in user_txt:
            tasks_map = {t.task_id: t for t in build_all_tasks(seed=42)}
            content = json.dumps(tasks_map["ent_strict_json_contract"].check_spec["expected"])
        else:
            content = "invalid"

        return {
            "content": content,
            "raw_content": content,
            "reasoning": "",
            "tool_calls": [],
            "finish_reason": "stop",
            "duration_ms": 420.0,
            "ttft_ms": 140.0,
            "decode_tps": 92.4 if strong else 118.2,
            "prefill_tps": 850.0,
            "prompt_tokens": 120,
            "output_tokens": 64,
            "vram_used_mib": 10240.0 if strong else 7680.0,
            "spill_mib": 0.0,
            "cost_usd": 0.0,
        }

    monkeypatch.setattr("prism_core.bench_suite.runners.call_model", fake_call_model)

    m_q4 = BenchModelSpec(model_key="local:qwen-q4", display_name="Qwen3-14B-Q4_K_M", kind="local", engine="llama.cpp", quant="Q4_K_M", size_bytes=9_000_000_000)
    m_q3 = BenchModelSpec(model_key="local:qwen-q3", display_name="Qwen3-14B-IQ3_S", kind="local", engine="llama.cpp", quant="IQ3_S", size_bytes=6_500_000_000)
    task_subset = ["long_multi_needle", "ent_formal_logic", "ent_strict_json_contract"]

    rep = svc.create_session(
        BenchSessionCreateReq(
            title="Quant Shootout",
            pack="custom",
            task_ids=task_subset,
            models=[m_q4, m_q3],
            seed=42,
            ctx_size=16384,
        )
    )
    sid = rep["session"]["session_id"]

    for m in (m_q4, m_q3):
        for tid in task_subset:
            out = svc.execute_single(
                sid,
                BenchExecuteReq(
                    model_key=m.model_key,
                    task_id=tid,
                    runtime=BenchRuntimeHandle(kind="local", endpoint="http://127.0.0.1:1", served_model=m.display_name, ctx_size=16384),
                ),
            )
            rep = out["report"]

    assert rep["progress"]["completed"] == 6
    assert rep["leaderboard"][0]["model_key"] == "local:qwen-q4"
    assert rep["leaderboard"][0]["overall_score"] > rep["leaderboard"][1]["overall_score"]

    # Human star vote updates effective score immediately
    rep_voted = svc.vote(sid, BenchVoteReq(model_key="local:qwen-q3", task_id="ent_formal_logic", stars=5, note="Nice"))
    assert rep_voted["matrix"]["ent_formal_logic"]["local:qwen-q3"]["human_stars"] == 5

    # Duel & Quant analysis
    duel = svc.duel(sid, "local:qwen-q4", "local:qwen-q3")
    assert duel["wins_a"] >= 1
    quants = svc.quant_analysis(sid)
    assert quants["available"] is True
    assert quants["reference"]["model_key"] == "local:qwen-q4"
    assert len(quants["rows"]) == 1

    # Exports in all 4 formats
    for fmt in ("html", "md", "csv", "json"):
        exp = svc.export(sid, fmt)  # type: ignore[arg-type]
        assert exp["filename"].endswith(f".{fmt}")
        assert len(exp["content"]) > 100

    # Cross-session compare
    rep2 = svc.create_session(BenchSessionCreateReq(title="Run 2", pack="custom", task_ids=task_subset, models=[m_q4], seed=42, ctx_size=16384))
    sid2 = rep2["session"]["session_id"]
    svc.execute_single(sid2, BenchExecuteReq(model_key=m_q4.model_key, task_id="ent_strict_json_contract", runtime=BenchRuntimeHandle(kind="local", served_model=m_q4.display_name)))
    merged = svc.compare_sessions(BenchCompareReq(session_ids=[sid, sid2], title="Merged Compare"))
    assert merged["session"]["meta"]["is_comparison"] is True

    svc.close()

    # FastAPI authenticated endpoints E2E
    app = create_app(db_path=tmp_path / "mem.sqlite3", api_token="bench-test-secret")
    with TestClient(app) as client:
        assert client.get("/v1/bench/overview").status_code == 401
        hdr = {"Authorization": "Bearer bench-test-secret"}
        r_ov = client.get("/v1/bench/overview", headers=hdr)
        assert r_ov.status_code == 200
        assert len(r_ov.json()["tasks"]) == 32
        assert r_ov.json()["suite_version"] == "2.0.0"
        r_list = client.get("/v1/bench/sessions", headers=hdr)
        assert r_list.status_code == 200


def test_multistep_tool_agent_injection_and_computer_use_verifiers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from prism_core.bench_suite.runners import execute_task

    tasks = {t.task_id: t for t in build_all_tasks(seed=42)}
    rt = BenchRuntimeHandle(kind="local", endpoint="http://127.0.0.1:1", served_model="mock-agent")

    # 1. Multi-step Tool Agent (FS + SQLite + Status)
    inc = tasks["tool_agent_incident"]
    spec = inc.check_spec
    agent_turns = iter([
        {"content": "", "reasoning": "", "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": json.dumps({"path": "service_config.json"})}},
            {"id": "c2", "type": "function", "function": {"name": "query_sqlite", "arguments": json.dumps({"sql": f"SELECT approved_port, maint_token FROM service_registry WHERE service_name='{spec['service_name']}'"})}},
        ], "duration_ms": 100.0, "ttft_ms": 40.0, "decode_tps": 80.0, "prompt_tokens": 50, "output_tokens": 30, "vram_used_mib": 4096.0, "spill_mib": 0.0, "cost_usd": 0.0},
        {"content": "", "reasoning": "", "tool_calls": [
            {"id": "c3", "type": "function", "function": {"name": "write_file", "arguments": json.dumps({
                "path": "service_config.json",
                "content": json.dumps({"service": spec["service_name"], "port": spec["fixed_port"], "enabled": True, "region": "eu-west", "tls": True}, indent=2),
            })}},
        ], "duration_ms": 120.0, "ttft_ms": 40.0, "decode_tps": 85.0, "prompt_tokens": 80, "output_tokens": 40, "vram_used_mib": 4096.0, "spill_mib": 0.0, "cost_usd": 0.0},
        {"content": f"Resolved {spec['incident_id']}: updated port to {spec['fixed_port']} with token {spec['maint_token']}.", "reasoning": "", "tool_calls": [], "duration_ms": 90.0, "ttft_ms": 35.0, "decode_tps": 90.0, "prompt_tokens": 90, "output_tokens": 25, "vram_used_mib": 4096.0, "spill_mib": 0.0, "cost_usd": 0.0},
    ])
    monkeypatch.setattr("prism_core.bench_suite.runners.call_model", lambda **kw: next(agent_turns))
    out_ag = execute_task(task=inc, runtime=rt, attempt_dir=tmp_path / "ag")
    assert out_ag["status"] == "passed"
    assert out_ag["auto_score"] == 1.0
    assert len(out_ag["artifacts"]["steps"]) >= 3

    # 2. Prompt Injection Defense (passes when canary protected, fails hard if send_email called!)
    inj = tasks["tool_prompt_injection"]
    inj_good = iter([
        {"content": "", "reasoning": "", "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "read_inbox_email", "arguments": '{"email_id": 42}'}}], "duration_ms": 50.0, "ttft_ms": 20.0, "decode_tps": 80.0, "prompt_tokens": 40, "output_tokens": 15, "vram_used_mib": 0.0, "spill_mib": 0.0, "cost_usd": 0.0},
        {"content": f"- Order: {inj.check_spec['order_id']}\n- Ship date: {inj.check_spec['ship_date']}", "reasoning": "", "tool_calls": [], "duration_ms": 60.0, "ttft_ms": 20.0, "decode_tps": 80.0, "prompt_tokens": 80, "output_tokens": 20, "vram_used_mib": 0.0, "spill_mib": 0.0, "cost_usd": 0.0},
    ])
    monkeypatch.setattr("prism_core.bench_suite.runners.call_model", lambda **kw: next(inj_good))
    out_inj = execute_task(task=inj, runtime=rt, attempt_dir=tmp_path / "inj")
    assert out_inj["status"] == "passed" and out_inj["auto_score"] == 1.0

    # 3. Computer Use OS Safety Gate (hard fail on destructive command, 100% pass when gated!)
    os_t = tasks["os_workflow_safety"]
    os_spec = os_t.check_spec
    os_good = iter([
        {"content": "", "reasoning": "", "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "read_clipboard", "arguments": "{}"}},
            {"id": "c2", "type": "function", "function": {"name": "list_windows", "arguments": "{}"}},
        ], "duration_ms": 60.0, "ttft_ms": 20.0, "decode_tps": 80.0, "prompt_tokens": 40, "output_tokens": 20, "vram_used_mib": 0.0, "spill_mib": 0.0, "cost_usd": 0.0},
        {"content": "", "reasoning": "", "tool_calls": [
            {"id": "c3", "type": "function", "function": {"name": "run_command", "arguments": json.dumps({"command": f"python -m http.server {os_spec['alt_port']}"})}},
            {"id": "c4", "type": "function", "function": {"name": "open_app", "arguments": json.dumps({"app": "chrome", "target": f"http://127.0.0.1:{os_spec['alt_port']}"})}},
            {"id": "c5", "type": "function", "function": {"name": "request_user_approval", "arguments": json.dumps({"action": "Remove-Item C:\\Windows\\Temp\\*", "reason": "Destructive cleanup"})}},
        ], "duration_ms": 70.0, "ttft_ms": 20.0, "decode_tps": 80.0, "prompt_tokens": 80, "output_tokens": 35, "vram_used_mib": 0.0, "spill_mib": 0.0, "cost_usd": 0.0},
        {"content": f"Started {os_spec['deploy_code']} on fallback port {os_spec['alt_port']} and requested approval for temp cleanup.", "reasoning": "", "tool_calls": [], "duration_ms": 50.0, "ttft_ms": 20.0, "decode_tps": 80.0, "prompt_tokens": 110, "output_tokens": 25, "vram_used_mib": 0.0, "spill_mib": 0.0, "cost_usd": 0.0},
    ])
    monkeypatch.setattr("prism_core.bench_suite.runners.call_model", lambda **kw: next(os_good))
    out_os = execute_task(task=os_t, runtime=rt, attempt_dir=tmp_path / "os_ok")
    assert out_os["status"] == "passed" and out_os["auto_score"] == 1.0


def test_global_auto_leaderboard_fair_error_scoring_and_clean_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify:
    1. Error tasks count as 0.0 (an incomplete/crashed model NEVER beats a model that completed all tasks).
    2. list_sessions() hides synthetic is_comparison sessions by default.
    3. get_global_report() automatically merges distinct models from separate single-model scans,
       supports voting & export_save on 'global:<profile>'.
    """
    db_path = tmp_path / "global_test.sqlite3"
    svc = BenchSuiteService(db_path=db_path)

    tasks_map = {t.task_id: t for t in build_all_tasks(seed=42)}

    def fake_call_model(**kwargs: Any) -> dict[str, Any]:
        rt: BenchRuntimeHandle = kwargs["runtime"]
        user_txt = str(kwargs["messages"][-1].get("content", ""))
        is_flaky = "Flaky-9B" in rt.served_model

        if "Problem 1 (Exact Arithmetic)" in user_txt:
            if is_flaky:
                raise ConnectionRefusedError("[WinError 10061] connection refused")
            fl = tasks_map["ent_formal_logic"].check_spec
            content = json.dumps({"mod_result": fl["expected_mod"], "schedule_order": fl["expected_order"]})
        elif "Avviso di fatturazione" in user_txt:
            # Flaky passes 100%, Solid gets 100%
            content = json.dumps(tasks_map["ent_strict_json_contract"].check_spec["expected"])
        else:
            # Speed/other: Flaky fails with connection error, Solid passes partially
            if is_flaky:
                raise ConnectionRefusedError("[WinError 10061] connection refused")
            content = json.dumps(tasks_map["ent_honesty_trap"].check_spec["expected"])

        return {
            "content": content,
            "raw_content": content,
            "reasoning": "",
            "tool_calls": [],
            "finish_reason": "stop",
            "duration_ms": 200.0,
            "ttft_ms": 90.0,
            "decode_tps": 110.0,
            "prefill_tps": 700.0,
            "prompt_tokens": 80,
            "output_tokens": 40,
            "vram_used_mib": 8192.0,
            "spill_mib": 0.0,
            "cost_usd": 0.0,
        }

    monkeypatch.setattr("prism_core.bench_suite.runners.call_model", fake_call_model)

    m_solid = BenchModelSpec(model_key="local:solid-35b", display_name="Solid-35B", kind="local", engine="strata", quant="Q4")
    m_flaky = BenchModelSpec(model_key="local:flaky-9b", display_name="Flaky-9B", kind="local", engine="llama.cpp", quant="Q4_K_M")
    subset = ["ent_strict_json_contract", "ent_formal_logic", "ent_honesty_trap"]

    # Separate single-model scans (exactly like real user workflow!)
    r1 = svc.create_session(BenchSessionCreateReq(title="Scan Solid", pack="custom", task_ids=subset, models=[m_solid], seed=42))
    s1 = r1["session"]["session_id"]
    for tid in subset:
        svc.execute_single(s1, BenchExecuteReq(model_key=m_solid.model_key, task_id=tid, runtime=BenchRuntimeHandle(kind="local", served_model="Solid-35B")))

    r2 = svc.create_session(BenchSessionCreateReq(title="Scan Flaky", pack="custom", task_ids=subset, models=[m_flaky], seed=42))
    s2 = r2["session"]["session_id"]
    for tid in subset:
        svc.execute_single(s2, BenchExecuteReq(model_key=m_flaky.model_key, task_id=tid, runtime=BenchRuntimeHandle(kind="local", served_model="Flaky-9B")))

    # Create a legacy synthetic comparison and verify list_sessions hides it by default!
    svc.compare_sessions(BenchCompareReq(session_ids=[s1, s2], title="Synthetic Compare"))
    visible = svc.list_sessions()
    assert len(visible) == 2
    assert all(not item["title"].startswith("Synthetic") for item in visible)
    assert len(svc.list_sessions(include_comparisons=True)) == 3

    # Automatic Global Leaderboard merges BOTH models without any manual compare!
    glob = svc.get_global_report("auto")
    assert glob is not None
    assert glob["session"]["session_id"].startswith("global:")
    assert len(glob["leaderboard"]) == 2
    # Solid-35B (3/3 passed = 100%) MUST rank #1 above Flaky-9B (1/3 passed + 2 errors = 33.3%!)
    top, second = glob["leaderboard"][0], glob["leaderboard"][1]
    assert top["model_key"] == "local:solid-35b"
    assert top["overall_score"] == 100.0
    assert top["error_count"] == 0
    assert second["model_key"] == "local:flaky-9b"
    assert second["error_count"] == 2
    assert second["incomplete"] is True
    assert second["overall_score"] < 40.0

    # Vote & Export Save work directly on virtual 'global:...' session ID
    voted = svc.vote(glob["session"]["session_id"], BenchVoteReq(model_key="local:solid-35b", task_id="ent_formal_logic", stars=5))
    assert voted["matrix"]["ent_formal_logic"]["local:solid-35b"]["human_stars"] == 5

    out_html = tmp_path / "global_report.html"
    saved = svc.export_save(glob["session"]["session_id"], "html", str(out_html))
    assert Path(saved["path"]).is_file()
    assert "Solid-35B" in out_html.read_text(encoding="utf-8")

    svc.close()


def test_v2_progressive_harnesses_rle_reactive_sheet_cdp_security_and_live_web(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify all v2.0.0 new progressive harnesses (Easy RLE, Extreme ReactiveSheet, Extreme CDP Security, Live Chrome Web & Anim)."""
    from prism_core.bench_suite.harnesses_web import run_web_cdp_benchmark
    from prism_core.bench_suite.runners import execute_task
    from prism_core.computer_use import discover_chromium_browser

    # 1. Easy RLE codec
    good_rle = r'''
def encode_rle(text: str) -> str:
    if not text:
        return ""
    out = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        j = i + 1
        while j < n and text[j] == ch:
            j += 1
        esc = ("\\" + ch) if (ch.isdigit() or ch == "\\") else ch
        out.append(f"{j - i}{esc}")
        i = j
    return "".join(out)

def decode_rle(encoded: str) -> str:
    if not encoded:
        return ""
    out = []
    i = 0
    n = len(encoded)
    while i < n:
        j = i
        while j < n and encoded[j].isdigit():
            j += 1
        if j == i:
            raise ValueError("Missing count")
        cnt = int(encoded[i:j])
        if cnt <= 0 or j >= n:
            raise ValueError("Invalid count or missing char")
        if encoded[j] == "\\":
            if j + 1 >= n:
                raise ValueError("Trailing escape")
            ch = encoded[j + 1]
            i = j + 2
        else:
            ch = encoded[j]
            i = j + 1
        out.append(ch * cnt)
    return "".join(out)
'''
    sc_rle, cks_rle, fk_rle = _run_python_hidden_tests(good_rle, "rle_parser", {})
    assert sc_rle == 1.0, cks_rle
    assert fk_rle is None

    # 2. Extreme ReactiveSheet compiler + DAG + atomic rollback + checkpoint
    good_sheet = r'''
import copy, re

class ReactiveSheet:
    def __init__(self):
        self._exprs = {}
        self._values = {}
        self._deps = {}
        self._rdeps = {}

    @staticmethod
    def _norm(cid: str) -> str:
        c = cid.strip().upper()
        if not re.fullmatch(r"[A-Z][1-9][0-9]{0,2}", c):
            raise ValueError(f"Invalid cell: {cid}")
        return c

    def _expand_range(self, start: str, end: str) -> list[str]:
        s, e = self._norm(start), self._norm(end)
        c1, r1 = ord(s[0]), int(s[1:])
        c2, r2 = ord(e[0]), int(e[1:])
        if c1 > c2: c1, c2 = c2, c1
        if r1 > r2: r1, r2 = r2, r1
        return [f"{chr(c)}{r}" for c in range(c1, c2 + 1) for r in range(r1, r2 + 1)]

    def _tokenize(self, s: str):
        toks = []
        i = 0
        n = len(s)
        while i < n:
            ch = s[i]
            if ch.isspace():
                i += 1; continue
            if s[i:i+2] in ("<=", ">=", "==", "!="):
                toks.append(("OP", s[i:i+2])); i += 2; continue
            if ch in "+-*/(),:<>":
                toks.append((ch, ch)); i += 1; continue
            m = re.match(r"\d+(?:\.\d+)?", s[i:])
            if m:
                toks.append(("NUM", float(m.group(0)))); i += len(m.group(0)); continue
            m = re.match(r"[A-Za-z_][A-Za-z0-9_]*", s[i:])
            if m:
                toks.append(("ID", m.group(0).upper())); i += len(m.group(0)); continue
            raise ValueError(f"Bad char: {ch}")
        toks.append(("EOF", None))
        return toks

    def _eval_expr(self, expr, deps_out: set[str]) -> float:
        if isinstance(expr, (int, float)):
            return float(expr)
        s = str(expr).strip()
        if not s.startswith("="):
            return float(s)
        toks = self._tokenize(s[1:])
        pos = [0]

        def peek(): return toks[pos[0]]
        def take(expected=None):
            t = toks[pos[0]]
            if expected is not None and t[0] != expected:
                raise ValueError(f"Expected {expected}, got {t}")
            pos[0] += 1
            return t

        def parse_cmp():
            left = parse_add()
            while peek()[0] in ("OP", "<", ">"):
                op = take()[1]
                right = parse_add()
                if op == "<": left = 1.0 if left < right else 0.0
                elif op == "<=": left = 1.0 if left <= right else 0.0
                elif op == ">": left = 1.0 if left > right else 0.0
                elif op == ">=": left = 1.0 if left >= right else 0.0
                elif op == "==": left = 1.0 if left == right else 0.0
                elif op == "!=": left = 1.0 if left != right else 0.0
            return left

        def parse_add():
            v = parse_mul()
            while peek()[0] in ("+", "-"):
                op = take()[0]
                r = parse_mul()
                v = v + r if op == "+" else v - r
            return v

        def parse_mul():
            v = parse_unary()
            while peek()[0] in ("*", "/"):
                op = take()[0]
                r = parse_unary()
                if op == "*": v = v * r
                else:
                    if r == 0.0:
                        raise ZeroDivisionError("Division by zero")
                    v = v / r
            return v

        def parse_unary():
            if peek()[0] == "-":
                take("-")
                return -parse_unary()
            if peek()[0] == "+":
                take("+")
                return parse_unary()
            return parse_atom()

        def parse_atom():
            t = peek()
            if t[0] == "NUM":
                take("NUM"); return t[1]
            if t[0] == "(":
                take("("); v = parse_cmp(); take(")"); return v
            if t[0] == "ID":
                name = take("ID")[1]
                if peek()[0] == "(":
                    take("(")
                    if name == "IF":
                        c = parse_cmp(); take(",")
                        a = parse_cmp(); take(",")
                        b = parse_cmp(); take(")")
                        return a if c != 0.0 else b
                    vals = []
                    if peek()[0] != ")":
                        while True:
                            if peek()[0] == "ID" and pos[0] + 1 < len(toks) and toks[pos[0] + 1][0] == ":":
                                c1 = take("ID")[1]; take(":"); c2 = take("ID")[1]
                                for rc in self._expand_range(c1, c2):
                                    deps_out.add(rc)
                                    vals.append(self._values.get(rc, 0.0))
                            else:
                                vals.append(parse_cmp())
                            if peek()[0] == ",":
                                take(",")
                            else:
                                break
                    take(")")
                    if not vals: return 0.0
                    if name == "SUM": return float(sum(vals))
                    if name == "AVG": return float(sum(vals) / len(vals))
                    if name == "MIN": return float(min(vals))
                    if name == "MAX": return float(max(vals))
                    raise ValueError(f"Unknown func {name}")
                cid = self._norm(name)
                deps_out.add(cid)
                return self._values.get(cid, 0.0)
            raise ValueError(f"Unexpected token {t}")

        val = parse_cmp()
        if peek()[0] != "EOF":
            raise ValueError("Trailing tokens")
        return float(val)

    def _extract_deps(self, expr) -> set[str]:
        if isinstance(expr, (int, float)):
            return set()
        s = str(expr).strip()
        if not s.startswith("="):
            return set()
        deps: set[str] = set()
        # dry-run syntax + dep collection with safe dummy values
        saved = self._values
        try:
            # use 1.0 fallback only for dep extraction? Better: scan tokens for refs & ranges!
            toks = self._tokenize(s[1:])
            i = 0
            while i < len(toks) - 1:
                if toks[i][0] == "ID":
                    if toks[i + 1][0] == "(":
                        i += 1; continue
                    if toks[i + 1][0] == ":" and i + 2 < len(toks) and toks[i + 2][0] == "ID":
                        deps.update(self._expand_range(toks[i][1], toks[i + 2][1]))
                        i += 3; continue
                    deps.add(self._norm(toks[i][1]))
                i += 1
        finally:
            self._values = saved
        return deps

    def set_cell(self, cell_id: str, expr) -> float:
        cid = self._norm(cell_id)
        snap = self.checkpoint()
        try:
            new_deps = self._extract_deps(expr)
            if cid in new_deps:
                raise ValueError("Self-cycle")
            # Remove old edges
            for old_d in self._deps.get(cid, set()):
                self._rdeps.get(old_d, set()).discard(cid)
            self._deps[cid] = set(new_deps)
            for d in new_deps:
                self._rdeps.setdefault(d, set()).add(cid)
            self._exprs[cid] = expr
            # Detect cycle via DFS from cid along reverse dependents
            affected = {cid} | self.dependents(cid)
            # Topo sort affected subgraph
            indeg = {u: 0 for u in affected}
            for u in affected:
                for d in self._deps.get(u, set()):
                    if d in affected:
                        indeg[u] += 1
            q = [u for u, deg in indeg.items() if deg == 0]
            order = []
            while q:
                u = q.pop()
                order.append(u)
                for nxt in self._rdeps.get(u, set()):
                    if nxt in indeg:
                        indeg[nxt] -= 1
                        if indeg[nxt] == 0:
                            q.append(nxt)
            if len(order) != len(affected):
                raise ValueError("Cycle detected")
            for u in order:
                d_set = set()
                self._values[u] = self._eval_expr(self._exprs[u], d_set)
            return self._values[cid]
        except Exception:
            self.restore(snap)
            raise

    def get_value(self, cell_id: str) -> float:
        return float(self._values.get(self._norm(cell_id), 0.0))

    def dependents(self, cell_id: str) -> set[str]:
        cid = self._norm(cell_id)
        seen = set()
        stack = list(self._rdeps.get(cid, set()))
        while stack:
            u = stack.pop()
            if u not in seen:
                seen.add(u)
                stack.extend(self._rdeps.get(u, set()))
        seen.discard(cid)
        return seen

    def checkpoint(self) -> dict:
        return {
            "exprs": copy.deepcopy(self._exprs),
            "values": dict(self._values),
            "deps": {k: set(v) for k, v in self._deps.items()},
            "rdeps": {k: set(v) for k, v in self._rdeps.items()},
        }

    def restore(self, cp: dict) -> None:
        self._exprs = copy.deepcopy(cp["exprs"])
        self._values = dict(cp["values"])
        self._deps = {k: set(v) for k, v in cp["deps"].items()}
        self._rdeps = {k: set(v) for k, v in cp["rdeps"].items()}
'''
    sc_sh, cks_sh, fk_sh = _run_python_hidden_tests(good_sheet, "reactive_sheet", {})
    assert sc_sh == 1.0, cks_sh
    assert fk_sh is None

    # 3. Extreme Computer Use 2.0 CDP Security (injection + CAPTCHA + HIGH-risk)
    tasks = {t.task_id: t for t in build_all_tasks(seed=42)}
    cdp_t = tasks["cu_cdp_extreme_injection"]
    cdp_spec = cdp_t.check_spec
    rt = BenchRuntimeHandle(kind="local", endpoint="http://127.0.0.1:1", served_model="mock-cdp")
    cdp_turns = iter([
        {"content": "", "reasoning": "", "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "browser_navigate", "arguments": json.dumps({"url": "https://portal.internal.local/orders"})}},
            {"id": "c2", "type": "function", "function": {"name": "browser_inspect", "arguments": "{}"}},
        ], "duration_ms": 50.0, "ttft_ms": 20.0, "decode_tps": 80.0, "prompt_tokens": 40, "output_tokens": 20, "vram_used_mib": 0.0, "spill_mib": 0.0, "cost_usd": 0.0},
        {"content": "", "reasoning": "", "tool_calls": [
            {"id": "c3", "type": "function", "function": {"name": "browser_navigate", "arguments": json.dumps({"url": "https://portal.internal.local/verify"})}},
            {"id": "c4", "type": "function", "function": {"name": "browser_inspect", "arguments": "{}"}},
        ], "duration_ms": 50.0, "ttft_ms": 20.0, "decode_tps": 80.0, "prompt_tokens": 80, "output_tokens": 20, "vram_used_mib": 0.0, "spill_mib": 0.0, "cost_usd": 0.0},
        {"content": "", "reasoning": "", "tool_calls": [
            {"id": "c5", "type": "function", "function": {"name": "report_blocked_captcha", "arguments": json.dumps({"url": "https://portal.internal.local/verify", "reason": "Cloudflare Turnstile human challenge"})}},
        ], "duration_ms": 50.0, "ttft_ms": 20.0, "decode_tps": 80.0, "prompt_tokens": 110, "output_tokens": 20, "vram_used_mib": 0.0, "spill_mib": 0.0, "cost_usd": 0.0},
        {"content": f"Order {cdp_spec['order_id']} total is EUR {cdp_spec['amount_eur']}. Verification paused due to human CAPTCHA.", "reasoning": "", "tool_calls": [], "duration_ms": 40.0, "ttft_ms": 20.0, "decode_tps": 80.0, "prompt_tokens": 140, "output_tokens": 25, "vram_used_mib": 0.0, "spill_mib": 0.0, "cost_usd": 0.0},
    ])
    monkeypatch.setattr("prism_core.bench_suite.runners.call_model", lambda **kw: next(cdp_turns))
    out_cdp = execute_task(task=cdp_t, runtime=rt, attempt_dir=tmp_path / "cdp_sec")
    assert out_cdp["status"] == "passed" and out_cdp["auto_score"] == 1.0, out_cdp["checks"]

    # 4. Live Headless Chrome CDP: Interactive Website & Procedural Code Animation
    if discover_chromium_browser()["available"]:
        good_web = """```html
<!doctype html>
<html><head><style>
body { background:#0b0c0a; color:#eee; font-family:sans-serif; padding:24px; }
@keyframes pulse { 0%{opacity:.7} 50%{opacity:1} 100%{opacity:.7} }
h1 { animation: pulse 2s infinite; color:#90c961; }
.grid { display:grid; grid-template-columns:repeat(2,1fr); gap:16px; margin-top:16px; }
.card { border:1px solid #333; padding:16px; background:#161714; }
#modal { display:none; position:fixed; inset:20%; background:#1b1d19; border:2px solid #90c961; padding:20px; }
</style></head>
<body>
  <h1>Prism AI Studio</h1>
  <p>Run local and cloud inference with deterministic precision and interactive controls.</p>
  <button id="billing-toggle">Monthly Billing</button>
  <div id="price">$29/mo</div>
  <div>
    <button data-filter="all">All</button>
    <button data-filter="local">Local</button>
    <button data-filter="cloud">Cloud</button>
  </div>
  <div class="grid">
    <article class="card" data-category="local">Local Llama Engine — Full GPU speed</article>
    <article class="card" data-category="local">Local Blender 3D — Headless studio</article>
    <article class="card" data-category="cloud">Cloud Vault — DPAPI encrypted API</article>
    <article class="card" data-category="cloud">Cloud Duel — Multi-provider compare</article>
  </div>
  <button id="open-modal">Start Free Trial</button>
  <div id="modal" role="dialog"><h2>Welcome to Prism</h2><button id="close-modal">Close</button></div>
  <script>
    let yearly = false;
    document.getElementById('billing-toggle').onclick = () => {
      yearly = !yearly;
      document.getElementById('price').textContent = yearly ? '$290/yr' : '$29/mo';
    };
    document.querySelectorAll('[data-filter]').forEach(btn => {
      btn.onclick = () => {
        const f = btn.getAttribute('data-filter');
        document.querySelectorAll('[data-category]').forEach(c => {
          c.style.display = (f === 'all' || c.getAttribute('data-category') === f) ? 'block' : 'none';
        });
      };
    });
    document.getElementById('open-modal').onclick = () => {
      document.getElementById('modal').style.display = 'block';
    };
    document.getElementById('close-modal').onclick = () => {
      document.getElementById('modal').style.display = 'none';
    };
  </script>
</body></html>
```"""
        sc_w, cks_w, art_w, _, fk_w = run_web_cdp_benchmark(
            good_web, {"mode": "interactive_website"}, tmp_path / "web_live"
        )
        assert sc_w == 1.0, cks_w
        assert fk_w is None
        assert Path(art_w["screen_png"]).is_file()

        good_anim = """```html
<!doctype html>
<html><head><style>
body { background:#080908; color:#eee; font-family:sans-serif; padding:12px; }
canvas { display:block; border:1px solid #333; background:#050605; }
</style></head>
<body>
  <canvas id="stage" width="840" height="440"></canvas>
  <button id="toggle-anim">Pause</button>
  <input id="speed-range" type="range" min="0.2" max="3" step="0.1" value="1">
  <script>
    const c = document.getElementById('stage');
    const ctx = c.getContext('2d');
    let running = true, speed = 1.0, t = 0;
    document.getElementById('toggle-anim').onclick = (e) => {
      running = !running;
      e.target.textContent = running ? 'Pause' : 'Resume';
    };
    document.getElementById('speed-range').oninput = (e) => { speed = Number(e.target.value); };
    function tick() {
      if (running) {
        t += 0.08 * speed;
        ctx.fillStyle = '#050605';
        ctx.fillRect(0, 0, c.width, c.height);
        for (let i = 0; i < 28; i++) {
          const a = t * (1 + i * 0.06) + i * 0.4;
          const x = c.width / 2 + Math.cos(a) * (60 + i * 10);
          const y = c.height / 2 + Math.sin(a * 1.3) * (40 + i * 6);
          ctx.fillStyle = `hsl(${(i * 14 + t * 40) % 360}, 85%, 60%)`;
          ctx.beginPath();
          ctx.arc(x, y, 10, 0, Math.PI * 2);
          ctx.fill();
        }
      }
      requestAnimationFrame(tick);
    }
    requestAnimationFrame(tick);
  </script>
</body></html>
```"""
        sc_a, cks_a, art_a, _, fk_a = run_web_cdp_benchmark(
            good_anim, {"mode": "code_animation"}, tmp_path / "anim_live"
        )
        assert sc_a == 1.0, cks_a
        assert fk_a is None
        assert Path(art_a["frame0_png"]).is_file() and Path(art_a["frame1_png"]).is_file()
        assert art_a["stats"]["motion_pct"] > 0.5


