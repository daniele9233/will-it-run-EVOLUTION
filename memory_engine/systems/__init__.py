"""Memory system implementations (Strategy Pattern backends for MemoryEngine)."""

from .system_a_vcm import VirtualContextMemorySystem
from .system_b_hybrid import HybridEpisodicSemanticSystem
from .system_c_graph import ActiveGraphMemorySystem
from .system_d_hybrid_bc import HybridBCMemorySystem

__all__ = [
    "ActiveGraphMemorySystem",
    "HybridBCMemorySystem",
    "HybridEpisodicSemanticSystem",
    "VirtualContextMemorySystem",
]
