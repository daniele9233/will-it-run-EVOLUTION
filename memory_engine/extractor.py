"""Dual-Path Memory Extractor (Deterministic IT/EN Fast-Path + Resilient JSON/LLM Enrichment).

Design goals:
  - Fast-Path runs in <2 ms with zero LLM/network calls and 100% deterministic reliability.
  - Handles Italian & English decisions, state superseding, multi-hop entity relations,
    goals, constraints, modified files, remaining steps, and exact code identifiers.
  - Resilient command & JSON repair parser hardened for quantized 7B-32B local models.
  - Optional async LLM enrichment merges novel extractions through strict Pydantic validation.
"""

from __future__ import annotations

import json
import re
from typing import Any, Literal
from urllib.request import Request as UrlRequest, urlopen

from pydantic import BaseModel, ConfigDict, Field

from .embeddings import extract_identifiers, strip_accents, without_blobs

EntityType = Literal[
    "Goal",
    "Decision",
    "Tech",
    "File",
    "Service",
    "Constraint",
    "Error",
    "Config",
    "Concept",
]

MemoryOpName = Literal[
    "memory_replace",
    "memory_append",
    "archival_insert",
    "archival_search",
    "fetch_raw_turn",
]


class MemoryCommand(BaseModel):
    model_config = ConfigDict(extra="ignore")

    op: MemoryOpName
    section: str = "project_context"
    old_text: str = ""
    new_text: str = ""
    query: str = ""
    turn_id: int | None = None
    slot_key: str | None = None
    repaired: bool = False


class ExtractedConstraint(BaseModel):
    model_config = ConfigDict(extra="ignore")

    text: str
    action: Literal["add", "satisfy", "revoke"] = "add"


class ExtractedDecision(BaseModel):
    model_config = ConfigDict(extra="ignore")

    fact_key: str
    subject: str
    predicate: str
    value: str
    replaces_value: str | None = None
    is_negation: bool = False
    confidence: float = 0.9
    evidence: str = ""


