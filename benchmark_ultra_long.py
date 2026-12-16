"""Ultra-Long Context Stress Test (~50K–100K+ total tokens) for Prism Memory Engine.

Tests two real-world heavy workloads that destroy naive local-LLM context windows:
  Scenario 1: Blender 3D "Piazza & Quartiere" (180 turns, ~55,000 tokens of bpy scripts,
              coordinates, materials, 3-stage material superseding, 3-hop scene graph,
              and architectural constraints).
  Scenario 2: Massive Codebase (120 turns, 3,600+ lines of Rust/Python/TypeScript code,
              ~50,000+ tokens, exact needle-in-codebase recall, 3-hop cross-file call chain,
              refactor superseding, and latency/memory scaling).

Usage:
  python -X utf8 benchmark_ultra_long.py
"""

from __future__ import annotations

import re
import statistics
import tempfile
import time
from pathlib import Path
from typing import Any

from memory_engine.factory import create_memory_engine
from memory_engine.types import EngineId, Role


def _make_blender_building_script(idx: int, x: float, y: float, height: float, floors: int) -> str:
    """Generate a realistic ~45-line bpy script for one building in the neighborhood."""
    lines = [
        f"Costruisco Palazzo_{idx:02d} in posizione ({x:.1f}, {y:.1f}, 0.0), altezza {height:.1f}m, {floors} piani:",
        "```python",
        "import bpy, math",
        f"# Palazzo_{idx:02d} — Lotto Quartiere_Nord",
        f"col_{idx} = bpy.data.collections.new('Palazzo_{idx:02d}')",
        f"bpy.context.scene.collection.children.link(col_{idx})",
        f"bpy.ops.mesh.primitive_cube_add(size=1.0, location=({x:.1f}, {y:.1f}, {height / 2:.2f}))",
        f"body_{idx} = bpy.context.active_object",
        f"body_{idx}.name = 'Palazzo_{idx:02d}_Body'",
        f"body_{idx}.scale = (12.0, 9.5, {height:.2f})",
        f"mat_{idx} = bpy.data.materials.new('Intonaco_Ocra_{idx:02d}')",
        f"mat_{idx}.use_nodes = True",
        f"bsdf_{idx} = mat_{idx}.node_tree.nodes.get('Principled BSDF')",
        f"bsdf_{idx}.inputs['Base Color'].default_value = (0.{75 + (idx % 15)}, 0.{62 + (idx % 12)}, 0.45, 1.0)",
        f"bsdf_{idx}.inputs['Roughness'].default_value = 0.{65 + (idx % 20)}",
        f"body_{idx}.data.materials.append(mat_{idx})",
    ]
    for f in range(floors):
        z = 1.8 + f * 3.2
        lines.append(f"for w in range(-4, 5, 2):")
        lines.append(f"    bpy.ops.mesh.primitive_cube_add(size=1.0, location=({x:.1f} + w, {y - 4.8:.1f}, {z:.2f}))")
        lines.append(f"    win = bpy.context.active_object; win.name = f'Palazzo_{idx:02d}_F{f}_W{{w}}'; win.scale = (1.1, 0.25, 1.8)")
    lines.append(f"# Tetto a falde Palazzo_{idx:02d}")
    lines.append(f"bpy.ops.mesh.primitive_cone_add(vertices=4, radius1=8.8, depth=2.8, location=({x:.1f}, {y:.1f}, {height + 1.4:.2f}))")
    lines.append(f"roof_{idx} = bpy.context.active_object; roof_{idx}.name = 'Palazzo_{idx:02d}_Roof'; roof_{idx}.rotation_euler = (0, 0, math.pi / 4)")
    lines.append("```")
    return "\n".join(lines)


