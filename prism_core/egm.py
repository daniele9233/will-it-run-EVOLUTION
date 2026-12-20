"""Elephant-Goldfish Model (EGM) — Optional Spec-First & Stateless Fresh-Eyes Review Mode.

Inspired by Google's open-source Elephant-Goldfish Model (Apache-2.0,
https://github.com/google/elephant-goldfish-model), adapted natively for local 7B-35B LLMs
and Kikkoderiso Prism's Sistema D+ persistent memory (0 MB extra VRAM: reuses the exact
same loaded model via a stateless, zero-chat-history Goldfish review call).

Workflow:
1. Elephant (Long-Horizon Context): uses Sistema D+ project memory + workspace inventory to
   write a concrete technical specification before editing any code.
2. Goldfish (Zero-Memory Reviewer): fresh stateless LLM pass seeing ONLY the written spec
   and targeted workspace files (zero chat history) to catch unstated assumptions, blind
   spots, edge cases, security issues, and doc-vs-code drift.
3. Handoff: feeds the verified specification + Goldfish fixes directly into AgentOrchestrator.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, Callable, Literal

from .paths import redact_text

try:
    from fastapi import APIRouter
    from pydantic import BaseModel, Field

    _HAS_FASTAPI = True
except Exception:  # pragma: no cover
    APIRouter = Any  # type: ignore[misc, assignment]
    BaseModel = object  # type: ignore[misc, assignment]
    Field = lambda *a, **kw: None  # type: ignore[assignment]
    _HAS_FASTAPI = False

_THINK_RE = re.compile(r"<think>[\s\S]*?</think>\s*", re.IGNORECASE)
_ROUTE_RE = re.compile(r'@(?:app|router)\.(get|post|put|delete|patch)\(\s*["\']([^"\']+)["\']')
_IPC_RE = re.compile(r"tauri::generate_handler!\[([\s\S]*?)\]")


def _strip_think(text: str) -> str:
    return _THINK_RE.sub("", text or "").strip()


def _extract_json_obj(text: str) -> dict[str, Any] | None:
    clean = _strip_think(text)
    if not clean:
        return None
    fenced = re.search(r"```(?:json)?\s*\r?\n([\s\S]*?)```", clean, re.IGNORECASE)
    if fenced:
        try:
            obj = json.loads(fenced.group(1).strip())
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    start = clean.find("{")
    end = clean.rfind("}")
    if start != -1 and end > start:
        try:
            obj = json.loads(clean[start : end + 1])
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    return None


def build_elephant_messages(
    *,
    user_request: str,
    workspace_inventory: str = "",
    memory_context: str = "",
    file_excerpts: str = "",
) -> list[dict[str, Any]]:
    """Build the context-rich Elephant prompt (spec-only, zero code edits)."""
    sys_prompt = (
        "Sei l'ELEPHANT nel workflow Elephant-Goldfish Model (EGM) di Kikkoderiso Prism.\n"
        "REGOLA FERREA: in questa fase NON scrivere codice applicativo completo né chiamare tool.\n"
        "Produci una Specifica Tecnica compatta, concreta e verificabile in Markdown con esattamente queste 4 sezioni:\n"
        "## Obiettivo e Invarianti\n"
        "## File e Contratti Coinvolti\n"
        "## Edge Case e Sicurezza\n"
        "## Piano di Verifica\n"
        "Sii sintetico (max ~350 parole), esplicita ogni assunzione e cita solo file reali."
    )
    parts = [f"Richiesta utente:\n{user_request.strip()}"]
    if memory_context.strip():
        parts.append(f"Memoria persistente Sistema D+:\n{memory_context.strip()[:2500]}")
    if workspace_inventory.strip():
        parts.append(f"Inventario workspace:\n{workspace_inventory.strip()[:2500]}")
    if file_excerpts.strip():
        parts.append(f"Estratti file rilevanti:\n{file_excerpts.strip()[:3000]}")
    return [
        {"role": "system", "content": sys_prompt},
        {"role": "user", "content": "\n\n".join(parts)},
    ]


def build_goldfish_messages(
    *,
    spec_md: str,
    file_excerpts: str = "",
    perspective: Literal["spec_audit", "edge_cases_security"] = "spec_audit",
) -> list[dict[str, Any]]:
    """Build a strictly STATELESS Goldfish prompt (ZERO chat history, fresh-eyes critique)."""
    focus = (
        "Cerca assunzioni non dichiarate, ambiguità nei contratti, file mancanti o passi incompleti."
        if perspective == "spec_audit"
        else "Cerca bug sottili, race condition, edge case, rischi di sicurezza, leak di risorse/VRAM e regressioni."
    )
    sys_prompt = (
        "Sei il GOLDFISH (revisore indipendente a memoria zero) nel workflow Elephant-Goldfish Model (EGM).\n"
        "Non conosci la chat precedente: giudichi SOLO ciò che è scritto nella specifica e negli estratti di codice.\n"
        f"Focus di questa revisione: {focus}\n"
        "Restituisci ESCLUSIVAMENTE un oggetto JSON valido con questa struttura:\n"
        '{"verdict":"approve"|"revise","score":0-100,"blind_spots":["..."],"missing_edge_cases":["..."],'
        '"ambiguities":["..."],"concrete_fixes":["..."]}'
    )
    user_parts = [f"### SPECIFICA DA REVISIONARE\n{spec_md.strip()[:6000]}"]
    if file_excerpts.strip():
        user_parts.append(f"### ESTRATTI CODICE TARGET\n{file_excerpts.strip()[:4000]}")
    return [
        {"role": "system", "content": sys_prompt},
        {"role": "user", "content": "\n\n".join(user_parts)},
    ]


def parse_goldfish_review(raw_text: str, *, perspective: str = "spec_audit", duration_ms: float = 0.0) -> dict[str, Any]:
    obj = _extract_json_obj(raw_text) or {}
    verdict = str(obj.get("verdict") or "").strip().lower()
    if verdict not in ("approve", "revise"):
        verdict = "revise" if (obj.get("blind_spots") or obj.get("missing_edge_cases") or obj.get("concrete_fixes")) else "approve"
    raw_score = obj.get("score")
    try:
        score = max(0, min(100, int(round(float(raw_score)))))
    except Exception:
        score = 85 if verdict == "approve" else 65

    def _str_list(val: Any) -> list[str]:
        if not isinstance(val, list):
            return []
        return [redact_text(str(x).strip())[:220] for x in val if str(x).strip()][:8]

    return {
        "perspective": perspective,
        "verdict": verdict,
        "score": score,
        "blind_spots": _str_list(obj.get("blind_spots")),
        "missing_edge_cases": _str_list(obj.get("missing_edge_cases")),
        "ambiguities": _str_list(obj.get("ambiguities")),
        "concrete_fixes": _str_list(obj.get("concrete_fixes")),
        "raw_fallback": "" if obj else _strip_think(raw_text)[:800],
        "duration_ms": round(duration_ms, 1),
    }


def extract_workspace_code_facts(workspace: Path) -> dict[str, Any]:
    """Deterministically extract ground-truth versions, HTTP routes, IPC commands, and doc claims for Drift Audit."""
    root = workspace.resolve()
    versions: dict[str, str] = {}
    for rel, pat in (
        ("desktop/package.json", r'"version"\s*:\s*"([^"]+)"'),
        ("desktop/src-tauri/tauri.conf.json", r'"version"\s*:\s*"([^"]+)"'),
        ("desktop/src-tauri/Cargo.toml", r'(?m)^version\s*=\s*"([^"]+)"'),
        ("package.json", r'"version"\s*:\s*"([^"]+)"'),
    ):
        p = root / rel
        if p.is_file():
            m = re.search(pat, p.read_text(encoding="utf-8", errors="replace"))
            if m:
                versions[rel] = m.group(1)

    routes: list[tuple[str, str]] = []
    for py_file in sorted(root.rglob("*.py")):
        parts = set(py_file.parts)
        if parts & {".git", ".build", "node_modules", "__pycache__", "reference", "review", "tests", ".venv", "venv"}:
            continue
        try:
            txt = py_file.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        routes.extend((m.upper(), p) for m, p in _ROUTE_RE.findall(txt))
    unique_routes = sorted(set(routes))
    duplicate_route_count = max(0, len(routes) - len(unique_routes))

    ipc_commands: list[str] = []
    main_rs = root / "desktop" / "src-tauri" / "src" / "main.rs"
    if main_rs.is_file():
        m = _IPC_RE.search(main_rs.read_text(encoding="utf-8", errors="replace"))
        if m:
            ipc_commands = [c.strip().split("::")[-1] for c in m.group(1).split(",") if c.strip()]

    # Deterministic drift findings
    findings: list[dict[str, Any]] = []
    uniq_vers = set(versions.values())
    if len(uniq_vers) > 1:
        findings.append(
            {
                "severity": "high",
                "kind": "version_mismatch",
                "detail": f"Versioni disallineate tra manifesti: {versions}",
            }
        )
    if duplicate_route_count > 0:
        findings.append(
            {
                "severity": "high",
                "kind": "duplicate_routes",
                "detail": f"Rilevate {duplicate_route_count} definizioni di rotte HTTP duplicate nel backend.",
            }
        )

    readme = root / "README.md"
    if readme.is_file() and versions:
        r_txt = readme.read_text(encoding="utf-8", errors="replace")
        primary_ver = next(iter(versions.values()))
        if f"v{primary_ver}" not in r_txt and primary_ver not in r_txt:
            findings.append(
                {
                    "severity": "medium",
                    "kind": "readme_version_drift",
                    "detail": f"README.md non menziona la versione corrente v{primary_ver}.",
                }
            )

    api_doc = root / "docs" / "API_REFERENCE.md"
    if api_doc.is_file() and unique_routes:
        a_txt = api_doc.read_text(encoding="utf-8", errors="replace")
        missing_routes = [
            f"{m} {r}"
            for m, r in unique_routes
            if r not in a_txt and r.split("{")[0].rstrip("/") not in a_txt
        ]
        if missing_routes:
            findings.append(
                {
                    "severity": "medium",
                    "kind": "undocumented_routes",
                    "detail": f"{len(missing_routes)} rotte non documentate in docs/API_REFERENCE.md: {', '.join(missing_routes[:6])}",
                }
            )
        missing_ipc = [c for c in ipc_commands if c not in a_txt]
        if missing_ipc:
            findings.append(
                {
                    "severity": "medium",
                    "kind": "undocumented_ipc",
                    "detail": f"{len(missing_ipc)} comandi IPC non documentati in docs/API_REFERENCE.md: {', '.join(missing_ipc[:6])}",
                }
            )

    return {
        "ok": True,
        "workspace": str(root),
        "versions": versions,
        "route_count": len(unique_routes),
        "duplicate_route_count": duplicate_route_count,
        "ipc_count": len(ipc_commands),
        "drift_count": len(findings),
        "status": "clean" if not findings else "drift_detected",
        "findings": findings,
    }


def run_egm_pipeline(
    call_llm: Callable[[list[dict[str, Any]]], dict[str, Any]],
    *,
    user_request: str,
    workspace_inventory: str = "",
    memory_context: str = "",
    file_excerpts: str = "",
    passes: int = 1,
) -> dict[str, Any]:
    """Execute Elephant (Spec) -> Goldfish (1..2 Stateless Fresh-Eyes Reviews) -> Verified Handoff."""
    t0 = time.perf_counter()
    # 1. Elephant Phase (long-horizon context, spec-only)
    el_t0 = time.perf_counter()
    el_msgs = build_elephant_messages(
        user_request=user_request,
        workspace_inventory=workspace_inventory,
        memory_context=memory_context,
        file_excerpts=file_excerpts,
    )
    el_reply = call_llm(el_msgs)
    spec_md = _strip_think(str(el_reply.get("content") or ""))
    el_ms = round((time.perf_counter() - el_t0) * 1000, 1)

    # 2. Goldfish Phase (ZERO chat history, fresh-eyes critique)
    perspectives: list[Literal["spec_audit", "edge_cases_security"]] = ["spec_audit"]
    if passes >= 2:
        perspectives.append("edge_cases_security")

    reviews: list[dict[str, Any]] = []
    total_prompt_tokens = int(el_reply.get("prompt_tokens") or 0)
    total_completion_tokens = int(el_reply.get("completion_tokens") or 0)
    total_cost = float(el_reply.get("cost_usd") or 0.0)

    for persp in perspectives:
        gf_t0 = time.perf_counter()
        gf_msgs = build_goldfish_messages(spec_md=spec_md, file_excerpts=file_excerpts, perspective=persp)
        gf_reply = call_llm(gf_msgs)
        gf_ms = (time.perf_counter() - gf_t0) * 1000
        total_prompt_tokens += int(gf_reply.get("prompt_tokens") or 0)
        total_completion_tokens += int(gf_reply.get("completion_tokens") or 0)
        total_cost += float(gf_reply.get("cost_usd") or 0.0)
        reviews.append(parse_goldfish_review(str(gf_reply.get("content") or ""), perspective=persp, duration_ms=gf_ms))

    all_fixes: list[str] = []
    all_blind: list[str] = []
    all_edges: list[str] = []
    for rv in reviews:
        all_fixes.extend(rv["concrete_fixes"])
        all_blind.extend(rv["blind_spots"])
        all_edges.extend(rv["missing_edge_cases"])

    handoff_lines = [
        "[EGM · ELEPHANT SPEC VERIFICATA DA GOLDFISH (ZERO-MEMORY REVIEW)]",
        spec_md[:3200],
    ]
    if all_blind or all_edges or all_fixes:
        handoff_lines.append("\n### Rilievi Goldfish da applicare obbligatoriamente nell'implementazione:")
        for b in all_blind[:5]:
            handoff_lines.append(f"- [Blind Spot] {b}")
        for e in all_edges[:5]:
            handoff_lines.append(f"- [Edge Case] {e}")
        for f in all_fixes[:6]:
            handoff_lines.append(f"- [Fix] {f}")
    handoff_block = "\n".join(handoff_lines)

    avg_score = round(sum(r["score"] for r in reviews) / max(1, len(reviews)))
    verdict = "revise" if any(r["verdict"] == "revise" for r in reviews) else "approve"
    return {
        "ok": True,
        "spec_md": spec_md,
        "elephant_ms": el_ms,
        "reviews": reviews,
        "verdict": verdict,
        "score": avg_score,
        "handoff_block": handoff_block,
        "prompt_tokens": total_prompt_tokens,
        "completion_tokens": total_completion_tokens,
        "cost_usd": round(total_cost, 6),
        "duration_ms": round((time.perf_counter() - t0) * 1000, 1),
    }


def mount(router: APIRouter) -> None:
    """Mount EGM Drift Audit & Spec Review route on `/v1/egm/drift` of the single authenticated sidecar."""
    if not _HAS_FASTAPI:
        return

    class EgmDriftReq(BaseModel):
        workspace: str

    @router.post("/v1/egm/drift")
    def egm_drift_audit(req: EgmDriftReq) -> dict[str, Any]:
        ws = Path(req.workspace).expanduser().resolve()
        if not ws.is_dir():
            return {"ok": False, "error": "Cartella workspace non valida.", "findings": []}
        return extract_workspace_code_facts(ws)