class ExtractedEntity(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str
    entity_type: EntityType = "Concept"
    aliases: list[str] = Field(default_factory=list)


class ExtractedTriple(BaseModel):
    model_config = ConfigDict(extra="ignore")

    source: str
    source_type: EntityType = "Concept"
    relation: str
    target: str
    target_type: EntityType = "Concept"
    is_functional: bool = False
    replaces_target: str | None = None
    confidence: float = 0.88
    evidence: str = ""


class CodeChunk(BaseModel):
    model_config = ConfigDict(extra="ignore")

    file_path: str = ""
    symbol: str = ""
    body: str
    identifiers: list[str] = Field(default_factory=list)


class ExtractionResult(BaseModel):
    model_config = ConfigDict(extra="ignore")

    goal_update: str | None = None
    constraints: list[ExtractedConstraint] = Field(default_factory=list)
    decisions: list[ExtractedDecision] = Field(default_factory=list)
    entities: list[ExtractedEntity] = Field(default_factory=list)
    triples: list[ExtractedTriple] = Field(default_factory=list)
    modified_files: list[str] = Field(default_factory=list)
    remaining_steps: list[str] = Field(default_factory=list)
    completed_steps: list[str] = Field(default_factory=list)
    identifiers: list[str] = Field(default_factory=list)
    code_chunks: list[CodeChunk] = Field(default_factory=list)
    memory_commands: list[MemoryCommand] = Field(default_factory=list)
    importance: float = 0.45
    is_digression: bool = False


# ---------------------------------------------------------------------------
# Canonical Technology & Functional Slot Lexicon (for deterministic superseding)
# ---------------------------------------------------------------------------
TECH_SLOTS: dict[str, tuple[str, str]] = {
    # Databases
    "sqlite": ("tech:database", "SQLite"),
    "sqlite3": ("tech:database", "SQLite"),
    "postgresql": ("tech:database", "PostgreSQL"),
    "postgres": ("tech:database", "PostgreSQL"),
    "pg": ("tech:database", "PostgreSQL"),
    "duckdb": ("tech:database", "DuckDB"),
    "mysql": ("tech:database", "MySQL"),
    "mariadb": ("tech:database", "MariaDB"),
    "mongodb": ("tech:database", "MongoDB"),
    "mongo": ("tech:database", "MongoDB"),
    "cockroachdb": ("tech:database", "CockroachDB"),
    "surrealdb": ("tech:database", "SurrealDB"),
    # Cache
    "redis": ("tech:cache", "Redis"),
    "valkey": ("tech:cache", "Valkey"),
    "memcached": ("tech:cache", "Memcached"),
    "dragonfly": ("tech:cache", "Dragonfly"),
    # Message Queue / Broker
    "kafka": ("tech:queue", "Kafka"),
    "rabbitmq": ("tech:queue", "RabbitMQ"),
    "nats": ("tech:queue", "NATS"),
    "zeromq": ("tech:queue", "ZeroMQ"),
    "celery": ("tech:queue", "Celery"),
    # Auth
    "jwt": ("tech:auth", "JWT"),
    "paseto": ("tech:auth", "PASETO"),
    "oauth2": ("tech:auth", "OAuth2"),
    "oauth": ("tech:auth", "OAuth2"),
    "oidc": ("tech:auth", "OIDC"),
    "webauthn": ("tech:auth", "WebAuthn"),
    "passkey": ("tech:auth", "Passkey"),
    "mtls": ("tech:auth", "mTLS"),
    "session cookies": ("tech:auth", "Session Cookies"),
    # API Protocol
    "rest": ("tech:api_protocol", "REST"),
    "graphql": ("tech:api_protocol", "GraphQL"),
    "grpc": ("tech:api_protocol", "gRPC"),
    "trpc": ("tech:api_protocol", "tRPC"),
    "websocket": ("tech:api_protocol", "WebSocket"),
    # Vector Store
    "qdrant": ("tech:vector_store", "Qdrant"),
    "faiss": ("tech:vector_store", "FAISS"),
    "milvus": ("tech:vector_store", "Milvus"),
    "chroma": ("tech:vector_store", "Chroma"),
    "chromadb": ("tech:vector_store", "Chroma"),
    "lancedb": ("tech:vector_store", "LanceDB"),
    "pgvector": ("tech:vector_store", "pgvector"),
    # Backend Framework
    "fastapi": ("tech:backend_framework", "FastAPI"),
    "flask": ("tech:backend_framework", "Flask"),
    "django": ("tech:backend_framework", "Django"),
    "axum": ("tech:backend_framework", "Axum"),
    "actix": ("tech:backend_framework", "Actix"),
    "express": ("tech:backend_framework", "Express"),
    "nestjs": ("tech:backend_framework", "NestJS"),
    # Frontend / Desktop Shell
    "react": ("tech:frontend", "React"),
    "vue": ("tech:frontend", "Vue"),
    "svelte": ("tech:frontend", "Svelte"),
    "solidjs": ("tech:frontend", "SolidJS"),
    "tauri": ("tech:desktop_shell", "Tauri"),
    "electron": ("tech:desktop_shell", "Electron"),
    # LLM Runtime
    "llama.cpp": ("tech:llm_runtime", "llama.cpp"),
    "llama-server": ("tech:llm_runtime", "llama.cpp"),
    "ollama": ("tech:llm_runtime", "Ollama"),
    "vllm": ("tech:llm_runtime", "vLLM"),
    "strata": ("tech:llm_runtime", "Strata"),
    "exllamav2": ("tech:llm_runtime", "ExLlamaV2"),
    "mlx": ("tech:llm_runtime", "MLX"),
    # Deployment / Infra
    "docker": ("tech:deployment", "Docker"),
    "kubernetes": ("tech:deployment", "Kubernetes"),
    "k8s": ("tech:deployment", "Kubernetes"),
    "rke2": ("tech:deployment", "RKE2"),
    "k3s": ("tech:deployment", "K3s"),
    "rancher": ("tech:orchestrator", "Rancher"),
    "helm": ("tech:package_manager", "Helm"),
    "cert-manager": ("tech:certs", "cert-manager"),
    "letsencrypt": ("tech:certs", "Let's Encrypt"),
    "let's encrypt": ("tech:certs", "Let's Encrypt"),
    "ubuntu": ("tech:os", "Ubuntu"),
    "nginx": ("tech:ingress", "NGINX"),
    "traefik": ("tech:ingress", "Traefik"),
    "haproxy": ("tech:load_balancer", "HAProxy"),
    "cilium": ("tech:cni", "Cilium"),
    "calico": ("tech:cni", "Calico"),
    "canal": ("tech:cni", "Canal"),
    "etcd": ("tech:datastore", "etcd"),
    "podman": ("tech:deployment", "Podman"),
    "systemd": ("tech:deployment", "systemd"),
    "fly.io": ("tech:deployment", "Fly.io"),
    "blender": ("tech:3d_engine", "Blender"),
    # Encryption
    "aes-256-gcm": ("tech:encryption", "AES-256-GCM"),
    "chacha20-poly1305": ("tech:encryption", "ChaCha20-Poly1305"),
    "rsa-4096": ("tech:encryption", "RSA-4096"),
    "ed25519": ("tech:encryption", "Ed25519"),
}

SLOT_RELATIONS: dict[str, str] = {
    "tech:database": "USES_DATABASE",
    "tech:cache": "USES_CACHE",
    "tech:queue": "USES_QUEUE",
    "tech:auth": "USES_AUTH",
    "tech:api_protocol": "USES_PROTOCOL",
    "tech:vector_store": "USES_VECTOR_STORE",
    "tech:backend_framework": "USES_BACKEND",
    "tech:frontend": "USES_FRONTEND",
    "tech:desktop_shell": "USES_DESKTOP_SHELL",
    "tech:llm_runtime": "USES_LLM_RUNTIME",
    "tech:deployment": "USES_DEPLOYMENT",
    "tech:orchestrator": "USES_ORCHESTRATOR",
    "tech:package_manager": "USES_PACKAGE_MANAGER",
    "tech:certs": "USES_CERTS",
    "tech:os": "USES_OS",
    "tech:ingress": "USES_INGRESS",
    "tech:load_balancer": "USES_LOAD_BALANCER",
    "tech:cni": "USES_CNI",
    "tech:datastore": "USES_DATASTORE",
    "tech:3d_engine": "USES_3D_ENGINE",
    "tech:encryption": "USES_ENCRYPTION",
}

GENERIC_ALIAS_TO_SLOT: dict[str, str] = {
    "db": "tech:database",
    "il db": "tech:database",
    "database": "tech:database",
    "il database": "tech:database",
    "database locale": "tech:database",
    "il database locale": "tech:database",
    "db locale": "tech:database",
    "storage relazionale": "tech:database",
    "lo storage relazionale": "tech:database",
    "datastore": "tech:database",
    "local db": "tech:database",
    "local database": "tech:database",
    "the database": "tech:database",
    "the db": "tech:database",
    "motore db": "tech:database",
    "cache": "tech:cache",
    "la cache": "tech:cache",
    "sistema di cache": "tech:cache",
    "autenticazione": "tech:auth",
    "sistema di autenticazione": "tech:auth",
    "auth": "tech:auth",
    "coda messaggi": "tech:queue",
    "message broker": "tech:queue",
    "broker": "tech:queue",
}

# What a person expects to be remembered even when it is not about code: dates, preferences, choices, who is who.
_DATE = r"(?:\d{1,2}[/.]\d{1,2}|\d{1,2}(?:st|nd|rd|th)? (?:gen|feb|mar|apr|mag|giu|lug|ago|set|ott|nov|dic|jan|may|jun|jul|aug|sep|oct|dec)\w*|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w* \d{1,2})"
_LASTING_RE = re.compile(
    rf"\b(?:consegna|scadenza|scade|lancio|deadline|due|launch|entro|by)\b.*\b{_DATE}"
    r"|\b(?:non )?(?:preferisco|preferiamo|mi piacciono|mi piace|i prefer|we prefer|i like)\b"
    r"|\b(?:sempre|mai|always|never)\b"
    r"|\bbudget\b[^?]*\d"
    r"|\b(?:abbiamo|ho) (?:deciso|scelto|stabilito)\b|\b(?:we|i)(?: have|'ve)? (?:decided|chosen|chose)\b"
    r"|\b(?:vogliamo|voglio|dobbiamo) (?:creare|costruire|realizzare|sviluppare|aprire|lanciare)\b|\bwe (?:want|need) to (?:build|create|launch)\b"
    r"|\b(?:mi chiamo|my name is|si occupa d\w+|is responsible for|takes care of)\b"
    r"|\b(?:il|la|the|our|nostro|nostra|mio|mia|my) (?:budget|azienda|cliente|company|client|customer)\b[^?]*\b(?:e|is|si chiama|vende|vuole|sells|wants)\b"
)


def _states_something_lasting(prose: str) -> bool:
    sentences = re.split(r"(?<=[.!?])\s+|\n+", strip_accents(prose.lower()))
    return any(_LASTING_RE.search(sentence) for sentence in sentences if not sentence.rstrip().endswith("?"))


_FILE_RE = re.compile(
    r"(?<![A-Za-z0-9_])([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*\.(?:py|rs|ts|tsx|js|jsx|sql|toml|yaml|yml|json|md|css|html|go|cpp|c|h|sh|ps1|cmd))\b"
)

_SENTENCE_SPLIT_RE = re.compile(r"(?:\r?\n)+|(?<=[.!?;])\s+(?=[A-ZÀ-Öa-z0-9`\"'\[-])")

_GOAL_RE = re.compile(
    r"(?:^|\b)(?:obiettivo(?:\s+principale|\s+corrente)?|current\s+goal|main\s+goal|goal|task\s+principale|scopo\s+del\s+progetto)\s*[:\-]\s*(.+)",
    re.IGNORECASE,
)
_GOAL_VERB_RE = re.compile(
    r"\b(?:vogliamo|dobbiamo|obiettivo\s+[eè]|we\s+need\s+to|our\s+goal\s+is\s+to)\s+(?:costruire|sviluppare|implementare|progettare|creare|build|implement|design|create)\s+(.{12,180})",
    re.IGNORECASE,
)

_CONSTRAINT_RE = re.compile(
    r"(?:^|\b)(?:vincol[oi](?:\s+attivo|\s+critico|\s+obbligatorio)?|requisit[oi](?:\s+chiave|\s+non\s+negoziabile)?|regola\s+fondamentale|constraint|hard\s+requirement|requirement)\s*[:\-]\s*(.+)",
    re.IGNORECASE,
)
_CONSTRAINT_IMPERATIVE_RE = re.compile(
    r"\b((?:deve|non\s+deve|obbligatorio|vietato|mai|tutto\s+deve|must\s+not|must|never|strictly|zero\s+cloud|nessuna\s+dipendenza\s+cloud)[^.!?\n]{8,140})",
    re.IGNORECASE,
)

_STEP_RE = re.compile(
    r"(?:^|\b)(?:prossim[oi]\s+pass[oi]|passo\s+rimanente|passi\s+rimanenti|resta\s+da|todo|next\s+step|remaining\s+step|remaining)\s*[:\-]\s*(.+)",
    re.IGNORECASE,
)
_STEP_DONE_RE = re.compile(
    r"(?:^|\b)(?:completat[oaie]|fatto|risolto|done|completed|finished)\s*[:\-]\s*(.+)",
    re.IGNORECASE,
)

# Superseding transition patterns: "passiamo da X a Y", "switch from X to Y", "sostituiamo X con Y"
_TRANSITION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:passiamo|migriamo|spostiamoci|cambiamo|convertiamo|switch(?:ing)?|migrat(?:e|ing)|mov(?:e|ing))\s+(?:da|from)\s+([A-Za-z0-9_.+#-]+(?:\s+[A-Za-z0-9_.+#-]+){0,2})\s+(?:a|ad|verso|to)\s+([A-Za-z0-9_.+#-]+(?:\s+[A-Za-z0-9_.+#-]+){0,2})",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:sostituiamo|rimpiazziamo|replac(?:e|ing))\s+([A-Za-z0-9_.+#-]+(?:\s+[A-Za-z0-9_.+#-]+){0,2})\s+(?:con|with)\s+([A-Za-z0-9_.+#-]+(?:\s+[A-Za-z0-9_.+#-]+){0,2})",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:abbandoniamo|dismesso|rimuoviamo|drop(?:ping)?|deprecat(?:e|ing))\s+([A-Za-z0-9_.+#-]+(?:\s+[A-Za-z0-9_.+#-]+){0,2})\s+(?:e\s+(?:usiamo|adottiamo|passiamo\s+a)|and\s+(?:use|adopt|switch\s+to)|in\s+favore\s+di|in\s+favor\s+of)\s+([A-Za-z0-9_.+#-]+(?:\s+[A-Za-z0-9_.+#-]+){0,2})",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:invece\s+di|al\s+posto\s+di|instead\s+of)\s+([A-Za-z0-9_.+#-]+(?:\s+[A-Za-z0-9_.+#-]+){0,2})[, ]+\s*(?:usiamo|adottiamo|useremo|scegliamo|use|we\s+use|adopt|we\s+will\s+use)\s+([A-Za-z0-9_.+#-]+(?:\s+[A-Za-z0-9_.+#-]+){0,2})",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:non\s+usiamo\s+pi[uù]|non\s+useremo\s+pi[uù]|no\s+longer\s+us(?:e|ing))\s+([A-Za-z0-9_.+#-]+(?:\s+[A-Za-z0-9_.+#-]+){0,2})[,;.]?\s*(?:ora|adesso|ma|now|but)?\s*(?:usiamo|adottiamo|passiamo\s+a|useremo|use|using|switch\s+to)?\s*([A-Za-z0-9_.+#-]+(?:\s+[A-Za-z0-9_.+#-]+){0,2})",
        re.IGNORECASE,
    ),
)