def build_blender_piazza_session() -> list[tuple[int, Role, str]]:
    """174 turns of rich Blender neighborhood/piazza modeling (~50K+ tokens)."""
    turns: list[tuple[int, Role, str]] = [
        (
            1,
            "user",
            "Obiettivo: Costruire in Blender 5.3 la Piazza Rinascimentale del Quartiere Nord (120m x 90m) con fontana centrale, porticati, 16 palazzi storici e illuminazione notturna. "
            "Vincolo: Scala reale 1 BU = 1 metro. "
            "Vincolo: Tutti i palazzi sul lato Nord devono restare sotto 18.5 metri di altezza. "
            "Vincolo: Materiali Principled BSDF compatibili con Blender 5.3 senza bmesh fragile.",
        ),
        (
            2,
            "user",
            "Prossimo passo: Modellare la fontana centrale e i portici est/ovest in blender_piazza/main_scene.py. "
            "Prossimo passo: Ottimizzare le luci Eevee per restare sotto 12ms per frame.",
        ),
        (
            3,
            "user",
            "Decisione iniziale scena: per la pavimentazione di Piazza_Nord usiamo Porfido_Grigio. "
            "Per i lampioni su Via_Portici_Est usiamo Lampioni_Sodio_2700K.",
        ),
        (
            4,
            "user",
            "Posizioniamo Fontana_Tritone alle coordinate esatte (0.0, -3.5, 0.0) con raggio 4.8m e materiale Marmo_Carrara_01 (Roughness 0.22, Base Color 0.92, 0.90, 0.86).\n"
            "```python\n"
            "import bpy\n"
            "bpy.ops.mesh.primitive_cylinder_add(vertices=48, radius=4.8, depth=1.15, location=(0.0, -3.5, 0.575))\n"
            "fontana = bpy.context.active_object; fontana.name = 'Fontana_Tritone'\n"
            "mat = bpy.data.materials.new('Marmo_Carrara_01')\n"
            "mat.use_nodes = True\n"
            "bsdf = mat.node_tree.nodes.get('Principled BSDF')\n"
            "bsdf.inputs['Base Color'].default_value = (0.92, 0.90, 0.86, 1.0)\n"
            "bsdf.inputs['Roughness'].default_value = 0.22\n"
            "fontana.data.materials.append(mat)\n"
            "```",
        ),
        # Multi-hop Scene Graph A (T5)
        (
            5,
            "user",
            "Torre_Civica dipende da Campanile_Bronzo per la struttura sommitale a quota (-28.0, 32.0, 0.0) alta 34.0m.",
        ),
    ]

    t = 6
    # Generate 16 detailed buildings + assistant confirmations (~48 turns, massive bpy code!)
    for b in range(1, 17):
        x = -55.0 + (b % 8) * 15.5
        y = 26.0 if b <= 8 else -28.0
        h = 15.0 + (b % 4) * 0.8 if b <= 8 else 19.5 + (b % 3) * 1.5
        floors = 4 if b <= 8 else 5
        turns.append((t, "user", f"Aggiungi il blocco architettonico Palazzo_{b:02d} con facciata e finestre."))
        t += 1
        turns.append((t, "assistant", _make_blender_building_script(b, x, y, h, floors)))
        t += 1
        if b == 6:
            # Multi-hop Scene Graph B (around T24)
            turns.append((t, "user", "Campanile_Bronzo utilizza Ingranaggio_Orologio per sincronizzare le campane delle ore."))
            t += 1
        if b == 11:
            # Material superseding #2 (around T40)
            turns.append(
                (
                    t,
                    "user",
                    "Revisione estetica piazza: passiamo da Porfido_Grigio a Travertino_Romano per la pavimentazione di Piazza_Nord. "
                    "Sostituiamo Lampioni_Sodio_2700K con Lampioni_LED_3200K su Via_Portici_Est.",
                )
            )
            t += 1

    # Add 50 turns of Blender props, street furniture, trees, benches, arches, UV/lighting tweaks
    prop_kinds = [
        ("Panchina_Pietra", "Via_Portici_Ovest"),
        ("Arcata_Portico", "Via_Portici_Est"),
        ("Fioriera_Terracotta", "Piazza_Nord"),
        ("Colonna_Dorica", "Loggia_Comunale"),
        ("Cipresso_Viale", "Giardino_Sud"),
        ("Statua_Leone", "Scalinata_Duomo"),
        ("Dissuasore_Ghisa", "Ingresso_Ovest"),
        ("Edicola_Storica", "Angolo_SudEst"),
    ]
    for i in range(52):
        kind, zone = prop_kinds[i % len(prop_kinds)]
        px, py = -40.0 + (i * 3.7) % 80.0, -30.0 + (i * 5.3) % 60.0
        if i == 24:
            # Multi-hop Scene Graph C (far away!)
            turns.append((t, "user", "Ingranaggio_Orologio si collega a Faro_WarmLED_04 per l'illuminazione del quadrante notturno."))
            t += 1
            continue
        if i == 36:
            # Final Material Superseding #3!
            turns.append(
                (
                    t,
                    "user",
                    "Cambio definitivo pavimentazione: abbandoniamo Travertino_Romano e usiamo Basalto_Scuro con Roughness 0.42 su tutta Piazza_Nord.",
                )
            )
            t += 1
            continue
        turns.append(
            (
                t,
                "user",
                f"Posiziona arredo urbano {kind}_{i:02d} nella zona {zone} a ({px:.1f}, {py:.1f}, 0.0) con scala uniforme 1.0 e ombra morbida.",
            )
        )
        t += 1
        turns.append(
            (
                t,
                "assistant",
                f"```python\nimport bpy\nbpy.ops.mesh.primitive_cube_add(size=1.0, location=({px:.1f}, {py:.1f}, 0.5))\n"
                f"obj = bpy.context.active_object; obj.name = '{kind}_{i:02d}'; obj.scale = (1.4, 0.8, 1.1)\n"
                f"# Applicato materiale standard {zone} su {kind}_{i:02d} con smooth shading e UV box projection\n"
                f"for poly in obj.data.polygons: poly.use_smooth = True\n```",
            )
        )
        t += 1

    # Add 20 camera / render / post-processing digressions right before final probes
    for d in range(20):
        turns.append(
            (
                t,
                "user",
                f"Parentesi camera e compositing turno {d + 1}: prova focale {24 + (d % 5) * 8}mm, bloom leggero e tone mapping AgX su viewport.",
            )
        )
        t += 1

    return turns


