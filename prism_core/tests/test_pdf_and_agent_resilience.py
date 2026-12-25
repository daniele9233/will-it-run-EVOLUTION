"""Unit and E2E tests for native Enterprise PDF export, truncated JSON guardrails, and context overflow recovery."""

from __future__ import annotations

import json
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx
import pypdf

from memory_engine.extractor import repair_and_parse_json
from prism_core import pdf_export
from prism_core.agent import AgentOrchestrator, _Progress
from prism_core.cloud import CloudVault
from prism_core.tools import ApprovalManager, classify_tool, execute_workspace_tool


SAMPLE_RANCHER_MD = """<!-- SAVE_PDF: guida-rancher-cluster-ubuntu-3-nodi.pdf -->
# Guida Enterprise: Installazione di Rancher HA su Cluster Ubuntu a 3 Nodi

## 1. Architettura di Riferimento

Questa guida descrive l'installazione in alta disponibilità (HA) di **SUSE Rancher** sopra un cluster **RKE2** a 3 nodi **Ubuntu 24.04 LTS**, con bilanciatore di carico L4 e certificati TLS gestiti da `cert-manager`.

> Nota di produzione: usare sempre un numero dispari di nodi control-plane/etcd (3 o 5) per garantire il quorum Raft anche in caso di guasto di un nodo.

| Nodo | Hostname | IP Privato | Ruolo | vCPU / RAM / Disco |
| --- | --- | --- | --- | --- |
| Nodo 1 | rancher-node-01 | 10.10.20.11 | etcd + control-plane + worker | 4 vCPU / 16 GB / 100 GB NVMe |
| Nodo 2 | rancher-node-02 | 10.10.20.12 | etcd + control-plane + worker | 4 vCPU / 16 GB / 100 GB NVMe |
| Nodo 3 | rancher-node-03 | 10.10.20.13 | etcd + control-plane + worker | 4 vCPU / 16 GB / 100 GB NVMe |
| LB | rancher-lb-01 | 10.10.20.10 | HAProxy / Keepalived L4 | 2 vCPU / 4 GB / 40 GB SSD |

## 2. Preparazione dei Nodi Ubuntu (Tutti e 3 i Nodi)

Eseguire i passaggi seguenti su `rancher-node-01`, `rancher-node-02` e `rancher-node-03`:

```bash
sudo apt-get update && sudo apt-get upgrade -y
sudo swapoff -a
sudo sed -i '/ swap / s/^/#/' /etc/fstab
cat <<EOF | sudo tee /etc/sysctl.d/99-rke2.conf
net.bridge.bridge-nf-call-iptables = 1
net.bridge.bridge-nf-call-ip6tables = 1
net.ipv4.ip_forward = 1
EOF
sudo sysctl --system
```

## 3. Bootstrap RKE2 e Join dei Nodi

Configurare `/etc/rancher/rke2/config.yaml` sul primo nodo:

```yaml
token: "super-secret-enterprise-cluster-token"
tls-san:
  - rancher.corp.example.com
  - 10.10.20.10
write-kubeconfig-mode: "0600"
```

- Verificare lo stato del cluster con `kubectl get nodes -o wide` → tutti i nodi devono risultare `Ready` ✓
- Installare `cert-manager` tramite Helm nel namespace dedicato `cert-manager`
- Installare Rancher HA con `helm upgrade --install rancher rancher-stable/rancher --namespace cattle-system --create-namespace --set hostname=rancher.corp.example.com --set replicas=3`

## 4. Checklist di Verifica Enterprise e Backup etcd

1. Verificare il rollout completo: `kubectl -n cattle-system rollout status deploy/rancher`.
2. Pianificare snapshot automatici etcd su storage S3 cifrato con retention di 14 giorni.
3. Configurare monitoraggio Prometheus + Alertmanager e politiche RBAC con IdP aziendale (OIDC/SAML).
""" + ("\n### Dettaglio Operativo Aggiuntivo\n\nVerifica periodica dei certificati TLS, rotazione credenziali, hardening CIS Benchmark livello 1 e test di failover del nodo leader etcd.\n" * 10)