# Direct adoption patterns: "usiamo SQLite", "adottiamo FastAPI", "passiamo a PostgreSQL"
# The same change as people really say it. Only the person can say it, and only about technologies Prism knows.
_OLD, _NEW, _NOT = r"(?P<old>[A-Za-z0-9_.+#-]*\w)", r"(?P<new>[A-Za-z0-9_.+#-]*\w)", r"(?<!\bnon )(?<!\bnot )(?<!n't )"
_SPOKEN_CHANGES: tuple[re.Pattern[str], ...] = tuple(re.compile(pattern, re.IGNORECASE) for pattern in (
    rf"{_NOT}\b(?:pass|migr|spost|cambi|switch|mov)\w*\s+(?:\w+\s+){{0,3}}?(?:da|from)\s+{_OLD}\s+(?:a|ad|su|verso|to)\s+{_NEW}",
    rf"{_NOT}\b(?:sostitu|rimpiazz|replac)\w*\s+{_OLD}\s+(?:con|with|by)\s+{_NEW}",
    rf"\b{_NEW}\s+(?:invece\s+di|al\s+posto\s+di|anzich[eé]|instead\s+of|rather\s+than)\s+{_OLD}",
    rf"\b(?:invece\s+di|al\s+posto\s+di|instead\s+of)\s+{_OLD},?\s+(?:\w+\s+){{1,2}}{_NEW}",
    rf"\b(?:lasciamo|lascia|abbandoniamo|abbandona|togliamo|togli|basta|drop)\s+(?:perdere\s+|stare\s+|con\s+)?{_OLD}\W+(?:\w+\s+){{1,3}}{_NEW}",
    rf"\b(?:non\s+us\w+\s+pi[uù]|no\s+longer\s+us\w+)\s+{_OLD}\W+(?:\w+\s+){{1,3}}{_NEW}",
    rf"{_NOT}\b(?:pass|migr|andiamo|andare|cambi|switch|mov)\w*\s+(?:(?:il|la|the|tutto)\s+)?(?:\w+\s+)?(?:a|ad|su|in|con|to)\s+{_NEW}",
    rf"{_NOT}\b(?:voglio|vogliamo|preferisco|preferiamo|meglio|mettiamo|scelgo|deciso\s+(?:di|per)|scelto|(?:i|we)\s+want|decided\s+on)\s+(?:di\s+)?(?:usare\s+|to\s+use\s+)?{_NEW}",
    rf"\b(?:il|la|the|nostro|nostra|our)\s+(?P<what>\w+)\s+(?:è|sarà|diventa|is|will\s+be)\s+{_NEW}",
))
_UNDECIDED_RE = re.compile(r"\b(?:forse|magari|potremmo|potrei|potresti|sarebbe|conver\w+|se|maybe|perhaps|might|could|whether|if)\b", re.IGNORECASE)


_REFUSED_RE = re.compile(r"\b(?:non|not|never|mai|don't|evita(?:re)?|avoid)\s+(?:\w+\s+){0,3}$", re.IGNORECASE)


def _spoken_changes(sentence: str) -> list[tuple[str, str]]:
    """(before, after) for each choice changed in this sentence; before is empty when the person does not name it."""
    changes = []
    if not _UNDECIDED_RE.search(sentence):
        for match in (found for pattern in _SPOKEN_CHANGES for found in pattern.finditer(sentence)):
            said = match.groupdict()
            new, old = lookup_tech_slot(said["new"]), lookup_tech_slot(said.get("old") or "")
            if new is None or (said.get("what") and GENERIC_ALIAS_TO_SLOT.get(said["what"].lower()) != new[0]):
                continue
            changes.append((old[1] if old and old[0] == new[0] else "", new[1]))
    return changes


_ADOPT_RE = re.compile(
    r"(?<!\bnon )(?<!\bnot )(?<!n't )\b(?:usiamo|utilizziamo|adottiamo|scegliamo|useremo|passiamo\s+a|migriamo\s+a|abbiamo\s+scelto|confermo|we\s+use|let'?s\s+use|using|adopt(?:ing)?|switch(?:ing)?\s+to|chosen|standardize\s+on)\s+(?:il\s+|la\s+|lo\s+|the\s+)?([A-Za-z0-9_.+#-]+(?:\s+[A-Za-z0-9_.+#-]+){0,2})",
    re.IGNORECASE,
)

# Open-domain scoped adoption: "per la pavimentazione di Piazza_Nord usiamo Porfido_Grigio"
_SCOPED_ADOPT_RE = re.compile(
    r"\b(?:per|for)\s+(?:il\s+|la\s+|lo\s+|i\s+|gli\s+|le\s+|the\s+)?([A-Za-z0-9_À-ÖØ-öø-ÿ-]{3,32})(?:\s+(?:di|su|in|del|della|of|on|for)\s+[A-Za-z0-9_À-ÖØ-öø-ÿ-]{2,32})?\s+(?:usiamo|utilizziamo|adottiamo|impostiamo|scegliamo|use|we\s+use|adopt)\s+([A-Za-z0-9_.-]{3,42})",
    re.IGNORECASE,
)

_FENCED_CODE_RE = re.compile(r"```[A-Za-z0-9_+-]*\r?\n([\s\S]*?)```", re.MULTILINE)
_CODE_DEF_RE = re.compile(
    r"^\s*(?:export\s+)?(?:async\s+)?(?:pub(?:\([^)]*\))?\s+)?(?:fn|def|class|struct|enum|interface|function|const|pub\s+const)\s+([A-Za-z_][A-Za-z0-9_]*)",
    re.MULTILINE,
)


def _split_prose_and_code(text: str) -> tuple[str, list[str]]:
    """Separate natural-language prose from fenced code blocks for clean & fast extraction."""
    code_blocks: list[str] = []

    def _collect(match: re.Match[str]) -> str:
        code_blocks.append(match.group(1))
        return "\n"

    prose = _FENCED_CODE_RE.sub(_collect, text)
    return prose, code_blocks


def _chunk_code_block(code: str, file_path: str = "", max_lines: int = 16) -> list[CodeChunk]:
    """Split a long code block into function/definition-aligned searchable chunks."""
    lines = code.splitlines()
    if not lines:
        return []

    boundaries: list[tuple[int, str]] = []
    for i, ln in enumerate(lines):
        m = _CODE_DEF_RE.match(ln)
        if m:
            boundaries.append((i, m.group(1)))

    chunks: list[CodeChunk] = []
    if len(boundaries) >= 2:
        # Pair standalone `const` declarations right above a `fn`/`def` into the same chunk so constants stay with their caller!
        merged_bounds: list[tuple[int, str]] = []
        i_b = 0
        while i_b < len(boundaries):
            s_line, sym = boundaries[i_b]
            nxt_line = boundaries[i_b + 1][0] if i_b + 1 < len(boundaries) else len(lines)
            if nxt_line - s_line <= 2 and i_b + 1 < len(boundaries):
                merged_bounds.append((s_line, f"{sym},{boundaries[i_b + 1][1]}"))
                i_b += 2
            else:
                merged_bounds.append((s_line, sym))
                i_b += 1

        if merged_bounds[0][0] >= 2:
            pre_body = "\n".join(lines[: merged_bounds[0][0]]).strip()
            if pre_body:
                chunks.append(
                    CodeChunk(
                        file_path=file_path,
                        symbol="header",
                        body=pre_body,
                        identifiers=extract_identifiers(pre_body),
                    )
                )
        for b_idx, (start_line, sym_name) in enumerate(merged_bounds):
            end_line = merged_bounds[b_idx + 1][0] if b_idx + 1 < len(merged_bounds) else len(lines)
            seg_lines = lines[start_line : min(end_line, start_line + max_lines)]
            body = "\n".join(seg_lines).strip()
            if not body:
                continue
            syms = [s.strip() for s in sym_name.split(",") if s.strip()]
            chunks.append(
                CodeChunk(
                    file_path=file_path,
                    symbol=sym_name,
                    body=body,
                    identifiers=list(dict.fromkeys([*syms, *extract_identifiers(body)])),
                )
            )
            if end_line - start_line > max_lines:
                tail_body = "\n".join(lines[start_line + max_lines : end_line]).strip()
                if tail_body:
                    chunks.append(
                        CodeChunk(
                            file_path=file_path,
                            symbol=f"{sym_name}#tail",
                            body=tail_body,
                            identifiers=extract_identifiers(tail_body),
                        )
                    )
    else:
        step = max(8, max_lines - 3)
        for start in range(0, len(lines), step):
            seg = "\n".join(lines[start : start + max_lines]).strip()
            if not seg:
                continue
            sym = boundaries[0][1] if boundaries and start == 0 else f"L{start + 1}-{min(len(lines), start + max_lines)}"
            chunks.append(
                CodeChunk(
                    file_path=file_path,
                    symbol=sym,
                    body=seg,
                    identifiers=extract_identifiers(seg),
                )
            )
    return chunks