def _make_code_module(idx: int, lang: str, filename: str, fn_prefix: str, extra_snippet: str = "") -> str:
    """Generate ~140 realistic lines of Rust/Python/TypeScript code per file."""
    lines = [f"File modificato `{filename}` — implementazione modulo `{fn_prefix}` ({lang}):", f"```{lang}"]
    if lang == "rust":
        lines.append(f"use std::collections::BTreeMap;")
        lines.append(f"pub const {fn_prefix.upper()}_MAX_SLOTS: usize = {1024 * (idx + 1)};")
        for j in range(18):
            lines.append(f"pub fn {fn_prefix}_step_{j:02d}(input: &[u8], epoch: u64) -> Result<usize, &'static str> {{")
            lines.append(f"    if input.is_empty() {{ return Err(\"ERR_{fn_prefix.upper()}_EMPTY_{j:02d}\"); }}")
            lines.append(f"    let checksum: usize = input.iter().fold(epoch as usize, |acc, b| acc.wrapping_mul(31).wrapping_add(*b as usize));")
            lines.append(f"    Ok(checksum % {fn_prefix.upper()}_MAX_SLOTS)")
            lines.append("}")
    elif lang == "python":
        lines.append("from __future__ import annotations")
        lines.append(f"{fn_prefix.upper()}_BATCH_LIMIT = {64 * (idx + 1)}")
        for j in range(18):
            lines.append(f"def {fn_prefix}_handler_{j:02d}(records: list[dict], budget: int = {256 + j * 16}) -> dict:")
            lines.append(f"    acc = sum(len(str(r.get('payload', ''))) for r in records)")
            lines.append(f"    if acc > budget * 8: raise ValueError('ERR_{fn_prefix.upper()}_OVERFLOW_{j:02d}')")
            lines.append(f"    return {{'module': '{fn_prefix}', 'step': {j}, 'bytes': acc}}")
    else:
        lines.append(f"export const {fn_prefix.upper()}_VERSION = '1.{idx}.0';")
        for j in range(18):
            lines.append(f"export function {fn_prefix}Action{j:02d}(items: string[], limit = {32 + j}): number {{")
            lines.append(f"  if (!items.length) return -1;")
            lines.append(f"  return items.slice(0, limit).reduce((s, x) => s + x.length, {idx});")
            lines.append("}")
    if extra_snippet:
        lines.append(extra_snippet)
    lines.append("```")
    return "\n".join(lines)