def test_enterprise_pdf_export_valid_multipage_and_confined(tmp_path: Path) -> None:
    prompt = "scrivi un documento enterprise in pdf \nsu come installare rancher su un cluster a 3 nodi ubuntu"
    assert pdf_export.prompt_requests_pdf(prompt) is True
    assert pdf_export.prompt_requests_pdf("ciao come stai") is False

    res = pdf_export.export_markdown_pdf(
        tmp_path,
        "rancher-ha.pdf",
        SAMPLE_RANCHER_MD,
        subtitle="RKE2 + cert-manager + HAProxy · Ubuntu 24.04 LTS",
    )
    out_file = Path(res["full_path"])
    assert out_file.is_file()
    assert res["path"] == "rancher-ha.pdf"
    assert res["pages"] >= 2
    raw = out_file.read_bytes()
    assert raw.startswith(b"%PDF-1.4")

    # Verify with real pypdf parser that every page parses cleanly and contains expected text
    reader = pypdf.PdfReader(str(out_file))
    assert len(reader.pages) == res["pages"]
    extracted = "\n".join(p.extract_text() or "" for p in reader.pages)
    assert "Rancher" in extracted
    assert "rancher-node-01" in extracted
    assert "swapoff -a" in extracted
    assert "Pagina 1 /" in extracted

    # Confinement check: escaping workspace must fail
    try:
        pdf_export.export_markdown_pdf(tmp_path, "../../escape.pdf", "# Hack")
        assert False, "Expected ValueError on workspace escape"
    except ValueError as exc:
        assert "fuori dal workspace" in str(exc)


def test_export_pdf_tool_and_write_file_pdf_interception(tmp_path: Path) -> None:
    approvals = ApprovalManager()
    assert classify_tool("export_pdf", {"path": "guide.pdf", "content": "# Doc"}, workspace=tmp_path).requires_approval is False

    r1 = execute_workspace_tool(
        "export_pdf",
        {"path": "docs/rancher-ha", "title": "Rancher HA", "content": SAMPLE_RANCHER_MD},
        workspace=tmp_path,
        approvals=approvals,
        session_id="s-pdf",
    )
    assert r1.ok is True
    assert r1.saved_file == "docs/rancher-ha.pdf"
    assert (r1.pages or 0) >= 2
    assert (tmp_path / "docs" / "rancher-ha.pdf").read_bytes().startswith(b"%PDF-1.4")

    # If a local model calls write_file on a .pdf with Markdown text, Prism renders a real PDF instead of corrupt text
    r2 = execute_workspace_tool(
        "write_file",
        {"path": "via-write.pdf", "content": SAMPLE_RANCHER_MD},
        workspace=tmp_path,
        approvals=approvals,
        session_id="s-pdf",
    )
    assert r2.ok is True
    assert r2.tool == "export_pdf"
    assert (r2.pages or 0) >= 2
    assert (tmp_path / "via-write.pdf").read_bytes().startswith(b"%PDF-1.4")


def test_agent_rancher_pdf_auto_export_and_lean_toolset(tmp_path: Path, monkeypatch: Any) -> None:
    seen_tools: list[list[str]] = []

    def fake_call_llm(
        self: AgentOrchestrator,
        model_spec: dict[str, Any],
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
    ) -> dict[str, Any]:
        seen_tools.append([t["function"]["name"] for t in (tools or [])])
        return {
            "content": SAMPLE_RANCHER_MD,
            "tool_calls": [],
            "finish_reason": "stop",
            "prompt_tokens": 320,
            "completion_tokens": 900,
            "cost_usd": 0.0,
        }

    monkeypatch.setattr(AgentOrchestrator, "_call_llm", fake_call_llm)
    orch = AgentOrchestrator(approvals=ApprovalManager(), cloud_vault=CloudVault(secrets_dir=tmp_path / "secrets"))
    ws = tmp_path / "priSmTest"
    ws.mkdir()

    res = orch.start_turn(
        session_id="sess-rancher",
        project_key="folder:priSmTest",
        messages=[{"role": "user", "content": "scrivi un documento enterprise in pdf \nsu come installare rancher su un cluster a 3 nodi ubuntu"}],
        workspace=str(ws),
        model_spec={"mode": "local", "endpoint": "http://127.0.0.1:1", "model": "mock"},
        enable_tools=True,
    )
    assert res.status == "completed"
    # Empty workspace pure-PDF prompt streams directly (tools=[]) for instant live UX without tool-call buffering
    assert seen_tools == [[]]
    # Auto-exported valid PDF exists on disk and step trace reports filename + pages
    assert "<!-- SAVE_PDF" not in res.answer
    pdf_steps = [s for s in res.steps if s.tool == "export_pdf" and s.status == "executed"]
    assert len(pdf_steps) == 1
    assert pdf_steps[0].saved_file == "guida-rancher-cluster-ubuntu-3-nodi.pdf"
    assert (pdf_steps[0].pages or 0) >= 2
    saved_pdf = ws / "guida-rancher-cluster-ubuntu-3-nodi.pdf"
    assert saved_pdf.is_file() and saved_pdf.read_bytes().startswith(b"%PDF-1.4")

    # Non-empty workspace keeps lean PDF toolset (read_file + export_pdf, never run_python/powershell)
    seen_tools.clear()
    (ws / "notes.txt").write_text("cluster ip 10.10.20.11", encoding="utf-8")
    res2 = orch.start_turn(
        session_id="sess-rancher-2",
        project_key="folder:priSmTest",
        messages=[{"role": "user", "content": "scrivi un documento enterprise in pdf su rancher"}],
        workspace=str(ws),
        model_spec={"mode": "local", "endpoint": "http://127.0.0.1:1", "model": "mock"},
        enable_tools=True,
    )
    assert res2.status == "completed"
    assert seen_tools and "export_pdf" in seen_tools[0] and "read_file" in seen_tools[0]
    assert "run_python" not in seen_tools[0] and "powershell" not in seen_tools[0]