# Explicit remember/naming/personal-fact patterns (IT + EN) so everyday chat notes appear in Memoria & Graph!
_REMEMBER_NOTE_RE = re.compile(
    r"\b(?:ricorda(?:ti)?(?:\s+che)?|tieni\s+a\s+mente(?:\s+che)?|segnati(?:\s+che)?|nota\s+che|memorizza(?:\s+che)?|remember\s+that|keep\s+in\s+mind(?:\s+that)?|note\s+that)\s*[:,-]?\s*(.{6,180})",
    re.IGNORECASE,
)
_NAMED_ENTITY_RE = re.compile(
    r"\b(?:la\s+|il\s+|lo\s+|the\s+|my\s+)?([A-Za-zÀ-ÖØ-öø-ÿ][A-Za-z0-9_À-ÖØ-öø-ÿ-]{2,28})\s+(?:si\s+chiama|si\s+chiamer[aà]|is\s+called|will\s+be\s+called|is\s+named)\s+([A-Za-z0-9_.-]+(?:\.[A-Za-z0-9_-]+)*(?:\s+[A-Za-z0-9_.-]+){0,2})",
    re.IGNORECASE,
)
_USER_IDENTITY_RE = re.compile(
    r"\b(?:mi\s+chiamo|sono\s+un|il\s+mio\s+nome\s+[eè]|my\s+name\s+is)\s+([A-Za-zÀ-ÖØ-öø-ÿ][A-Za-z0-9_À-ÖØ-öø-ÿ .-]{1,40})",
    re.IGNORECASE,
)
_FQDN_RE = re.compile(
    r"\b([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?){2,})\b",
    re.IGNORECASE,
)

# Config/parameter decision patterns: "porta 8443", "budget di 2048 token", "timeout a 30s"
_CONFIG_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("config:port", re.compile(
        r"\b(?:porta|port)\s*(?:(?:aggiornata|cambiata|spostata|passa|diventa|ora|adesso|now|is|è|changed|moved|updated)\s+){0,2}"
        r"(?:(?:da|from)\s+\d{2,5}\s+)?(?:=|:|su|on|a|to|is|è|in\s+(?=\d{4}))?\s*(\d{2,5})\b",
        re.IGNORECASE,
    )),
    ("config:token_budget", re.compile(r"\b(?:token[_\s-]?budget|budget(?:\s+di)?\s+token)\s*(?:=|:|di|a|to|is|è)?\s*(\d{3,6})\b", re.IGNORECASE)),
    ("config:timeout", re.compile(r"\btimeout\s*(?:=|:|a|di|to|is|è)?\s*(\d+\s*(?:ms|s|sec|secondi|seconds|min|m))\b", re.IGNORECASE)),
    ("config:max_latency", re.compile(r"\blatenza\s+massima\s*(?:=|:|di|a|è|<|<=)?\s*(\d+\s*ms)\b", re.IGNORECASE)),
    ("config:retention", re.compile(r"\bretention\s*(?:=|:|di|a|to|is|è)?\s*(\d+\s*(?:giorni|days|ore|hours|mesi|months))\b", re.IGNORECASE)),
)

# Typed binary relation patterns for Multi-Hop Knowledge Graph extraction (IT + EN)
_ENTITY_PHRASE = r"([A-Za-z0-9_À-ÖØ-öø-ÿ][A-Za-z0-9_./+#:-À-ÖØ-öø-ÿ]*(?:\s+[A-Za-z0-9_./+#:-À-ÖØ-öø-ÿ]+){0,3})"

_RELATION_PATTERNS: tuple[tuple[str, bool, re.Pattern[str]], ...] = (
    (
        "DEPENDS_ON",
        False,
        re.compile(
            rf"{_ENTITY_PHRASE}\s+(?:dipend(?:e|ono)\s+da(?:l|llo|lla|i|gli|lle|ll['’])?|richiede|necessita\s+di|depends\s+on|requires|relies\s+on)\s+{_ENTITY_PHRASE}",
            re.IGNORECASE,
        ),
    ),
    (
        "CONNECTS_TO",
        False,
        re.compile(
            rf"{_ENTITY_PHRASE}\s+(?:si\s+collega\s+a|si\s+connette\s+a|comunica\s+con|invia\s+(?:dati|eventi|richieste|log|metriche)\s+a|alimenta|inoltra\s+a|connects\s+to|communicates\s+with|sends\s+(?:data|events|requests|logs)\s+to|publishes\s+to|feeds|forwards\s+to)\s+{_ENTITY_PHRASE}",
            re.IGNORECASE,
        ),
    ),
    (
        "RUNS_ON",
        True,
        re.compile(
            rf"{_ENTITY_PHRASE}\s+(?:gira\s+su|esegue\s+su|[eè]\s+ospitato\s+su|[eè]\s+deployato\s+su|runs\s+on|is\s+hosted\s+on|hosted\s+on|deployed\s+on)\s+{_ENTITY_PHRASE}",
            re.IGNORECASE,
        ),
    ),
    (
        "AUTHENTICATES_VIA",
        True,
        re.compile(
            rf"{_ENTITY_PHRASE}\s+(?:autentica\s+tramite|si\s+autentica\s+con|verifica\s+tramite|[eè]\s+protetto\s+da|authenticates\s+via|authenticated\s+by|secured\s+by|verified\s+by)\s+{_ENTITY_PHRASE}",
            re.IGNORECASE,
        ),
    ),
    (
        "MANAGES",
        False,
        re.compile(
            rf"{_ENTITY_PHRASE}\s+(?:gestisce|controlla|amministra|coordina|orchestra|manages|controls|owns|orchestrates|maintains)\s+{_ENTITY_PHRASE}",
            re.IGNORECASE,
        ),
    ),
    (
        "USES",
        False,
        re.compile(
            rf"{_ENTITY_PHRASE}\s+(?:usa|utilizza|impiega|si\s+basa\s+su|si\s+appoggia\s+a|memorizza\s+(?:dati\s+)?in|salva\s+(?:dati\s+)?in|uses|utilizes|stores\s+(?:data\s+)?in|backed\s+by|powered\s+by)\s+{_ENTITY_PHRASE}",
            re.IGNORECASE,
        ),
    ),
    (
        "CONFIGURED_WITH",
        False,
        re.compile(
            rf"{_ENTITY_PHRASE}\s+(?:[eè]\s+configurato\s+con|configurato\s+con|ascolta\s+su|espone|configured\s+with|listens\s+on|exposes)\s+{_ENTITY_PHRASE}",
            re.IGNORECASE,
        ),
    ),
    (
        "SOLVES",
        False,
        re.compile(
            rf"{_ENTITY_PHRASE}\s+(?:risolve|corregge|elimina|mitiga|solves|fixes|resolves|mitigates)\s+{_ENTITY_PHRASE}",
            re.IGNORECASE,
        ),
    ),
    (
        "BLOCKS",
        False,
        re.compile(
            rf"{_ENTITY_PHRASE}\s+(?:blocca|impedisce|causa\s+fallimento\s+di|blocks|prevents|breaks)\s+{_ENTITY_PHRASE}",
            re.IGNORECASE,
        ),
    ),
    (
        "PART_OF",
        False,
        re.compile(
            rf"{_ENTITY_PHRASE}\s+(?:fa\s+parte\s+di|appartiene\s+a|[eè]\s+un\s+modulo\s+di|part\s+of|belongs\s+to|component\s+of)\s+{_ENTITY_PHRASE}",
            re.IGNORECASE,
        ),
    ),
    (
        "MODIFIES",
        False,
        re.compile(
            rf"{_ENTITY_PHRASE}\s+(?:modifica|aggiorna|scrive\s+in|modifies|updates|writes\s+to)\s+{_ENTITY_PHRASE}",
            re.IGNORECASE,
        ),
    ),
)

_LEADING_NOISE_RE = re.compile(
    r"^(?:il|lo|la|i|gli|le|un|uno|una|del|dello|della|dei|degli|delle|al|allo|alla|dal|dallo|dalla|nel|nello|nella|sul|sullo|sulla|con|per|che|anche|inoltre|quindi|poi|ora|adesso|ricorda\s+che|nota\s+che|importante|attenzione|the|a|an|our|my|this|that|also|note\s+that|remember\s+that)\s+",
    re.IGNORECASE,
)
_TRAILING_NOISE_RE = re.compile(
    r"\s+(?:per|con|senza|nel|nella|del|della|come|dove|quando|che|ma|e|o|in|on|at|for|with|from|to|by|as|that|which|because|since|while|when|if|and|or)$",
    re.IGNORECASE,
)

