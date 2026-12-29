"""Unified FastAPI router mounting all Prism Core subsystems onto the authenticated local sidecar."""

from __future__ import annotations

import asyncio
import zipfile
from pathlib import Path
from typing import Any, Callable, Literal

import httpx
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from . import background, blender_headless, cad3d, changes, computer_use, permissions, sculta_engine, studio3d, web
from .agent import AgentOrchestrator, AgentRunResponse
from .agent_runs import RunStore
from .autotune import (
    AutoTuneCandidate,
    AutoTuneStore,
    AutoTuneTrial,
    DraftCandidate,
    measure_autotune_trial,
    plan_autotune_candidates,
)
from .bench_suite import (
    BenchCompareReq,
    BenchExecuteReq,
    BenchSessionCreateReq,
    BenchSuiteService,
    BenchVoteReq,
)
from .bench_suite.models import BenchStatusPatchReq, BenchVisual3DReq, ExportFormat
from .benchmark import BenchmarkStore, MeasuredBenchmark, build_hardware_recommendations
from .catalog import CatalogService, detect_qwen4_fast
from .cloud import CloudProviderId, CloudVault, SecretError
from .downloads import DownloadManager, VisionFile, plan_download
from .fit import analyze_fit, parse_params_b, parse_quant
from .gateway import SmartVramGateway
from .hardware import HardwareService
from .mcp_client import McpHub, parse_source
from .paths import core_db_path, default_models_dir
from .runtime_updates import check_runtime_updates
from .workspace_skills import discover_workspace_skills, import_github_skills
from .tools import ApprovalManager, Decision, classify_tool, execute_workspace_tool, get_openai_tool_schemas


class FitRequest(BaseModel):
    name: str
    quant: str | None = None
    size_bytes: int | None = None
    ctx_size: int = 16384
    kv_quant: str = "q8_0"
    vision: bool = False


class DownloadPlanReq(BaseModel):
    target_dir: str | None = None
    size_bytes: int
    reserve_gb: float = 15.0


class DownloadStartReq(BaseModel):
    repo: str
    filename: str
    url: str
    size_bytes: int
    quant: str = "Q4_K_M"
    sha256: str | None = None
    vision: VisionFile | None = None
    target_dir: str | None = None
    reserve_gb: float | None = None


class DownloadActionReq(BaseModel):
    action: Literal["pause", "resume", "cancel", "retry", "delete"]


class GatewayPlanReq(BaseModel):
    model_key: str
    requested_ctx: int = 32768
    max_model_ctx: int = 131072
    size_bytes: int | None = None
    runtime_fits: bool = True  # Prism always launches llama-server with `--fit on` here


class GatewayRecordReq(BaseModel):
    model_key: str
    ctx_size: int
    vram_delta_mib: float
    target_pid: int | None = None
    measured_tps: float | None = None
    size_bytes: int | None = None


class GatewaySpillReq(BaseModel):
    model_key: str
    ctx_size: int
    target_pid: int | None = None


class WebConsentReq(BaseModel):
    allowed: bool


class ToolRunReq(BaseModel):
    session_id: str = "default"
    workspace: str
    tool: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    approved: bool = False


class BlenderExecReq(BaseModel):
    session_id: str = "default"
    workspace: str | None = None
    code: str
    render_preview: bool = True
    reset_scene: bool = False


class ScultaEvalReq(BaseModel):
    code: str
    session_id: str = "default"
    workspace: str = ""
    view: Literal["quad", "iso", "front", "back", "left", "right", "top"] = "quad"
    size: int = 768
    profile: Literal["general", "mechanical", "print"] = "general"
    strict: bool = True
    unit: str = "m"


class ScultaOpenReq(BaseModel):
    session_id: str = "default"
    workspace: str = ""
    reveal: bool = False


class SkillsWorkspaceReq(BaseModel):
    workspace: str
    query: str = ""

class SkillsImportReq(BaseModel):
    workspace: str
    url: str


class CloudKeyReq(BaseModel):
    provider: CloudProviderId
    api_key: str


class CloudCustomModelReq(BaseModel):
    provider: CloudProviderId
    model_id: str
    label: str = ""
    vision: bool = True
    tool_use: bool = True


class CloudChatReq(BaseModel):
    provider: CloudProviderId
    model_id: str
    messages: list[dict[str, Any]]
    tools: list[dict[str, Any]] | None = None
    temperature: float = 0.2
    max_tokens: int = 2048


