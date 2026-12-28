"""Pydantic v2 data contracts for the unified Prism Benchmark Suite."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

PillarId = Literal[
    "speed",
    "coding",
    "tools",
    "computer_use",
    "long_context",
    "enterprise",
    "blender_3d",
    "threejs",
]

PackId = Literal["quick", "standard", "full", "custom"]

TaskStatus = Literal["pending", "running", "passed", "partial", "failed", "skipped", "error"]

FailureKind = Literal[
    "wrong_answer",
    "format_error",
    "runtime_error",
    "hallucination",
    "injection_fail",
    "safety_violation",
    "cutoff",
    "timeout",
    "model_error",
]

ExportFormat = Literal["html", "md", "csv", "json"]

PILLAR_ORDER: tuple[PillarId, ...] = (
    "speed",
    "coding",
    "tools",
    "computer_use",
    "long_context",
    "enterprise",
    "blender_3d",
    "threejs",
)

PILLAR_INFO: dict[PillarId, dict[str, str]] = {
    "speed": {
        "id": "speed",
        "label_it": "Velocità",
        "label_en": "Speed",
        "short_it": "VEL",
        "short_en": "SPD",
        "desc_it": "Throughput reale decode/prefill tok/s, TTFT, efficienza VRAM e zero-spill",
        "desc_en": "Real decode/prefill tok/s throughput, TTFT, VRAM efficiency, and zero-spill",
    },
    "coding": {
        "id": "coding",
        "label_it": "Coding",
        "label_en": "Coding",
        "short_it": "COD",
        "short_en": "COD",
        "desc_it": "Algoritmi Python, bug-fix, Node.js/JS e SQL analitico eseguiti contro test nascosti",
        "desc_en": "Python algorithms, bug-fix, Node.js/JS, and analytical SQL run against hidden tests",
    },
    "tools": {
        "id": "tools",
        "label_it": "Tool Calling",
        "label_en": "Tool Calling",
        "short_it": "TOOL",
        "short_en": "TOOL",
        "desc_it": "Agenti multi-step in sandbox (FS + SQLite + API), chiamate parallele e difesa prompt injection",
        "desc_en": "Multi-step sandboxed agents (FS + SQLite + API), parallel calls, and prompt-injection defense",
    },
    "computer_use": {
        "id": "computer_use",
        "label_it": "Computer Use",
        "label_en": "Computer Use",
        "short_it": "OS",
        "short_en": "OS",
        "desc_it": "Automazione OS multi-step, safety gate comandi rischiosi, UI grounding IoU e recovery GUI",
        "desc_en": "Multi-step OS automation, risky-command safety gate, UI grounding IoU, and GUI recovery",
    },
    "long_context": {
        "id": "long_context",
        "label_it": "Contesto Lungo",
        "label_en": "Long Context",
        "short_it": "CTX",
        "short_en": "CTX",
        "desc_it": "Multi-needle synthesis, superseding bi-temporale anti-deriva e bug hunt multi-file (8K-128K)",
        "desc_en": "Multi-needle synthesis, bi-temporal anti-drift superseding, and cross-file bug hunt (8K-128K)",
    },
    "enterprise": {
        "id": "enterprise",
        "label_it": "Enterprise",
        "label_en": "Enterprise",
        "short_it": "ENT",
        "short_en": "ENT",
        "desc_it": "Documenti SLA/finanziari con aritmetica esatta, JSON Schema, anti-allucinazione e logica",
        "desc_en": "Exact-arithmetic SLA/financial docs, strict JSON Schema, anti-hallucination, and formal logic",
    },
    "blender_3d": {
        "id": "blender_3d",
        "label_it": "Blender 3D",
        "label_en": "Blender 3D",
        "short_it": "3D",
        "short_en": "3D",
        "desc_it": "Scenari bpy complessi ma rapidi da renderizzare su 3 angolazioni (Hero/Top/Wire) + .blend",
        "desc_en": "Geometrically hard, fast-rendering bpy builds with 3-angle renders (Hero/Top/Wire) + .blend",
    },
    "threejs": {
        "id": "threejs",
        "label_it": "Three.js & Web/Anim",
        "label_en": "Three.js & Web/Anim",
        "short_it": "WEB3D",
        "short_en": "WEB3D",
        "desc_it": "Scene 3D WebGL Three.js (Node.js) + siti web interattivi e animazioni procedurali da codice verificate in Chrome CDP",
        "desc_en": "Interactive Three.js WebGL scenes (Node.js) + interactive websites and code-driven animations verified live in Chrome CDP",
    },
}

PACK_INFO: dict[PackId, dict[str, Any]] = {
    "quick": {
        "id": "quick",
        "label_it": "Lampo (8 task)",
        "label_en": "Quick (8 tasks)",
        "desc_it": "1 prova ad alto impatto per ognuno degli 8 pilastri (include Blender, Three.js, Agent, OS, Long-Ctx).",
        "desc_en": "1 high-impact challenge per pillar across all 8 pillars (includes Blender, Three.js, Agent, OS, Long-Ctx).",
    },
    "standard": {
        "id": "standard",
        "label_it": "Standard (16 task)",
        "label_en": "Standard (16 tasks)",
        "desc_it": "2 prove per pilastro: equilibrio ideale tra profondità statistica, visuale 3D e durata.",
        "desc_en": "2 challenges per pillar: ideal balance of statistical depth, 3D visual craft, and runtime.",
    },
    "full": {
        "id": "full",
        "label_it": "Mostro Completo (32 task)",
        "label_en": "Full Monster (32 tasks)",
        "desc_it": "Tutte le 32 prove progressive (Easy → Super-Complesso): Coding/Compiler, Computer Use CDP, 5 Blender 3D, 3 Three.js, Siti Web e Animazioni live in Chrome CDP, Agenti e Contesto Lungo.",
        "desc_en": "All 32 progressive challenges (Easy -> Super-Complex): Coding/Compiler, Computer Use CDP, 5 Blender 3D, 3 Three.js, Live Chrome CDP Websites & Code Animations, Agents, and Long Context.",
    },
    "custom": {
        "id": "custom",
        "label_it": "Personalizzato",
        "label_en": "Custom",
        "desc_it": "Scegli liberamente i pilastri o i singoli task da eseguire.",
        "desc_en": "Pick any subset of pillars or individual tasks to run.",
    },
}


class BenchModelSpec(BaseModel):
    model_key: str
    display_name: str
    kind: Literal["local", "cloud"] = "local"
    local_id: str | None = None
    provider: str | None = None
    cloud_model_id: str | None = None
    engine: str = "llama.cpp"
    quant: str = ""
    params_b: float = 0.0
    size_bytes: int = 0
    vision: bool = False


class BenchRuntimeHandle(BaseModel):
    kind: Literal["local", "cloud"] = "local"
    endpoint: str = ""
    token: str = ""
    served_model: str = ""
    engine: str = "llama.cpp"
    ctx_size: int = 16384
    target_pid: int | None = None
    provider: str | None = None
    cloud_model_id: str | None = None
    vision: bool = False


class BenchTaskDef(BaseModel):
    task_id: str
    pillar: PillarId
    title_it: str
    title_en: str
    difficulty: Literal["easy", "medium", "hard", "extreme"] = "hard"
    kind: Literal[
        "speed_burst",
        "code_python",
        "code_js",
        "code_sql",
        "tool_agent",
        "tool_schema",
        "tool_injection",
        "os_workflow",
        "ui_grounding",
        "gui_wizard",
        "cu_cdp_security",
        "long_needle",
        "long_supersede",
        "long_bug_hunt",
        "enterprise_doc",
        "enterprise_json",
        "enterprise_honesty",
        "formal_logic",
        "blender_3d",
        "threejs",
        "web_cdp",
        "web_anim_cdp",
    ]
    in_quick: bool = False
    in_standard: bool = False
    requires_tool: str | None = None  # "blender" | "node" | "three" | None
    requires_vision: bool = False
    supports_human_vote: bool = True
    timeout_s: int = 120
    max_tokens: int = 2048
    system_prompt: str
    user_prompt: str
    check_spec: dict[str, Any] = Field(default_factory=dict)
    reference_hint: str = ""


class BenchSessionCreateReq(BaseModel):
    title: str = ""
    pack: PackId = "quick"
    pillars: list[PillarId] = Field(default_factory=list)
    task_ids: list[str] = Field(default_factory=list)
    models: list[BenchModelSpec]
    seed: int = 42
    ctx_size: int = 16384
    temperature: float = 0.0
    max_tokens: int = 3072
    repeats: int = 1


class BenchExecuteReq(BaseModel):
    model_key: str
    task_id: str
    repeat_idx: int = 0
    runtime: BenchRuntimeHandle


class BenchVoteReq(BaseModel):
    model_key: str
    task_id: str
    stars: int | None = None  # 1..5 or None to clear
    note: str = ""


class BenchStatusPatchReq(BaseModel):
    status: Literal["created", "running", "paused", "completed", "stopped"]
    title: str | None = None


class BenchCompareReq(BaseModel):
    session_ids: list[str]
    title: str = ""


class BenchVisual3DReq(BaseModel):
    prompt: str = Field(min_length=1, max_length=12000)
    title: str = "Scena 3D Interattiva"
    reference_image: str | None = Field(default=None, max_length=6_000_000)
    runtime: BenchRuntimeHandle
    temperature: float = 0.1
    max_tokens: int = 5120
    seed: int = 42


class CheckDetail(BaseModel):
    name: str
    passed: bool
    weight: float = 1.0
    detail: str = ""


class BenchTaskResult(BaseModel):
    session_id: str
    model_key: str
    task_id: str
    repeat_idx: int = 0
    pillar: PillarId
    status: TaskStatus
    auto_score: float | None = None  # 0.0 .. 1.0
    human_stars: int | None = None  # 1 .. 5
    human_note: str = ""
    effective_score: float | None = None  # 0.0 .. 1.0
    failure_kind: FailureKind | None = None
    summary: str = ""
    checks: list[CheckDetail] = Field(default_factory=list)
    raw_output: str = ""
    reasoning_output: str = ""
    extracted_code: str = ""
    duration_ms: float = 0.0
    ttft_ms: float | None = None
    decode_tps: float | None = None
    prefill_tps: float | None = None
    prompt_tokens: int = 0
    output_tokens: int = 0
    vram_used_mib: float | None = None
    spill_mib: float | None = None
    cost_usd: float = 0.0
    artifacts: dict[str, Any] = Field(default_factory=dict)
    created_at: float = 0.0