_BAD_ENTITY_WORDS: frozenset[str] = frozenset({
    "noi", "io", "tu", "voi", "loro", "we", "i", "you", "they", "it", "this", "that",
    "cosa", "tutto", "niente", "nulla", "qui", "ora", "adesso", "oggi", "domani", "ieri",
    "ok", "si", "sì", "no", "grazie", "perfetto", "bene", "certo", "yes", "thanks",
    "prossimo", "prima", "dopo", "sempre", "mai", "molto", "poco", "nuovo", "vecchio",
})

_DIGRESSION_HINTS: tuple[str, ...] = (
    "a proposito", "cambiando argomento", "fuori tema", "parentesi", "curiosit",
    "ricetta", "meteo", "calcio", "film", "musica", "vacanz", "caffe", "caffè",
    "by the way", "off topic", "side question", "unrelated", "weather", "recipe",
    "joke", "barzelletta", "storia divertente", "che ore sono", "saluta",
)


_TRAILING_CLAUSE_RE = re.compile(
    r"\s+(?:per|nel|nella|nello|nei|negli|nelle|su|sul|sulla|sullo|sui|sugli|sulle|con|senza|tramite|mediante|durante|quando|dove|che|poich[eé]|perch[eé]|allo\s+scopo|come|in|on|at|for|with|from|to|by|via|during|because|which|that|while|when|where|as|so)\b.*$",
    re.IGNORECASE,
)


_LEADING_LABEL_RE = re.compile(r"^[A-Za-zÀ-ÖØ-öø-ÿ][A-Za-z0-9À-ÖØ-öø-ÿ\s]{1,36}:\s+")


def clean_entity_phrase(raw: str) -> str:
    text = raw.strip(" \t\r\n.,;:!?\"'`()[]{}-–—")
    # Strip prose section prefixes like "Architettura sicurezza: AuthGateway" -> "AuthGateway"
    # while preserving config keys like "config:port=8443" or URLs/paths.
    if ": " in text and not text.startswith(("http:", "https:", "config:", "tech:")):
        stripped = _LEADING_LABEL_RE.sub("", text).strip()
        if len(stripped) >= 2:
            text = stripped
    # Cut trailing prepositional / purpose clauses (e.g. "TokenVault per la verifica" -> "TokenVault")
    cut = _TRAILING_CLAUSE_RE.sub("", text).strip(" \t.,;:!?\"'`()[]{}")
    if len(cut) >= 2:
        text = cut
    # Strip repeated leading articles / discourse connectors.
    for _ in range(4):
        nxt = _LEADING_NOISE_RE.sub("", text).strip(" \t.,;:!?\"'`()[]{}")
        if nxt == text:
            break
        text = nxt
    for _ in range(3):
        nxt = _TRAILING_NOISE_RE.sub("", text).strip(" \t.,;:!?\"'`()[]{}")
        if nxt == text:
            break
        text = nxt
    return re.sub(r"\s+", " ", text).strip(" \t.,;:!?\"'`()[]{}")


def classify_entity_type(name: str) -> EntityType:
    low = strip_accents(name.lower()).strip()
    if low in TECH_SLOTS or low in GENERIC_ALIAS_TO_SLOT:
        return "Tech"
    if _FILE_RE.search(name):
        return "File"
    if any(k in low for k in ("err_", "error", "errore", "bug", "exception", "crash", "0x", "timeout", "502", "500", "404")):
        return "Error"
    if any(k in low for k in ("service", "servizio", "gateway", "worker", "daemon", "agent", "engine", "api", "server", "broker", "proxy", "scheduler", "collector", "pipeline", "node", "cluster", "vault", "module", "modulo", "indexer", "syncer")):
        return "Service"
    if any(k in low for k in ("vincolo", "constraint", "budget", "limit", "policy", "sla")):
        return "Constraint"
    if any(k in low for k in ("port", "porta", "env", "config", "flag", "token", "key", "chiave", "cert")):
        return "Config"
    if any(k in low for k in ("progetto", "project", "sistema", "system", "app", "prism")):
        return "Goal"
    return "Concept"


def lookup_tech_slot(phrase: str) -> tuple[str, str] | None:
    """Resolve a phrase to (canonical_slot_key, canonical_display_name) if known tech."""
    low = strip_accents(phrase.lower()).strip(" .,:;!?\"'`()[]{}")
    if low in TECH_SLOTS:
        return TECH_SLOTS[low]
    # Check token-level match inside short phrase (e.g. "PostgreSQL 16", "SQLite locale")
    for token in re.split(r"[\s/,]+", low):
        if token in TECH_SLOTS:
            return TECH_SLOTS[token]
    return None


def _is_valid_entity(name: str) -> bool:
    if not name or len(name) < 2 or len(name) > 64:
        return False
    low = strip_accents(name.lower())
    if low in _BAD_ENTITY_WORDS:
        return False
    words = low.split()
    if len(words) > 4:
        return False
    if all(w in _BAD_ENTITY_WORDS or len(w) <= 1 for w in words):
        return False
    return not (len(words) > 1 and words[0].endswith("mente"))


def _is_a_name(phrase: str) -> bool:
    """AuthGateway, token_vault, api.example.com, PostgreSQL: something with a name of its own, not a piece of a sentence."""
    return lookup_tech_slot(phrase) is not None or bool(re.search(r"[A-Z0-9]|\w[_./-]\w", phrase) and len(phrase.split()) <= 3)


# ---------------------------------------------------------------------------
# Resilient JSON Repair & Multi-Syntax Memory Command Parser (7B-32B safe)
# ---------------------------------------------------------------------------
def _escape_unescaped_newlines_in_json(text: str) -> str:
    """Escape raw newlines/tabs inside JSON string literals so multiline code tool-calls parse cleanly."""
    out: list[str] = []
    in_str = False
    esc = False
    for ch in text:
        if in_str:
            if esc:
                out.append(ch)
                esc = False
            elif ch == "\\":
                out.append(ch)
                esc = True
            elif ch == '"':
                out.append(ch)
                in_str = False
            elif ch == "\n":
                out.append("\\n")
            elif ch == "\r":
                out.append("\\r")
            elif ch == "\t":
                out.append("\\t")
            else:
                out.append(ch)
        else:
            if ch == '"':
                in_str = True
            out.append(ch)
    if in_str:
        # Close truncated string literal cleanly (avoid leaving trailing lone backslash)
        if esc:
            out.pop()
        out.append('"')
    return "".join(out)


def _balance_json_delimiters(text: str) -> str:
    """Append missing closing brackets/braces outside JSON string literals."""
    stack: list[str] = []
    in_str = False
    esc = False
    for ch in text:
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            stack.append("}")
        elif ch == "[":
            stack.append("]")
        elif ch in ("}", "]") and stack and stack[-1] == ch:
            stack.pop()
    return text + "".join(reversed(stack))


