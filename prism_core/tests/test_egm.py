"""Tests for Elephant-Goldfish Model (EGM): Spec-First Elephant + Zero-Memory Goldfish + Drift Audit."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

from prism_core.egm import (
    build_elephant_messages,
    build_goldfish_messages,
    extract_workspace_code_facts,
    parse_goldfish_review,
    run_egm_pipeline,
)


class TestEgmMode(unittest.TestCase):
    def test_goldfish_messages_have_zero_chat_history(self) -> None:
        secret_history = "CONVERSATION_BIAS_MARKER_999"
        el = build_elephant_messages(
            user_request="Aggiungi endpoint /v1/demo",
            memory_context=secret_history,
            workspace_inventory="prism_core/routes.py",
        )
        self.assertIn(secret_history, el[1]["content"])

        gf = build_goldfish_messages(spec_md="## Obiettivo\nAggiungi /v1/demo con auth Bearer.")
        self.assertEqual(len(gf), 2)
        self.assertNotIn(secret_history, gf[0]["content"])
        self.assertNotIn(secret_history, gf[1]["content"])
        self.assertIn("memoria zero", gf[0]["content"].lower())

    def test_run_egm_pipeline_two_passes_and_handoff(self) -> None:
        calls: list[list[dict[str, Any]]] = []

        def fake_llm(msgs: list[dict[str, Any]]) -> dict[str, Any]:
            calls.append(msgs)
            idx = len(calls)
            if idx == 1:
                return {
                    "content": "## Obiettivo e Invarianti\nCreare cache LRU.\n## File e Contratti Coinvolti\ncache.py",
                    "prompt_tokens": 110,
                    "completion_tokens": 60,
                    "cost_usd": 0.0,
                }
            if idx == 2:
                return {
                    "content": json.dumps(
                        {
                            "verdict": "revise",
                            "score": 74,
                            "blind_spots": ["Manca thread-safety con Lock"],
                            "missing_edge_cases": ["Capacità <= 0"],
                            "ambiguities": [],
                            "concrete_fixes": ["Proteggere get/put con threading.RLock"],
                        }
                    ),
                    "prompt_tokens": 90,
                    "completion_tokens": 45,
                    "cost_usd": 0.0,
                }
            return {
                "content": "<think>checking</think>"
                + json.dumps(
                    {
                        "verdict": "approve",
                        "score": 92,
                        "blind_spots": [],
                        "missing_edge_cases": ["Chiavi non hashabili"],
                        "ambiguities": [],
                        "concrete_fixes": ["Validare capacity >= 1"],
                    }
                ),
                "prompt_tokens": 95,
                "completion_tokens": 40,
                "cost_usd": 0.0,
            }

        rep = run_egm_pipeline(
            fake_llm,
            user_request="Implementa cache LRU",
            memory_context="MEMORIA_SEGRETA_CHAT_42",
            passes=2,
        )
        self.assertTrue(rep["ok"])
        self.assertEqual(len(calls), 3)  # 1 Elephant + 2 stateless Goldfish passes
        # Goldfish passes MUST NOT contain chat memory marker
        self.assertNotIn("MEMORIA_SEGRETA_CHAT_42", json.dumps(calls[1]))
        self.assertNotIn("MEMORIA_SEGRETA_CHAT_42", json.dumps(calls[2]))
        self.assertEqual(rep["verdict"], "revise")
        self.assertEqual(rep["score"], 83)
        self.assertIn("threading.RLock", rep["handoff_block"])
        self.assertIn("Capacità <= 0", rep["handoff_block"])

    def test_parse_goldfish_review_fallback_on_non_json(self) -> None:
        rv = parse_goldfish_review("Tutto ok ma controlla timeout", perspective="spec_audit")
        self.assertEqual(rv["verdict"], "approve")
        self.assertIn("timeout", rv["raw_fallback"])

    def test_extract_workspace_code_facts_detects_version_drift(self) -> None:
        with tempfile.TemporaryDirectory(prefix="prism_egm_drift_") as td:
            root = Path(td)
            (root / "desktop" / "src-tauri").mkdir(parents=True)
            (root / "desktop" / "package.json").write_text('{"version": "0.7.1"}', encoding="utf-8")
            (root / "desktop" / "src-tauri" / "Cargo.toml").write_text('[package]\nversion = "0.7.0"\n', encoding="utf-8")
            (root / "README.md").write_text("# Demo v0.7.0\n", encoding="utf-8")
            rep = extract_workspace_code_facts(root)
            self.assertEqual(rep["status"], "drift_detected")
            kinds = {f["kind"] for f in rep["findings"]}
            self.assertIn("version_mismatch", kinds)


if __name__ == "__main__":
    unittest.main(verbosity=2)
