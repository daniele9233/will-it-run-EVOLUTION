"""Unified Monster Benchmark Suite for Kikkoderiso Prism.

Unifies deterministic Arena reliability testing, multi-step Tool Calling & Computer Use,
scalable Long-Context stress tests (8K-128K), real Code/SQL execution, Enterprise Document
auditing, headless Blender 5.x/4.x 3-angle 3D modeling, and live Node.js-verified Three.js
interactive 3D rendering into a single local-first, zero-LM-Studio suite.
"""

from __future__ import annotations

SUITE_VERSION = "1.0.0"

from .models import (
    PACK_INFO,
    PILLAR_INFO,
    BenchCompareReq,
    BenchExecuteReq,
    BenchModelSpec,
    BenchSessionCreateReq,
    BenchVoteReq,
    PackId,
    PillarId,
)
from .service import BenchSuiteService

__all__ = [
    "SUITE_VERSION",
    "PACK_INFO",
    "PILLAR_INFO",
    "PackId",
    "PillarId",
    "BenchModelSpec",
    "BenchSessionCreateReq",
    "BenchExecuteReq",
    "BenchVoteReq",
    "BenchCompareReq",
    "BenchSuiteService",
]