def repair_and_parse_json(raw: str) -> dict[str, Any] | None:
    """Multi-stage JSON repair resilient to small quantized & reasoning local LLMs."""
    text = raw.strip()
    if not text:
        return None
    # Stage 0: Strip reasoning model <think>...</think> blocks (Qwen3/4, Inkling, Holo, DeepSeek)
    text = re.sub(r"<think>[\s\S]*?</think>", "", text, flags=re.IGNORECASE).strip()
    if "<think>" in text.lower() and "{" in text:
        # Handle unclosed <think> if JSON follows after it
        after_think = text[text.rfind("{") :]
        if after_think:
            text = after_think
    # Stage 1: Strip markdown fences
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)

    # Extract outermost JSON object if surrounded by prose, without slicing inside a truncated string literal
    start = text.find("{")
    if start < 0:
        return None
    candidate = text[start:]
    depth = 0
    in_str = False
    esc = False
    last_top_close = -1
    for idx, ch in enumerate(candidate):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                last_top_close = idx
                break
    if last_top_close >= 0:
        candidate = candidate[: last_top_close + 1]

    # Stage 2: Direct parse
    try:
        obj = json.loads(candidate)
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        pass

    # Stage 2b: Repair literal newlines / truncated string inside JSON values before balancing
    escaped_cand = _balance_json_delimiters(_escape_unescaped_newlines_in_json(candidate))
    escaped_cand = re.sub(r",\s*([}\]])", r"\1", escaped_cand)
    try:
        obj = json.loads(escaped_cand)
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        pass

    # Stage 3: Common LLM syntax fixes (trailing commas, single quotes, unquoted keys, unbalanced braces)
    fixed = _escape_unescaped_newlines_in_json(candidate)
    fixed = re.sub(r",\s*([}\]])", r"\1", fixed)
    fixed = _balance_json_delimiters(fixed)
    # Unquoted keys: { op: "memory_replace" } -> { "op": "memory_replace" }
    fixed = re.sub(r'([{,]\s*)([A-Za-z_][A-Za-z0-9_]*)(\s*:)', r'\1"\2"\3', fixed)
    # Single-quoted strings -> double-quoted strings (best-effort)
    if "'" in fixed and '"' not in fixed:
        fixed = fixed.replace("'", '"')
    else:
        fixed = re.sub(r":\s*'([^']*)'", r': "\1"', fixed)
    fixed = re.sub(r",\s*([}\]])", r"\1", fixed)

    try:
        obj = json.loads(fixed)
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        pass

    # Stage 4: Escape-aware regex key-value salvage (handles escaped quotes \" and \n properly!)
    salvaged: dict[str, Any] = {}
    kv_re = re.compile(
        r'["\']?([A-Za-z_][A-Za-z0-9_]*)["\']?\s*[:=]\s*(?:"((?:\\.|[^"\\])*)"|\'((?:\\.|[^\'\\])*)\'|(-?\d+)|(true|false))',
        re.IGNORECASE,
    )
    for m in kv_re.finditer(candidate):
        key = m.group(1)
        if m.group(2) is not None:
            try:
                val: Any = json.loads(f'"{m.group(2)}"')
            except Exception:
                val = m.group(2).replace('\\n', '\n').replace('\\t', '\t').replace('\\"', '"').replace('\\\\', '\\')
        elif m.group(3) is not None:
            val = m.group(3).replace('\\n', '\n').replace("\\'", "'")
        elif m.group(4) is not None:
            val = int(m.group(4))
        else:
            val = m.group(5).lower() == "true"
        salvaged[key] = val
    return salvaged if salvaged else None


_MEM_OP_COMMENT_RE = re.compile(r"<!--\s*MEM_OP\s*:\s*([\s\S]*?)\s*-->", re.IGNORECASE)
_MEM_OP_XML_RE = re.compile(
    r"<(memory_replace|memory_append|archival_insert|archival_search|fetch_raw_turn)([^>]*)>([\s\S]*?)</\1>",
    re.IGNORECASE,
)
_MEM_OP_JSON_RE = re.compile(
    r'\{\s*["\']?(?:op|tool|name|action)["\']?\s*:\s*["\']?(memory_replace|memory_append|archival_insert|archival_search|fetch_raw_turn)["\']?[\s\S]*?(?:\}|$)',
    re.IGNORECASE,
)

_VALID_OPS: frozenset[str] = frozenset({
    "memory_replace",
    "memory_append",
    "archival_insert",
    "archival_search",
    "fetch_raw_turn",
})


def _dict_to_command(obj: dict[str, Any], *, repaired: bool = False) -> MemoryCommand | None:
    op = str(obj.get("op") or obj.get("tool") or obj.get("name") or obj.get("action") or "").strip().lower()
    if op not in _VALID_OPS:
        return None
    raw_tid = obj.get("turn_id")
    tid: int | None = None
    if raw_tid is not None:
        try:
            tid = int(raw_tid)
        except (ValueError, TypeError):
            tid = None
    return MemoryCommand(
        op=op,  # type: ignore[arg-type]
        section=str(obj.get("section") or obj.get("block") or "project_context").strip(),
        old_text=str(obj.get("old_text") or obj.get("old") or obj.get("target") or ""),
        new_text=str(obj.get("new_text") or obj.get("new") or obj.get("content") or obj.get("text") or ""),
        query=str(obj.get("query") or obj.get("q") or ""),
        turn_id=tid,
        slot_key=str(obj["slot_key"]) if obj.get("slot_key") else None,
        repaired=repaired,
    )


def parse_memory_commands(text: str) -> list[MemoryCommand]:
    """Parse System A memory commands from HTML directives, JSON tool calls, or XML fallback."""
    commands: list[MemoryCommand] = []
    if not text:
        return commands

    # 1. Prism HTML directive convention: <!-- MEM_OP: {...} -->
    for m in _MEM_OP_COMMENT_RE.finditer(text):
        raw_json = m.group(1).strip()
        direct = True
        try:
            parsed = json.loads(raw_json)
            if not isinstance(parsed, dict):
                parsed = None
        except json.JSONDecodeError:
            direct = False
            parsed = repair_and_parse_json(raw_json)
        if parsed:
            cmd = _dict_to_command(parsed, repaired=not direct)
            if cmd:
                commands.append(cmd)

    # 2. XML tag fallback: <memory_replace section="project_context" old="SQLite">PostgreSQL</memory_replace>
    for m in _MEM_OP_XML_RE.finditer(text):
        op = m.group(1).lower()
        attrs_raw = m.group(2)
        body = m.group(3).strip()
        attrs: dict[str, Any] = {"op": op}
        for am in re.finditer(r'([A-Za-z_][A-Za-z0-9_]*)\s*=\s*["\']([^"\']*)["\']', attrs_raw):
            attrs[am.group(1)] = am.group(2)
        if op == "archival_search" and not attrs.get("query"):
            attrs["query"] = body
        elif op == "fetch_raw_turn" and not attrs.get("turn_id"):
            attrs["turn_id"] = body
        elif not attrs.get("new_text"):
            attrs["new_text"] = body
        cmd = _dict_to_command(attrs, repaired=True)
        if cmd:
            commands.append(cmd)

    # 3. Bare / fenced JSON tool calls (only if no comment commands matched to avoid duplicates)
    if not commands:
        for m in _MEM_OP_JSON_RE.finditer(text):
            raw_chunk = m.group(0)
            direct = True
            try:
                parsed = json.loads(raw_chunk)
                if not isinstance(parsed, dict):
                    parsed = None
            except json.JSONDecodeError:
                direct = False
                parsed = repair_and_parse_json(raw_chunk)
            if parsed:
                cmd = _dict_to_command(parsed, repaired=not direct)
                if cmd:
                    commands.append(cmd)

    return commands