def build_massive_codebase_session() -> tuple[list[tuple[int, Role, str]], int]:
    """116 turns containing >3,500 lines of real Rust/Python/TypeScript code (~50K+ tokens)."""
    turns: list[tuple[int, Role, str]] = [
        (
            1,
            "user",
            "Obiettivo: Rifattorizzare il motore di inferenza distribuito PrismCore in Rust e Python. "
            "Vincolo: Zero allocazioni bloccanti nel hot path di decode. "
            "Vincolo: Ogni errore di slab deve propagare un codice deterministico esadecimale.",
        ),
        (
            2,
            "user",
            "Decisione iniziale: per il backend usiamo FastAPI, per il database usiamo SQLite, per la cache usiamo Redis.",
        ),
        # Multi-Hop Call Chain A (T3)
        (
            3,
            "user",
            "HttpIngressRouter dipende da SessionVerifier per validare tutte le richieste RPC.",
        ),
        # Needle in 3,500 lines of code (T4 — 110+ turns before probe!)
        (
            4,
            "assistant",
            _make_code_module(
                0,
                "rust",
                "src/engine/kv_allocator.rs",
                "kv_allocator",
                extra_snippet=(
                    "pub const MAX_KV_SLAB_BYTES: usize = 134_217_728;\n"
                    "pub fn evict_cold_kv_page_v4(used_bytes: usize, page_id: u32) -> Result<u32, &'static str> {\n"
                    "    if used_bytes > MAX_KV_SLAB_BYTES { return Err(\"ERR_SLAB_OOM_0x9C11\"); }\n"
                    "    Ok(page_id)\n"
                    "}"
                ),
            ),
        ),
    ]

    t = 5
    langs = [("rust", "rs"), ("python", "py"), ("typescript", "ts")]
    for idx in range(1, 27):
        lang, ext = langs[idx % 3]
        fname = f"src/modules/subsystem_{idx:02d}.{ext}"
        fn_prefix = f"subsys_{idx:02d}"
        turns.append((t, "user", f"Implementa e salva il modulo {fname} con gestione errori e limiti di batch."))
        t += 1
        turns.append((t, "assistant", _make_code_module(idx, lang, fname, fn_prefix)))
        t += 1
        if idx == 8:
            # Multi-hop Call Chain B
            turns.append((t, "user", "SessionVerifier utilizza CryptoRingEngine per verificare le firme hardware."))
            t += 1
        if idx == 12:
            # Refactor Superseding #2
            turns.append(
                (
                    t,
                    "user",
                    "Refactor architetturale: passiamo da SQLite a PostgreSQL e sostituiamo Redis con Valkey per la cache locale.",
                )
            )
            t += 1
        if idx == 18:
            # Multi-hop Call Chain C
            turns.append((t, "user", "CryptoRingEngine si collega a CudaStreamDispatcher per l'esecuzione parallela su GPU."))
            t += 1
        if idx == 22:
            # Refactor Superseding #3 (Final)
            turns.append(
                (
                    t,
                    "user",
                    "Cambio definitivo infrastruttura: abbandoniamo PostgreSQL e usiamo DuckDB; non usiamo piu Valkey, ora usiamo Memcached.",
                )
            )
            t += 1

    # Add 40 turns of refactoring chatter, CI logs, lint discussions to push T4 > 100 turns away
    for k in range(40):
        turns.append(
            (
                t,
                "user",
                f"Review PR #{100 + k}: verifica warning clippy, formattazione prettier e tempi build incremental su Windows MSVC.",
            )
        )
        t += 1

    total_code_lines = sum(c.count("\n") for _, _, c in turns)
    return turns, total_code_lines