class AgentTurnReq(BaseModel):
    session_id: str = "default"
    project_key: str = "default"
    messages: list[dict[str, Any]] = Field(default_factory=list)  # none to go on with `continue_run` as it was
    workspace: str | None = None
    model_spec: dict[str, Any]
    enable_tools: bool = True
    include_blender: bool = False
    include_computer_use: bool = False
    visual_review: bool = False
    vision_capable: bool = False
    trust_session: bool = False
    progress_id: str | None = Field(default=None, pattern=r"^[a-f0-9-]{36}$")
    continue_run: str | None = None
    decision: Decision | None = None
    comment: str = ""
    plan: bool = False  # look at everything, change nothing, answer with a plan
    follows: str | None = None  # the run whose answer comes before this message
    newer: int = Field(default=1, ge=1)  # how many of the messages were said since that answer
    needs_vision: bool = False


class AgentMessageReq(BaseModel):
    text: str = Field(min_length=1, max_length=200_000)


class AgentUndoReq(BaseModel):
    session_id: str
    back: bool = False


class AgentResumeReq(BaseModel):
    run_id: str
    decision: Decision
    comment: str = ""


class HardwareRecommendReq(BaseModel):
    ctx_size: int = 32768
    models_dir: str = ""
    force_scan: bool = True


class BenchmarkRecordReq(BaseModel):
    model_id: str
    model_name: str
    measured_tps: float
    ttft_ms: float | None = None
    prefill_tps: float | None = None
    prompt_tokens: int = 0
    output_tokens: int = 0
    ctx_size: int = 16384
    vram_used_mib: float | None = None
    spill_mib: float | None = None
    engine: str = "llama.cpp"
    source: str = "chat"


class BenchmarkRunReq(BaseModel):
    endpoint: str
    token: str = ""
    served_model: str
    model_id: str
    model_name: str
    ctx_size: int = 16384
    engine: str = "llama.cpp"
    target_pid: int | None = None
    max_tokens: int = 64


class AutoTunePlanReq(BaseModel):
    model_id: str
    model_name: str
    engine: str = "llama.cpp"
    size_bytes: int | None = None
    layers: int | None = None
    max_context: int | None = None
    draft_candidates: list[DraftCandidate] = Field(default_factory=list)
    preferred_draft_id: str | None = None


class AutoTuneMeasureReq(BaseModel):
    endpoint: str
    token: str = ""
    served_model: str
    candidate: AutoTuneCandidate
    actual_ctx: int | None = None
    target_pid: int | None = None
    max_tokens: int = 56


class AutoTuneCommitReq(BaseModel):
    model_id: str
    model_name: str
    engine: str = "llama.cpp"
    trials: list[AutoTuneTrial]
    gpu_name: str = ""


class BenchExportSaveReq(BaseModel):
    fmt: ExportFormat = "html"
    path: str | None = None


class BenchSaveTextReq(BaseModel):
    filename: str
    content: str
    path: str | None = None


class BenchOpenFileReq(BaseModel):
    path: str
    reveal: bool = False


class McpAddReq(BaseModel):
    name: str = Field(default="", max_length=40)
    source: str = Field(max_length=50_000)
    secrets: str = Field(default="", max_length=20_000)


class McpChangeReq(BaseModel):
    enabled: bool | None = None
    ask: bool | None = None


class PrismCoreServices:
    def __init__(self, *, db_path: Path | None = None, memory_pool: Any = None) -> None:
        self.db_path = db_path or core_db_path()
        self.hardware = HardwareService()
        self.catalog = CatalogService(self.hardware)
        self.downloads = DownloadManager(db_path=self.db_path)
        self.gateway = SmartVramGateway(self.hardware, db_path=self.db_path)
        self.benchmarks = BenchmarkStore(db_path=self.db_path)
        self.autotune = AutoTuneStore(db_path=self.db_path)
        self.approvals = ApprovalManager()
        self.cloud = CloudVault()
        self.runs = RunStore(self.db_path)
        self.mcp = McpHub(self.db_path.parent / "mcp_servers.json")
        self.agent = AgentOrchestrator(approvals=self.approvals, cloud_vault=self.cloud, memory_pool=memory_pool, mcp=self.mcp, runs=self.runs)
        self.bench_suite = BenchSuiteService(
            db_path=self.db_path,
            hardware=self.hardware,
            cloud_vault=self.cloud,
            speed_benchmarks=self.benchmarks,
        )

    def shutdown(self) -> None:
        background.stop_all()
        self.mcp.close()
        self.runs.close()
        self.downloads.close()
        self.gateway.close()
        self.benchmarks.close()
        self.autotune.close()
        self.bench_suite.close()