def test_agent_blocks_truncated_tool_call_and_recovers_to_pdf(tmp_path: Path, monkeypatch: Any) -> None:
    calls = {"n": 0}

    def fake_call_llm(
        self: AgentOrchestrator,
        model_spec: dict[str, Any],
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
    ) -> dict[str, Any]:
        calls["n"] += 1
        if calls["n"] == 1:
            # Simulate truncated export_pdf JSON argument cut mid-string at finish_reason=length
            return {
                "content": "",
                "tool_calls": [
                    {
                        "id": "call_trunc",
                        "function": {
                            "name": "export_pdf",
                            "arguments": '{"path": "rancher.pdf", "content": "# Guida\\nfoo {title}',
                        },
                    }
                ],
                "finish_reason": "length",
                "prompt_tokens": 500,
                "completion_tokens": 3500,
                "cost_usd": 0.0,
            }
        return {
            "content": SAMPLE_RANCHER_MD,
            "tool_calls": [],
            "finish_reason": "stop",
            "prompt_tokens": 700,
            "completion_tokens": 900,
            "cost_usd": 0.0,
        }

    monkeypatch.setattr(AgentOrchestrator, "_call_llm", fake_call_llm)
    orch = AgentOrchestrator(approvals=ApprovalManager(), cloud_vault=CloudVault(secrets_dir=tmp_path / "secrets"))
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "spec.md").write_text("# Cluster spec\n3 Ubuntu nodes", encoding="utf-8")

    res = orch.start_turn(
        session_id="sess-trunc",
        project_key="folder:ws",
        messages=[{"role": "user", "content": "scrivi un documento enterprise in pdf su come installare rancher su un cluster a 3 nodi ubuntu"}],
        workspace=str(ws),
        model_spec={"mode": "local", "endpoint": "http://127.0.0.1:1", "model": "mock"},
        enable_tools=True,
    )
    assert res.status == "completed"
    # Truncated call must NOT write broken rancher.pdf; step 2 auto-exports clean PDF
    assert not (ws / "rancher.pdf").exists()
    assert (ws / "guida-rancher-cluster-ubuntu-3-nodi.pdf").is_file()


def test_repair_and_parse_json_preserves_content_after_interior_brace() -> None:
    raw = '{"path": "gen.py", "content": "x = f\\"{title}\\"\\ny = 123'
    obj = repair_and_parse_json(raw)
    assert isinstance(obj, dict)
    assert obj["path"] == "gen.py"
    assert "y = 123" in obj["content"]


def test_agent_recovers_from_context_overflow_without_text_tool_bloat(tmp_path: Path, monkeypatch: Any) -> None:
    sent_payloads: list[dict[str, Any]] = []
    overflow = httpx.Response(400, json={"error": {"message": "request (4210 tokens) exceeds the available context size (4096 tokens)", "type": "exceed_context_size_error"}})
    ok_resp = httpx.Response(
        200,
        headers={"content-type": "text/event-stream"},
        text='data: {"choices":[{"delta":{"content":"# Guida Rancher OK"},"finish_reason":"stop"}],"usage":{"completion_tokens":12}}\n\ndata: [DONE]\n\n',
    )

    @contextmanager
    def fake_stream(_method: str, _url: str, *, json: dict[str, Any], **_kwargs: Any):
        sent_payloads.append(json)
        # Fail while tools are attached, succeed when overflow handler drops tools without bloating system prompt
        yield overflow if "tools" in json else ok_resp

    monkeypatch.setattr(httpx.Client, "stream", lambda _self, *args, **kwargs: fake_stream(*args, **kwargs))
    monkeypatch.setattr(httpx, "post", lambda *_a, **_kw: overflow)

    orch = AgentOrchestrator(approvals=ApprovalManager(), cloud_vault=CloudVault(secrets_dir=tmp_path / "secrets"))
    model = {"endpoint": "http://127.0.0.1:1", "native_timings": True, "ctx_size": 4096, "_progress": _Progress()}
    tools = [{"type": "function", "function": {"name": "export_pdf", "parameters": {"type": "object"}}}]
    messages = [
        {"role": "system", "content": "Sys"},
        {"role": "user", "content": "Scrivi un PDF"},
        {"role": "tool", "name": "read_file", "content": "A" * 8000},
    ]
    reply = orch._call_llm(model, messages, tools)
    assert reply["content"] == "# Guida Rancher OK"
    assert not model.get("_text_tool_protocol"), "Context overflow must NOT trigger _text_tool_protocol!"
    assert "tools" not in sent_payloads[-1]