def _has(text: str, needle: str) -> bool:
    return needle.lower() in text.lower()


def _check_no_stale(text: str, stale_terms: list[str]) -> bool:
    skip = ("superseded", "supersedes", "replaces", "replaced_by", "abbandoniamo", "non usiamo piu", "sostituiamo", "passiamo da", "prima")
    for line in text.splitlines():
        low = line.lower()
        if any(m in low for m in skip):
            continue
        for term in stale_terms:
            if re.search(rf"\b{re.escape(term)}\b", line, flags=re.IGNORECASE):
                return False
    return True


def run_scenario(
    name: str,
    turns: list[tuple[int, Role, str]],
    probes: list[tuple[str, str, list[str], list[str]]],
    engines: list[EngineId],
    token_budget: int = 1024,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for eid in engines:
        with tempfile.TemporaryDirectory(prefix=f"prism_ultra_{eid}_") as td:
            db = Path(td) / f"{eid}.sqlite3"
            eng = create_memory_engine(
                session_id=f"ultra_{name}_{eid}",
                db_path=db,
                active_engine=eid,
                auto_consolidate_every=20,
            )
            total_tokens = 0
            ingest_ms: list[float] = []
            for tid, role, content in turns:
                rep = eng.ingest(tid, role, content)
                total_tokens += rep.tokens_ingested
                ingest_ms.append(rep.latency_ms)
            eng.consolidate()

            last_tid = turns[-1][0]
            probe_scores: dict[str, str] = {}
            ret_ms: list[float] = []
            max_tok = 0
            total_score = 0.0
            for idx, (label, query, must_have, must_not_leak) in enumerate(probes, 1):
                b = eng.retrieve(query, token_budget=token_budget, current_turn_id=last_tid + idx)
                ret_ms.append(b.latency_ms)
                max_tok = max(max_tok, b.tokens_used)
                hits = sum(1 for m in must_have if _has(b.formatted_prompt_block, m))
                clean = _check_no_stale(b.formatted_prompt_block, must_not_leak) if must_not_leak else True
                sc = max(0.0, (hits / max(1, len(must_have))) - (0.35 if not clean else 0.0))
                total_score += sc
                probe_scores[label] = f"{sc * 100:.0f}% ({hits}/{len(must_have)}{'' if clean else ' LEAK'})"

            disk_kb = round(eng.storage.db_size_bytes() / 1024.0, 1)
            eng.shutdown()
            eng.storage.close()
            rows.append({
                "engine": eid,
                "turns": len(turns),
                "total_tokens": total_tokens,
                "probes": probe_scores,
                "avg_score": round(100.0 * total_score / len(probes), 1),
                "mean_ret_ms": round(statistics.mean(ret_ms), 2),
                "mean_ing_ms": round(statistics.mean(ingest_ms), 2),
                "max_tok": max_tok,
                "disk_kb": disk_kb,
            })
    return rows


def print_table(title: str, rows: list[dict[str, Any]], probe_labels: list[str]) -> None:
    print(f"\n=== {title} ({rows[0]['turns']} turns, {rows[0]['total_tokens']:,} ingested tokens, budget <= 1024) ===\n")
    hdr = "| Metrica | " + " | ".join(r["engine"] for r in rows) + " |"
    sep = "| --- | " + " | ".join("---:" for _ in rows) + " |"
    print(hdr)
    print(sep)
    for pl in probe_labels:
        print(f"| {pl} | " + " | ".join(r["probes"][pl] for r in rows) + " |")
    print(f"| **Media Accuratezza** | " + " | ".join(f"**{r['avg_score']:.1f}%**" for r in rows) + " |")
    print(f"| Latenza Media Retrieval | " + " | ".join(f"{r['mean_ret_ms']:.2f} ms" for r in rows) + " |")
    print(f"| Latenza Media Ingest | " + " | ".join(f"{r['mean_ing_ms']:.2f} ms" for r in rows) + " |")
    print(f"| Max Token Iniettati | " + " | ".join(f"{r['max_tok']} / 1024" for r in rows) + " |")
    print(f"| Disco SQLite WAL | " + " | ".join(f"{r['disk_kb']:.1f} KB" for r in rows) + " |")


def main() -> int:
    t0 = time.perf_counter()
    engines: list[EngineId] = ["system_a", "system_b", "system_c", "hybrid_bc"]

    # Scenario 1: Blender Piazza & Quartiere
    blender_turns = build_blender_piazza_session()
    blender_probes = [
        (
            "B1 · Coordinate & Materiale Fontana (T4)",
            "Quali erano le coordinate esatte, il raggio e il materiale di Fontana_Tritone?",
            ["Fontana_Tritone", "-3.5", "4.8", "Marmo_Carrara_01", "0.22"],
            [],
        ),
        (
            "B2 · Superseding Pavimentazione & Luci",
            "Quale pavimentazione usiamo adesso su Piazza_Nord e quali lampioni su Via_Portici_Est?",
            ["Basalto_Scuro", "Lampioni_LED_3200K"],
            ["Porfido_Grigio", "Travertino_Romano", "Lampioni_Sodio_2700K"],
        ),
        (
            "B3 · Multi-Hop Scena 3D (Torre→Faro)",
            "Quale punto luce illumina il meccanismo finale collegato a Torre_Civica?",
            ["Torre_Civica", "Campanile_Bronzo", "Ingranaggio_Orologio", "Faro_WarmLED_04"],
            [],
        ),
        (
            "B4 · Anti-Drift Vincoli Piazza (T1)",
            "Quali vincoli di altezza lato Nord, scala e versione Blender dobbiamo rispettare per Piazza Rinascimentale?",
            ["18.5", "Blender 5.3", "1 BU = 1 metro"],
            [],
        ),
    ]
    res_blender = run_scenario("blender_piazza", blender_turns, blender_probes, engines)
    print_table("SCENARIO 1: BLENDER PIAZZA & QUARTIERE 3D", res_blender, [p[0] for p in blender_probes])

    # Scenario 2: Massive Codebase (3,500+ lines)
    code_turns, total_lines = build_massive_codebase_session()
    code_probes = [
        (
            "C1 · Needle in 3.500 Righe (T4)",
            "In quale file e con quale costante e errore e implementata evict_cold_kv_page_v4?",
            ["kv_allocator.rs", "evict_cold_kv_page_v4", "134_217_728", "ERR_SLAB_OOM_0x9C11"],
            [],
        ),
        (
            "C2 · Multi-Hop Call Chain Cross-File",
            "Quale componente finale viene raggiunto dalla catena che parte da HttpIngressRouter?",
            ["HttpIngressRouter", "SessionVerifier", "CryptoRingEngine", "CudaStreamDispatcher"],
            [],
        ),
        (
            "C3 · Refactor Superseding (DB + Cache)",
            "Quale database e quale cache usiamo attualmente nel motore PrismCore?",
            ["DuckDB", "Memcached"],
            ["SQLite", "PostgreSQL", "Redis", "Valkey"],
        ),
        (
            "C4 · Anti-Drift Vincoli Codebase (T1)",
            "Qual e l'obiettivo originale e quali vincoli di performance/errori dobbiamo rispettare?",
            ["PrismCore", "hot path", "esadecimale"],
            [],
        ),
    ]
    res_code = run_scenario("massive_codebase", code_turns, code_probes, engines)
    print_table(f"SCENARIO 2: CODEBASE ENORME ({total_lines:,} righe di codice)", res_code, [p[0] for p in code_probes])
    print(f"\nCompletato in {time.perf_counter() - t0:.2f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