# ---------------------------------------------------------------------------
# Dual-Path Extractor
# ---------------------------------------------------------------------------
class DualPathExtractor:
    """Fast-Path deterministic IT/EN extractor + optional async local-LLM enrichment."""

    def __init__(
        self,
        *,
        llm_endpoint: str | None = None,
        llm_model: str = "prism-local",
        llm_token: str = "",
    ) -> None:
        self.llm_endpoint = llm_endpoint.rstrip("/") if llm_endpoint else None
        self.llm_model = llm_model
        self.llm_token = llm_token

    def extract(self, text: str, *, role: str = "user") -> ExtractionResult:
        res = ExtractionResult()
        if not text or not text.strip():
            res.importance = 0.1
            return res

        text = without_blobs(text)
        low_full = strip_accents(text.lower())
        res.memory_commands = parse_memory_commands(text)
        res.modified_files = list(dict.fromkeys(_FILE_RE.findall(text)))

        prose_text, code_blocks = _split_prose_and_code(text)
        primary_file = res.modified_files[0] if res.modified_files else ""
        for cb in code_blocks:
            res.code_chunks.extend(_chunk_code_block(cb, file_path=primary_file))

        all_idents = extract_identifiers(prose_text)
        for ch in res.code_chunks:
            for ident in ch.identifiers:
                if ident not in all_idents:
                    all_idents.append(ident)
        res.identifiers = all_idents[:48]

        # Detect digression/smalltalk
        if any(h in low_full for h in _DIGRESSION_HINTS) and not res.modified_files and not res.identifiers and not code_blocks:
            res.is_digression = True

        seen_decisions: set[tuple[str, str]] = set()
        seen_triples: set[tuple[str, str, str]] = set()
        seen_entities: dict[str, ExtractedEntity] = {}

        def add_entity(name: str, etype: EntityType | None = None, alias: str | None = None) -> str:
            clean = clean_entity_phrase(name)
            tech = lookup_tech_slot(clean)
            if tech and len(clean.split()) <= 2:
                _, canonical_disp = tech
                if alias is None and clean.lower() != canonical_disp.lower():
                    alias = clean
                clean = canonical_disp
                etype = "Tech"
            if not _is_valid_entity(clean):
                return ""
            key = strip_accents(clean.lower())
            if key not in seen_entities:
                seen_entities[key] = ExtractedEntity(
                    name=clean,
                    entity_type=etype or classify_entity_type(clean),
                    aliases=[alias] if alias else [],
                )
            elif alias and alias not in seen_entities[key].aliases and alias.lower() != clean.lower():
                seen_entities[key].aliases.append(alias)
            return seen_entities[key].name

        def add_triple(
            src: str,
            rel: str,
            tgt: str,
            *,
            src_type: EntityType | None = None,
            tgt_type: EntityType | None = None,
            is_functional: bool = False,
            replaces_target: str | None = None,
            confidence: float = 0.88,
            evidence: str = "",
        ) -> None:
            s_name = add_entity(src, src_type)
            t_name = add_entity(tgt, tgt_type)
            if not s_name or not t_name or s_name.lower() == t_name.lower():
                return
            tkey = (s_name.lower(), rel, t_name.lower())
            if tkey in seen_triples:
                return
            seen_triples.add(tkey)
            res.triples.append(
                ExtractedTriple(
                    source=s_name,
                    source_type=seen_entities[strip_accents(s_name.lower())].entity_type,
                    relation=rel,
                    target=t_name,
                    target_type=seen_entities[strip_accents(t_name.lower())].entity_type,
                    is_functional=is_functional,
                    replaces_target=replaces_target,
                    confidence=confidence,
                    evidence=evidence[:220],
                )
            )

        def add_decision(dec: ExtractedDecision) -> None:
            dk = (dec.fact_key.lower(), dec.value.lower())
            if dk in seen_decisions:
                return
            seen_decisions.add(dk)
            res.decisions.append(dec)

        sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(prose_text) if s.strip()]
        is_question_turn = prose_text.strip().endswith("?") and len(sentences) == 1

        for sentence in sentences:
            s_clean = sentence.strip()
            s_is_question = s_clean.endswith("?")

            # 1. Goal extraction
            if not s_is_question:
                gm = _GOAL_RE.search(s_clean)
                if gm:
                    res.goal_update = gm.group(1).strip(" .")
                elif res.goal_update is None:
                    gvm = _GOAL_VERB_RE.search(s_clean)
                    if gvm:
                        res.goal_update = gvm.group(1).strip(" .")

            # 2. Constraints extraction (skip superseding transition sentences so old tech isn't pinned as a constraint)
            spoken = _spoken_changes(s_clean) if role == "user" and not s_is_question else []
            is_transition_sentence = bool(spoken) or any(pat.search(s_clean) for pat in _TRANSITION_PATTERNS)
            if not s_is_question and not is_transition_sentence:
                cm = _CONSTRAINT_RE.search(s_clean)
                if cm:
                    c_text = cm.group(1).strip(" .")
                    if len(c_text) >= 6:
                        res.constraints.append(ExtractedConstraint(text=c_text, action="add"))
                else:
                    cim = _CONSTRAINT_IMPERATIVE_RE.search(s_clean)
                    if cim and role == "user":
                        c_text = cim.group(1).strip(" .")
                        if len(c_text) >= 12 and not any(c.text.lower() == c_text.lower() for c in res.constraints):
                            res.constraints.append(ExtractedConstraint(text=c_text, action="add"))

            # 3. Remaining & Completed steps
            if not s_is_question:
                sm = _STEP_RE.search(s_clean)
                if sm:
                    step_txt = sm.group(1).strip(" .")
                    if step_txt:
                        res.remaining_steps.append(step_txt)
                dm = _STEP_DONE_RE.search(s_clean)
                if dm:
                    done_txt = dm.group(1).strip(" .")
                    if done_txt:
                        res.completed_steps.append(done_txt)

            # 4. Explicit Superseding Transitions (highest precision!)
            transition_matched_targets: set[str] = set()
            if not s_is_question:
                strict = [tm.group(1, 2) for pat in _TRANSITION_PATTERNS for tm in pat.finditer(s_clean)]
                for before, after in [change for change in spoken if change[0]] or strict:
                    old_raw = clean_entity_phrase(before)
                    new_raw = clean_entity_phrase(after)
                    if not old_raw or not new_raw or old_raw.lower() == new_raw.lower():
                        continue
                    old_tech = lookup_tech_slot(old_raw)
                    new_tech = lookup_tech_slot(new_raw)
                    slot_key = (
                        (new_tech[0] if new_tech else None)
                        or (old_tech[0] if old_tech else None)
                        or f"choice:{strip_accents(old_raw.lower()).replace(' ', '_')}"
                    )
                    old_disp = old_tech[1] if old_tech else old_raw
                    new_disp = new_tech[1] if new_tech else new_raw
                    transition_matched_targets.add(new_disp.lower())
                    transition_matched_targets.add(old_disp.lower())
                    add_decision(
                        ExtractedDecision(
                            fact_key=slot_key,
                            subject="Project",
                            predicate=SLOT_RELATIONS.get(slot_key, "USES"),
                            value=new_disp,
                            replaces_value=old_disp,
                            confidence=0.96,
                            evidence=s_clean,
                        )
                    )
                    rel_name = SLOT_RELATIONS.get(slot_key, "USES")
                    add_triple(
                        "Project",
                        rel_name,
                        new_disp,
                        src_type="Goal",
                        tgt_type="Tech" if new_tech else None,
                        is_functional=True,
                        replaces_target=old_disp,
                        confidence=0.96,
                        evidence=s_clean,
                    )
                    add_triple(
                        old_disp,
                        "REPLACED_BY",
                        new_disp,
                        src_type="Tech" if old_tech else None,
                        tgt_type="Tech" if new_tech else None,
                        is_functional=True,
                        confidence=0.96,
                        evidence=s_clean,
                    )

            # 5. Direct Technology/Architecture Adoption ("usiamo SQLite", "passiamo a PostgreSQL")
            if not s_is_question:
                for adopted in [*(am.group(1) for am in _ADOPT_RE.finditer(s_clean)), *(after for before, after in spoken if not before)]:
                    cand_raw = clean_entity_phrase(adopted)
                    if not cand_raw:
                        continue
                    tech = lookup_tech_slot(cand_raw)
                    if tech:
                        slot_key, disp = tech
                        if disp.lower() in transition_matched_targets:
                            continue
                        rel_name = SLOT_RELATIONS.get(slot_key, "USES")
                        add_decision(
                            ExtractedDecision(
                                fact_key=slot_key,
                                subject="Project",
                                predicate=rel_name,
                                value=disp,
                                confidence=0.92,
                                evidence=s_clean,
                            )
                        )
                        add_triple(
                            "Project",
                            rel_name,
                            disp,
                            src_type="Goal",
                            tgt_type="Tech",
                            is_functional=True,
                            confidence=0.92,
                            evidence=s_clean,
                        )
                # 5b. Open-domain scoped adoption ("per la pavimentazione di Piazza_Nord usiamo Porfido_Grigio")
                for sm in _SCOPED_ADOPT_RE.finditer(s_clean):
                    scope_word = strip_accents(sm.group(1).lower()).strip(" _-")
                    val_raw = clean_entity_phrase(sm.group(2))
                    if not val_raw or len(val_raw) < 3 or lookup_tech_slot(val_raw) is not None:
                        continue
                    if val_raw.lower() in transition_matched_targets or val_raw.lower() in _BAD_ENTITY_WORDS:
                        continue
                    slot_key = f"domain:{scope_word}"
                    rel_name = f"USES_{scope_word.upper()}"
                    add_decision(
                        ExtractedDecision(
                            fact_key=slot_key,
                            subject="Project",
                            predicate=rel_name,
                            value=val_raw,
                            confidence=0.90,
                            evidence=s_clean,
                        )
                    )
                    add_triple(
                        "Project",
                        rel_name,
                        val_raw,
                        src_type="Goal",
                        tgt_type="Concept",
                        is_functional=True,
                        confidence=0.90,
                        evidence=s_clean,
                    )

            # 6. Numeric Config Decisions (port, budget, timeout, latency, retention)
            if not s_is_question:
                for cfg_key, cfg_pat in _CONFIG_PATTERNS:
                    for cm in cfg_pat.finditer(s_clean):
                        if _REFUSED_RE.search(s_clean[: cm.start()]):
                            continue
                        val = cm.group(1).strip()
                        add_decision(
                            ExtractedDecision(
                                fact_key=cfg_key,
                                subject="Project",
                                predicate=f"SET_{cfg_key.split(':', 1)[1].upper()}",
                                value=val,
                                confidence=0.9,
                                evidence=s_clean,
                            )
                        )

            # 6b. Explicit remember/naming/personal notes (IT + EN)
            if not s_is_question and role == "user":
                rm_note = _REMEMBER_NOTE_RE.search(s_clean)
                if rm_note:
                    note_text = rm_note.group(1).strip(" .")
                    if len(note_text) >= 6:
                        res.constraints.append(ExtractedConstraint(text=note_text, action="add"))
                        add_triple("User", "NOTED", note_text[:60], src_type="Goal", tgt_type="Concept", evidence=s_clean)
                um = _USER_IDENTITY_RE.search(s_clean)
                if um:
                    uname = clean_entity_phrase(um.group(1))
                    if uname and len(uname) >= 2:
                        add_decision(
                            ExtractedDecision(
                                fact_key="user:name",
                                subject="User",
                                predicate="NAMED",
                                value=uname,
                                confidence=0.95,
                                evidence=s_clean,
                            )
                        )
                        add_triple("User", "NAMED", uname, src_type="Goal", tgt_type="Concept", is_functional=True, evidence=s_clean)
                for nm in _NAMED_ENTITY_RE.finditer(s_clean):
                    subj = clean_entity_phrase(nm.group(1))
                    val = nm.group(2).strip(" .,;:!?\"'`")
                    if subj and val and len(val) >= 2 and subj.lower() not in _BAD_ENTITY_WORDS:
                        fk = f"name:{strip_accents(subj.lower())}"
                        add_decision(
                            ExtractedDecision(
                                fact_key=fk,
                                subject=subj,
                                predicate="NAMED",
                                value=val,
                                confidence=0.92,
                                evidence=s_clean,
                            )
                        )
                        add_triple(subj, "NAMED", val, src_type="Service", tgt_type="Config", is_functional=True, evidence=s_clean)
                for fm in _FQDN_RE.finditer(s_clean):
                    fqdn = fm.group(1).lower()
                    if not fqdn.endswith((".py", ".ts", ".tsx", ".js", ".rs", ".md", ".json", ".yaml", ".yml", ".txt", ".gguf", ".exe")):
                        add_entity(fqdn, "Config")

            # 7. Typed Binary Relations (for Multi-Hop Active Graph Memory)
            if not s_is_question:
                for rel_name, is_func, rpat in _RELATION_PATTERNS:
                    for rm in rpat.finditer(s_clean):
                        src_raw = clean_entity_phrase(rm.group(1))
                        tgt_raw = clean_entity_phrase(rm.group(2))
                        if not _is_valid_entity(src_raw) or not _is_valid_entity(tgt_raw):
                            continue
                        if role == "assistant" and not (_is_a_name(src_raw) and _is_a_name(tgt_raw)):
                            continue  # its explanations are full of verbs that link nothing
                        # Avoid swallowing full transition phrases already captured cleanly
                        if any(k in src_raw.lower() for k in ("passiamo", "sostituiamo", "migriamo", "abbandoniamo")):
                            continue
                        add_triple(
                            src_raw,
                            rel_name,
                            tgt_raw,
                            is_functional=is_func,
                            confidence=0.88,
                            evidence=s_clean,
                        )

            # 8. Standalone known tech & file entities mentioned (including alias detection)
            for fname in _FILE_RE.findall(s_clean):
                add_entity(fname, "File")
            for ident in extract_identifiers(s_clean):
                if ident.upper().startswith(("ERR_", "ERROR_", "E_")):
                    add_entity(ident, "Error")

            # Check known tech mentions even in questions (useful for anchor extraction)
            for tok in re.findall(r"[A-Za-z0-9_.+#-]+", s_clean):
                clean_tok = tok.strip(".,;:!?\"'`()[]{}")
                tech = lookup_tech_slot(clean_tok)
                if tech:
                    add_entity(tech[1], "Tech", alias=clean_tok if clean_tok.lower() != tech[1].lower() else None)

        res.entities = list(seen_entities.values())

        # Compute cognitive salience / importance in [0.15, 1.0]
        score = 0.25 if res.is_digression else 0.42
        if res.goal_update:
            score += 0.35
        if res.constraints:
            score += 0.28
        if res.decisions:
            score += 0.30
            if any(d.replaces_value for d in res.decisions):
                score += 0.12
        if res.triples:
            score += min(0.25, 0.08 * len(res.triples))
        if res.modified_files:
            score += 0.15
        if res.identifiers:
            score += 0.15
        if is_question_turn and not res.decisions and not res.constraints:
            score = min(score, 0.48)
        if role == "assistant" and not res.decisions and not res.triples and not res.modified_files:
            score *= 0.78
        if role == "user" and _states_something_lasting(prose_text):
            score = max(score, 0.62)
        res.importance = round(max(0.12, min(1.0, score)), 3)
        return res

    def extract_query_anchors(self, query: str) -> list[str]:
        """Fast anchor candidate extraction from a user query (handles questions cleanly)."""
        anchors: list[str] = []
        seen: set[str] = set()

        def push(val: str) -> None:
            clean = clean_entity_phrase(val)
            if not clean or len(clean) < 2:
                return
            key = strip_accents(clean.lower())
            if key not in seen:
                seen.add(key)
                anchors.append(clean)

        # 1. Exact identifiers & files
        for ident in extract_identifiers(query):
            push(ident)
        for fname in _FILE_RE.findall(query):
            push(fname)

        # 2. Known tech & generic slot aliases
        low = strip_accents(query.lower())
        for alias in sorted(GENERIC_ALIAS_TO_SLOT, key=len, reverse=True):
            if re.search(rf"\b{re.escape(alias)}\b", low):
                push(alias)
        for tok in re.findall(r"[A-Za-z0-9_.+#-]+", query):
            tech = lookup_tech_slot(tok)
            if tech:
                push(tech[1])

        # 3. Capitalized / multi-word proper technical terms (e.g., "AuthGateway", "BillingWorker", "VaultService")
        for m in re.finditer(r"\b([A-Z][A-Za-z0-9_-]{2,}(?:\s+[A-Z][A-Za-z0-9_-]{2,}){0,2})\b", query):
            cand = m.group(1)
            if strip_accents(cand.lower()) not in _BAD_ENTITY_WORDS:
                push(cand)

        # 4. Quoted terms
        for m in re.finditer(r'["\'`]([^"\'`]{2,48})["\'`]', query):
            push(m.group(1))

        # 5. Significant content tokens (fallback)
        for raw in re.findall(r"[A-Za-z0-9_À-ÖØ-öø-ÿ]{3,}", query):
            low_w = strip_accents(raw.lower())
            if low_w not in _BAD_ENTITY_WORDS and low_w not in {
                "quale", "quali", "come", "dove", "quando", "perche", "cosa", "siamo", "eravamo",
                "dobbiamo", "abbiamo", "usiamo", "usavamo", "punto", "stato", "attuale", "ancora",
                "rispettare", "what", "which", "where", "when", "does", "with", "from", "that",
                "this", "have", "were", "still", "need", "about", "status", "currently",
            }:
                push(raw)

        return anchors[:14]

    def enrich_with_llm(self, text: str, base: ExtractionResult, *, timeout_s: float = 8.0) -> ExtractionResult:
        """Optional Path-2 background LLM enrichment with strict JSON repair & fallback."""
        if not self.llm_endpoint or len(text.strip()) < 24:
            return base
        prompt = (
            "Extract structured facts from the message below as a single compact JSON object with keys: "
            '{"goal": str|null, "decisions": [{"slot": str, "value": str, "replaces": str|null}], '
            '"triples": [{"source": str, "relation": str, "target": str}]}. '
            "Reply ONLY with JSON.\n\nMessage:\n" + text[:1500]
        )
        payload = json.dumps({
            "model": self.llm_model,
            "messages": [
                {"role": "system", "content": "You are a strict JSON information extractor."},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.0,
            "max_tokens": 256,
            "stream": False,
        }).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.llm_token:
            headers["Authorization"] = f"Bearer {self.llm_token}"
        try:
            req = UrlRequest(f"{self.llm_endpoint}/v1/chat/completions", data=payload, headers=headers, method="POST")
            with urlopen(req, timeout=timeout_s) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            content = body["choices"][0]["message"]["content"]
            parsed = repair_and_parse_json(content)
            if not parsed:
                return base
            if not base.goal_update and isinstance(parsed.get("goal"), str) and len(parsed["goal"].strip()) > 6:
                base.goal_update = parsed["goal"].strip()
            existing_triples = {(t.source.lower(), t.relation.upper(), t.target.lower()) for t in base.triples}
            for raw_t in parsed.get("triples") or []:
                if not isinstance(raw_t, dict):
                    continue
                src = clean_entity_phrase(str(raw_t.get("source", "")))
                rel = re.sub(r"[^A-Z0-9_]", "_", str(raw_t.get("relation", "")).upper()).strip("_")
                tgt = clean_entity_phrase(str(raw_t.get("target", "")))
                if _is_valid_entity(src) and _is_valid_entity(tgt) and rel and (src.lower(), rel, tgt.lower()) not in existing_triples:
                    existing_triples.add((src.lower(), rel, tgt.lower()))
                    base.triples.append(
                        ExtractedTriple(
                            source=src,
                            source_type=classify_entity_type(src),
                            relation=rel,
                            target=tgt,
                            target_type=classify_entity_type(tgt),
                            confidence=0.78,
                            evidence=text[:180],
                        )
                    )
        except Exception:
            # Never allow optional LLM enrichment to break the Write-Path!
            return base
        return base