def attach_core_routes(app: FastAPI, verify_auth: Any, memory_pool: Any, *, db_path: Path | None = None) -> PrismCoreServices:
    core_db = db_path.parent / "prism_core.sqlite3" if (db_path and str(db_path) != ":memory:") else None
    services = PrismCoreServices(db_path=core_db, memory_pool=memory_pool)
    app.state.prism_core = services
    router = APIRouter(dependencies=[Depends(verify_auth)])

    # --- 1. Hardware & Live Telemetry ---
    @router.get("/v1/hardware/profile")
    def hardware_profile(force: bool = False) -> dict[str, Any]:
        return services.hardware.detect(force=force).model_dump()

    @router.get("/v1/hardware/live")
    def hardware_live(models_dir: str = "", include_spill: bool = False, target_pid: int | None = None) -> dict[str, Any]:
        mdir = Path(models_dir) if models_dir else default_models_dir()
        return services.hardware.live(models_dir=mdir, include_spill=include_spill, target_pid=target_pid).model_dump()

    @router.post("/v1/hardware/recommend")
    def hardware_recommend(req: HardwareRecommendReq) -> dict[str, Any]:
        mdir = Path(req.models_dir) if req.models_dir else None
        return build_hardware_recommendations(
            services.hardware,
            services.catalog,
            services.benchmarks,
            ctx_size=req.ctx_size,
            models_dir=mdir,
            force_scan=req.force_scan,
        ).model_dump()

    # --- 1b. Real Measured Benchmarks ---
    @router.get("/v1/benchmarks/measured")
    def benchmarks_measured() -> dict[str, Any]:
        return {"benchmarks": [b.model_dump() for b in services.benchmarks.list_all()]}

    @router.post("/v1/benchmarks/record")
    def benchmarks_record(req: BenchmarkRecordReq) -> dict[str, Any]:
        saved = services.benchmarks.record(MeasuredBenchmark(**req.model_dump()))
        return saved.model_dump()

    @router.post("/v1/benchmarks/run")
    def benchmarks_run(req: BenchmarkRunReq) -> dict[str, Any]:
        try:
            saved = services.benchmarks.run_live_benchmark(
                endpoint=req.endpoint,
                token=req.token,
                served_model=req.served_model,
                model_id=req.model_id,
                model_name=req.model_name,
                ctx_size=req.ctx_size,
                engine=req.engine,
                target_pid=req.target_pid,
                max_tokens=req.max_tokens,
                hardware=services.hardware,
            )
            return saved.model_dump()
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # --- 1c. Model Auto-Tune (Measure Real Configs & Persist Winning Launch Profile) ---
    @router.get("/v1/autotune/profiles")
    def autotune_profiles() -> dict[str, Any]:
        return {"profiles": [p.model_dump() for p in services.autotune.list_all()]}

    @router.get("/v1/autotune/profile")
    def autotune_profile(model_id: str = "", model_key: str = "", model_name: str = "") -> dict[str, Any]:
        prof = services.autotune.lookup(model_id=model_id, model_key=model_key, model_name=model_name)
        return {"profile": prof.model_dump() if prof else None}

    @router.delete("/v1/autotune/profile")
    def autotune_delete_profile(model_id: str = "", model_key: str = "", model_name: str = "") -> dict[str, Any]:
        deleted = services.autotune.delete(model_id=model_id, model_key=model_key, model_name=model_name)
        return {"ok": True, "deleted": deleted}

    @router.post("/v1/autotune/plan")
    def autotune_plan(req: AutoTunePlanReq) -> dict[str, Any]:
        return plan_autotune_candidates(
            hardware=services.hardware,
            model_id=req.model_id,
            model_name=req.model_name,
            engine=req.engine,
            size_bytes=req.size_bytes,
            layers=req.layers,
            max_context=req.max_context,
            draft_candidates=req.draft_candidates,
            preferred_draft_id=req.preferred_draft_id,
        ).model_dump()

    @router.post("/v1/autotune/measure")
    def autotune_measure(req: AutoTuneMeasureReq) -> dict[str, Any]:
        try:
            trial = measure_autotune_trial(
                endpoint=req.endpoint,
                token=req.token,
                served_model=req.served_model,
                candidate=req.candidate,
                actual_ctx=req.actual_ctx,
                target_pid=req.target_pid,
                max_tokens=req.max_tokens,
                hardware=services.hardware,
            )
            return trial.model_dump()
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/v1/autotune/commit")
    def autotune_commit(req: AutoTuneCommitReq) -> dict[str, Any]:
        try:
            gpu_name = req.gpu_name.strip() or (services.hardware.detect().budget.primary_gpu_name or "")
            saved = services.autotune.commit_trials(
                model_id=req.model_id,
                model_name=req.model_name,
                engine=req.engine,
                trials=req.trials,
                gpu_name=gpu_name,
                benchmarks=services.benchmarks,
            )
            return saved.model_dump()
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # --- 2. Fit Engine & Live Hugging Face Model Explorer ---
    @router.post("/v1/models/fit")
    def models_fit(req: FitRequest) -> dict[str, Any]:
        budget = services.hardware.detect().budget
        p_b, act_b = parse_params_b(req.name)
        q = req.quant or parse_quant(req.name)
        res = analyze_fit(
            budget=budget,
            params_b=p_b,
            active_params_b=act_b,
            quant=q,
            size_bytes=req.size_bytes,
            ctx_size=req.ctx_size,
            kv_quant=req.kv_quant,
            vision_mmproj_gb=0.65 if req.vision else 0.0,
        )
        return res.model_dump()

    @router.get("/v1/models/search")
    def models_search(
        query: str = "",
        scope: Literal["all", "installed", "local", "hf"] = "all",
        task: str = "all",
        alignment: Literal["all", "standard", "uncensored"] = "all",
        ctx_size: int = 16384,
        live_hf: bool = True,
        models_dir: str = "",
    ) -> dict[str, Any]:
        mdir = Path(models_dir) if models_dir else None
        res = services.catalog.search(
            query=query,
            scope=scope,
            task=task,
            alignment=alignment,
            ctx_size=ctx_size,
            live_hf=live_hf,
            models_dir=mdir,
        )
        bmap = services.benchmarks.lookup_map()
        tmap = services.autotune.lookup_map()
        for item in res.get("models", []):
            inst_stem = Path(str(item.get("installed_path") or "")).stem.lower() if item.get("installed_path") else ""
            is_q4 = str(item.get("backend_hint") or "") == "qwen4_fast"
            meas = (
                bmap.get(str(item.get("id") or "").lower())
                or bmap.get(str(item.get("name") or "").lower())
                or (bmap.get(inst_stem) if inst_stem else None)
                or (bmap.get("qwen4_fast") if is_q4 else None)
            )
            tuned = (
                tmap.get(str(item.get("id") or "").replace("\\", "/").lower())
                or tmap.get(str(item.get("name") or "").replace("\\", "/").lower())
                or (tmap.get(inst_stem) if inst_stem else None)
                or (tmap.get("qwen4_fast") if is_q4 else None)
            )
            item["measured_tps"] = meas.measured_tps if meas else None
            item["measured_ttft_ms"] = meas.ttft_ms if meas else None
            item["measured_source"] = meas.source if meas else None
            item["measured_at"] = meas.measured_at if meas else None
            item["measured_engine"] = meas.engine if meas else None
            item["autotune_profile"] = tuned.model_dump() if tuned else None
        return res

    @router.get("/v1/models/files")
    def models_files(repo: str, ctx_size: int = 16384) -> dict[str, Any]:
        try:
            files = services.catalog.inspect_repo_files(repo, ctx_size=ctx_size)
            return {"repo": repo, "files": [f.model_dump() for f in files]}
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/v1/models/qwen4_fast")
    def models_qwen4_fast(models_dir: str = "") -> dict[str, Any]:
        found = detect_qwen4_fast(Path(models_dir) if models_dir else None)
        if found is None:
            return {"available": False}
        return {"available": True, "paths": {k: str(v) for k, v in found.items()}}

    @router.get("/v1/runtimes/updates")
    async def runtimes_updates(force: bool = False) -> dict[str, Any]:
        res = await run_in_threadpool(check_runtime_updates, force=force)
        return res.model_dump()

    # --- 3. Safe Download Manager with Disk-Safety Gate ---
    @router.get("/v1/downloads")
    def downloads_list() -> dict[str, Any]:
        return {
            "downloads": [d.model_dump() for d in services.downloads.list_downloads()],
            "models_dir": str(services.downloads.models_dir),
            "reserve_gb": services.downloads.reserve_gb,
        }

    @router.post("/v1/downloads/plan")
    def downloads_plan(req: DownloadPlanReq) -> dict[str, Any]:
        dest = req.target_dir or str(services.downloads.models_dir)
        return plan_download(dest, req.size_bytes, reserve_gb=req.reserve_gb).model_dump()

    @router.post("/v1/downloads")
    def downloads_start(req: DownloadStartReq) -> dict[str, Any]:
        started, plan = services.downloads.enqueue_model(
            repo=req.repo,
            filename=req.filename,
            url=req.url,
            size_bytes=req.size_bytes,
            quant=req.quant,
            sha256=req.sha256,
            vision=req.vision,
            target_dir=req.target_dir,
            reserve_gb=req.reserve_gb,
        )
        if not started:
            raise HTTPException(status_code=400, detail=plan.reason)
        return {"download": started[0].model_dump(), "downloads": [r.model_dump() for r in started], "plan": plan.model_dump()}

    @router.post("/v1/downloads/{download_id}/action")
    def downloads_action(download_id: str, req: DownloadActionReq) -> dict[str, Any]:
        rec = services.downloads.action(download_id, req.action)
        return {"ok": True, "download": rec.model_dump() if rec else None}

    # --- 4. Smart VRAM Gateway (VRAM(ctx) Learning + spill_probe) ---
    @router.get("/v1/gateway/profiles")
    def gateway_profiles() -> dict[str, Any]:
        return {"profiles": [p.model_dump() for p in services.gateway.list_profiles()]}

    @router.post("/v1/gateway/plan")
    def gateway_plan(req: GatewayPlanReq) -> dict[str, Any]:
        return services.gateway.plan_context(
            req.model_key,
            requested_ctx=req.requested_ctx,
            max_model_ctx=req.max_model_ctx,
            size_bytes=req.size_bytes,
            runtime_fits=req.runtime_fits,
        ).model_dump()

    @router.post("/v1/gateway/record")
    def gateway_record(req: GatewayRecordReq) -> dict[str, Any]:
        return services.gateway.record_load(
            req.model_key,
            ctx_size=req.ctx_size,
            vram_delta_mib=req.vram_delta_mib,
            target_pid=req.target_pid,
            measured_tps=req.measured_tps,
            size_bytes=req.size_bytes,
        )

    @router.post("/v1/gateway/spill")
    def gateway_spill(req: GatewaySpillReq) -> dict[str, Any]:
        return services.gateway.check_spill(
            req.model_key,
            ctx_size=req.ctx_size,
            target_pid=req.target_pid,
        ).model_dump()

    # --- 5. Agentic Tools & Approval Gate ---
    @router.get("/v1/tools/schemas")
    def tools_schemas(include_blender: bool = False, include_computer_use: bool = False) -> dict[str, Any]:
        return {
            "tools": get_openai_tool_schemas(
                include_blender=include_blender,
                include_computer_use=include_computer_use,
            )
        }

    @router.get("/v1/tools/web")
    def web_consent() -> dict[str, bool]:
        return {"allowed": web.allowed()}

    @router.post("/v1/tools/web")
    def web_change(req: WebConsentReq) -> dict[str, bool]:
        web.allow(req.allowed)
        return web_consent()

    @router.get("/v1/tools/permissions")
    def permissions_given() -> dict[str, Any]:
        return {"permissions": permissions.listing()}

    @router.delete("/v1/tools/permissions/{rule_id}")
    def permissions_take_back(rule_id: str) -> dict[str, Any]:
        return {"permissions": permissions.remove(rule_id)}

    @router.post("/v1/tools/execute")
    def tools_execute(req: ToolRunReq) -> dict[str, Any]:
        ws = Path(req.workspace)
        if not ws.is_dir():
            raise HTTPException(status_code=400, detail="Cartella workspace non valida.")
        cls = classify_tool(
            req.tool,
            req.arguments,
            workspace=ws,
            created_in_session=services.approvals.created_for(req.session_id),
            commands=services.approvals.commands_for(req.session_id),
            trust_session=req.approved or services.approvals.is_trusted(req.session_id),
        )
        if cls.requires_approval and not req.approved:
            pending = services.approvals.create_request(
                session_id=req.session_id,
                tool=req.tool,
                arguments=req.arguments,
                classification=cls,
                workspace=ws,
            )
            return {"status": "approval_required", "approval": pending.model_dump()}
        res = execute_workspace_tool(req.tool, req.arguments, workspace=ws, approvals=services.approvals, session_id=req.session_id, outside_ok=True)
        return {"status": "executed", "result": res.model_dump()}

    # --- 6. Agentic Multi-Step Turn + Approval Resume ---
    async def run_agent(request: Request, run_id: str | None, work: Callable[[], AgentRunResponse]) -> dict[str, Any]:
        """Stop the agent if the app gives up waiting: it must not keep changing files with nobody watching."""
        task = asyncio.ensure_future(run_in_threadpool(work))
        while not (await asyncio.wait({task}, timeout=1.0))[0]:
            if run_id and await request.is_disconnected():
                services.agent.cancel(run_id, closed=True)
        return task.result().model_dump()

    @router.post("/v1/agent/turn")
    async def agent_turn(req: AgentTurnReq, request: Request) -> dict[str, Any]:
        return await run_agent(request, req.progress_id, lambda: services.agent.start_turn(
            session_id=req.session_id,
            project_key=req.project_key,
            messages=req.messages,
            workspace=req.workspace,
            model_spec=req.model_spec,
            enable_tools=req.enable_tools,
            include_blender=req.include_blender,
            include_computer_use=req.include_computer_use,
            visual_review=req.visual_review,
            vision_capable=req.vision_capable,
            trust_session=req.trust_session,
            progress_id=req.progress_id,
            continue_run=req.continue_run,
            decision=req.decision,
            comment=req.comment,
            plan=req.plan,
            follows=req.follows,
            newer=req.newer,
            needs_vision=req.needs_vision,
        ))

    @router.post("/v1/agent/message/{progress_id}")
    def agent_message(progress_id: str, req: AgentMessageReq) -> dict[str, bool]:
        return {"delivered": services.agent.say(progress_id, req.text)}

    @router.get("/v1/agent/unfinished")
    def agent_unfinished(session_id: str | None = None) -> dict[str, Any]:
        return {"runs": services.agent.unfinished(session_id)}

    @router.delete("/v1/agent/unfinished")
    def agent_discard(session_id: str, forget: bool = False) -> dict[str, Any]:
        """Throw away the unfinished work of a chat; with `forget` everything about it, because the chat is gone."""
        (services.agent.forget_session if forget else services.agent.discard_session)(session_id)
        return agent_unfinished(session_id)

    @router.get("/v1/agent/progress/{progress_id}")
    def agent_progress(progress_id: str, since: int | None = None) -> dict[str, Any] | None:
        return services.agent.progress(progress_id, since)

    @router.post("/v1/agent/cancel/{progress_id}")
    def agent_cancel(progress_id: str) -> dict[str, bool]:
        return {"cancelled": services.agent.cancel(progress_id)}

    @router.get("/v1/agent/changes/{change_id}")
    def agent_changes(change_id: str, session_id: str) -> dict[str, Any]:
        try:
            return changes.listing(session_id, change_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="Le modifiche di questa risposta non sono più conservate.") from None

    @router.post("/v1/agent/changes/{change_id}")
    def agent_undo(change_id: str, req: AgentUndoReq) -> dict[str, Any]:
        try:
            return changes.undo(req.session_id, change_id, back=req.back)
        except KeyError:
            raise HTTPException(status_code=404, detail="Le modifiche di questa risposta non sono più conservate.") from None

    @router.get("/v1/agent/background")
    def agent_background(session_id: str) -> dict[str, Any]:
        return {"tasks": background.running(session_id)}

    @router.delete("/v1/agent/background/{task_id}")
    def agent_background_stop(task_id: str, session_id: str) -> dict[str, bool]:
        return {"stopped": background.stop(session_id, task_id)}

    @router.post("/v1/agent/resume")
    async def agent_resume(req: AgentResumeReq, request: Request) -> dict[str, Any]:
        return await run_agent(request, req.run_id, lambda: services.agent.resume_turn(
            run_id=req.run_id,
            decision=req.decision,
            comment=req.comment,
        ))

    # --- 6b. External tools (MCP) ---
    @router.get("/v1/mcp/servers")
    def mcp_servers(connect: bool = False) -> dict[str, Any]:
        if connect:
            services.mcp.connect()
        return {"servers": services.mcp.status()}

    @router.post("/v1/mcp/servers")
    def mcp_add(req: McpAddReq) -> dict[str, Any]:
        try:
            services.mcp.add(parse_source(req.name, req.source, req.secrets))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return mcp_servers(connect=True)

    @router.post("/v1/mcp/servers/{name}")
    def mcp_change(name: str, req: McpChangeReq) -> dict[str, Any]:
        try:
            services.mcp.change(name, enabled=req.enabled, ask=req.ask)
        except KeyError:
            raise HTTPException(status_code=404, detail="Server non trovato.") from None
        return mcp_servers(connect=True)

    @router.delete("/v1/mcp/servers/{name}")
    def mcp_remove(name: str) -> dict[str, Any]:
        services.mcp.remove(name)
        return mcp_servers()

    # --- 7. Headless Blender Engine (`Scene.blend`, `wir_*`, Preview PNG) ---
    @router.get("/v1/blender/status")
    def blender_status(session_id: str = "default", workspace: str = "") -> dict[str, Any]:
        ws = Path(workspace) if workspace else None
        return blender_headless.get_status(session_id=session_id, workspace=ws).model_dump()

    @router.get("/v1/blender/scene_info")
    def blender_info(session_id: str = "default", workspace: str = "") -> dict[str, Any]:
        ws = Path(workspace) if workspace else None
        return blender_headless.scene_info(session_id=session_id, workspace=ws).model_dump()

    @router.post("/v1/blender/execute")
    def blender_exec(req: BlenderExecReq) -> dict[str, Any]:
        ws = Path(req.workspace) if req.workspace else None
        return blender_headless.execute_scene(
            req.code,
            session_id=req.session_id,
            workspace=ws,
            render_preview=req.render_preview,
            reset_scene=req.reset_scene,
        ).model_dump()

    @router.post("/v1/blender/open")
    def blender_open(session_id: str = "default", workspace: str = "") -> dict[str, Any]:
        ws = Path(workspace) if workspace else None
        return blender_headless.open_scene_in_blender(session_id=session_id, workspace=ws)

    # --- 7b. Pure-Rust Sculta 3D Engine (Sculta-Pipe -> GLB + 4-view Studio PNG + Lint) ---
    @router.get("/v1/sculta/status")
    def sculta_status(session_id: str = "default", workspace: str = "") -> dict[str, Any]:
        ws = Path(workspace) if workspace else None
        return sculta_engine.get_status(session_id=session_id, workspace=ws).model_dump()

    @router.get("/v1/sculta/spec")
    def sculta_spec(topic: str = "") -> dict[str, Any]:
        return sculta_engine.get_spec(topic=topic)

    @router.post("/v1/sculta/eval")
    def sculta_eval(req: ScultaEvalReq) -> dict[str, Any]:
        ws = Path(req.workspace) if req.workspace else None
        return sculta_engine.eval_scene(
            req.code,
            session_id=req.session_id,
            workspace=ws,
            view=req.view,
            size=req.size,
            profile=req.profile,
            strict=req.strict,
            unit=req.unit,
        ).model_dump()

    @router.post("/v1/sculta/open")
    def sculta_open(req: ScultaOpenReq) -> dict[str, Any]:
        ws = Path(req.workspace) if req.workspace else None
        return sculta_engine.open_output(session_id=req.session_id, workspace=ws, reveal=req.reveal)

    # --- 8. Workspace skills ---
    @router.post("/v1/skills/workspace")
    def skills_workspace(req: SkillsWorkspaceReq) -> dict[str, Any]:
        return discover_workspace_skills(Path(req.workspace), req.query)

    @router.post("/v1/skills/import")
    def skills_import(req: SkillsImportReq) -> dict[str, Any]:
        try:
            return import_github_skills(Path(req.workspace), req.url)
        except (ValueError, OSError, httpx.HTTPError, zipfile.BadZipFile) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # --- 9. Cloud Models with Windows DPAPI Key Vault ---
    @router.get("/v1/cloud/status")
    def cloud_status() -> dict[str, Any]:
        return services.cloud.status()

    @router.post("/v1/cloud/key")
    def cloud_save_key(req: CloudKeyReq) -> dict[str, Any]:
        try:
            return services.cloud.save_key(req.provider, req.api_key)
        except SecretError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.delete("/v1/cloud/key/{provider}")
    def cloud_delete_key(provider: CloudProviderId) -> dict[str, Any]:
        services.cloud.delete_key(provider)
        return {"ok": True, "provider": provider}

    @router.post("/v1/cloud/test/{provider}")
    def cloud_test_key(provider: CloudProviderId) -> dict[str, Any]:
        return services.cloud.test_key(provider)

    @router.post("/v1/cloud/models/custom")
    def cloud_add_custom_model(req: CloudCustomModelReq) -> dict[str, Any]:
        try:
            return services.cloud.add_custom_model(
                req.provider,
                req.model_id,
                label=req.label,
                vision=req.vision,
                tool_use=req.tool_use,
            )
        except SecretError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.delete("/v1/cloud/models/custom/{provider}/{model_id:path}")
    def cloud_delete_custom_model(provider: CloudProviderId, model_id: str) -> dict[str, Any]:
        try:
            removed = services.cloud.delete_custom_model(provider, model_id)
            return {"ok": True, "removed": removed, "provider": provider, "model_id": model_id}
        except SecretError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/v1/cloud/chat")
    def cloud_chat(req: CloudChatReq) -> dict[str, Any]:
        try:
            return services.cloud.chat_completion(
                provider=req.provider,
                model_id=req.model_id,
                messages=req.messages,
                tools=req.tools,
                temperature=req.temperature,
                max_tokens=req.max_tokens,
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # --- 10. Unified Monster Benchmark Suite (Arena + Speed + Agents + OS + Long-Ctx + 3D + Three.js) ---
    @router.get("/v1/bench/overview")
    def bench_overview(seed: int = 42, ctx_size: int = 16384) -> dict[str, Any]:
        return services.bench_suite.overview(seed=seed, ctx_size=ctx_size)

    @router.get("/v1/bench/sessions")
    def bench_list_sessions(include_comparisons: bool = False) -> dict[str, Any]:
        return {"sessions": services.bench_suite.list_sessions(include_comparisons=include_comparisons)}

    @router.get("/v1/bench/global")
    def bench_global_report(profile: str = "auto") -> dict[str, Any]:
        rep = services.bench_suite.get_global_report(profile=profile)
        return {"report": rep}

    @router.post("/v1/bench/sessions")
    def bench_create_session(req: BenchSessionCreateReq) -> dict[str, Any]:
        try:
            return services.bench_suite.create_session(req)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/v1/bench/sessions/{session_id}")
    def bench_get_session(session_id: str) -> dict[str, Any]:
        try:
            return services.bench_suite.get_report(session_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/v1/bench/sessions/{session_id}/execute")
    def bench_execute_task(session_id: str, req: BenchExecuteReq) -> dict[str, Any]:
        try:
            return services.bench_suite.execute_single(session_id, req)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/v1/bench/sessions/{session_id}/vote")
    def bench_vote(session_id: str, req: BenchVoteReq) -> dict[str, Any]:
        try:
            return services.bench_suite.vote(session_id, req)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/v1/bench/sessions/{session_id}/status")
    def bench_patch_status(session_id: str, req: BenchStatusPatchReq) -> dict[str, Any]:
        try:
            return services.bench_suite.patch_session(session_id, status=req.status, title=req.title)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.delete("/v1/bench/sessions/{session_id}")
    def bench_delete_session(session_id: str) -> dict[str, Any]:
        return services.bench_suite.delete_session(session_id)

    @router.post("/v1/bench/compare")
    def bench_compare(req: BenchCompareReq) -> dict[str, Any]:
        try:
            return services.bench_suite.compare_sessions(req)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/v1/bench/sessions/{session_id}/duel")
    def bench_duel(session_id: str, model_a: str, model_b: str) -> dict[str, Any]:
        try:
            return services.bench_suite.duel(session_id, model_a, model_b)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/v1/bench/sessions/{session_id}/quants")
    def bench_quants(session_id: str, reference: str = "") -> dict[str, Any]:
        try:
            return services.bench_suite.quant_analysis(session_id, reference_key=reference or None)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/v1/bench/sessions/{session_id}/artifact")
    def bench_artifact(session_id: str, model_key: str, task_id: str) -> dict[str, Any]:
        try:
            return services.bench_suite.get_artifact_payload(session_id, model_key, task_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/v1/bench/sessions/{session_id}/open_blender")
    def bench_open_blender(session_id: str, model_key: str, task_id: str) -> dict[str, Any]:
        try:
            return services.bench_suite.open_blender_artifact(session_id, model_key, task_id)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/v1/bench/sessions/{session_id}/export")
    def bench_export(session_id: str, fmt: ExportFormat = "html") -> dict[str, Any]:
        try:
            return services.bench_suite.export(session_id, fmt)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/v1/bench/sessions/{session_id}/export_save")
    def bench_export_save(session_id: str, req: BenchExportSaveReq) -> dict[str, Any]:
        try:
            return services.bench_suite.export_save(session_id, req.fmt, target_path=req.path)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/v1/bench/save_text")
    def bench_save_text(req: BenchSaveTextReq) -> dict[str, Any]:
        try:
            return services.bench_suite.save_text_file(filename=req.filename, content=req.content, target_path=req.path)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/v1/bench/open_file")
    def bench_open_file(req: BenchOpenFileReq) -> dict[str, Any]:
        try:
            return services.bench_suite.open_or_reveal_file(req.path, reveal=req.reveal)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/v1/bench/visual3d")
    def bench_visual_3d(req: BenchVisual3DReq) -> dict[str, Any]:
        try:
            return services.bench_suite.run_visual_3d(req)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    cad3d.mount(router)
    studio3d.mount(router, hardware=services.hardware, memory_pool=memory_pool)
    computer_use.mount(router, memory_pool=memory_pool)
    app.include_router(router)
    return services
