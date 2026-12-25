"""The agent knows its way around a project: what each file defines and who uses it."""

from __future__ import annotations

import os
import re
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from memory_engine.server import create_app
from prism_core import code_map
from prism_core.code_map import CodeMap, for_project
from prism_core.tools import classify_tool, execute_workspace_tool, get_openai_tool_schemas


def _write(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return root


@pytest.fixture
def shop(tmp_path: Path) -> Path:
    return _write(tmp_path / "shop", {
        "shop/cart.py": "from shop.tax import vat_for\n\n\nclass Cart:\n    pass\n\n\ndef cart_total(items):\n    return sum(items) + vat_for(items)\n",
        "shop/tax.py": "RATE = 0.22\n\n\ndef vat_for(items):\n    # rounding follows the Italian rules\n    return sum(items) * RATE\n",
        "web/src/checkout.ts": "import { cartTotal } from './api';\n\nexport function renderCheckout() {\n  return cartTotal();\n}\n",
        "web/src/api.ts": "export const cartTotal = async () => fetch('/cart');\n",
        "src/main.rs": "pub async fn start_server(port: u16) {\n    listen(port);\n}\n",
        "tests/test_cart.py": "from shop.cart import cart_total\n\n\ndef test_cart_total():\n    assert cart_total([1]) == 1.22\n",
        "README.md": "# Shop\n\n## How to install\n\nRun it.\n",
    })


def _files(found: list[dict[str, Any]]) -> list[str]:
    return [entry["path"] for entry in found]


def test_finds_where_something_is_done_from_plain_words(shop: Path) -> None:
    best = CodeMap(shop).search("compute vat tax")[0]
    assert best["path"] == "shop/tax.py"
    assert ("vat_for", 4) in [(symbol["name"], symbol["line"]) for symbol in best["symbols"]]


def test_words_match_names_written_in_any_style(shop: Path) -> None:
    atlas = CodeMap(shop)
    assert _files(atlas.search("render checkout"))[0] == "web/src/checkout.ts"
    assert _files(atlas.search("start server port"))[0] == "src/main.rs"
    assert _files(atlas.search("install"))[0] == "README.md"


@pytest.mark.parametrize(("name", "text", "symbol"), [
    ("Cart.java", "public class Cart {\n    public List<Item> readStock(int id) {\n        if (id > 0) {\n        }\n    }\n}\n", ("readStock", 2)),
    ("Cart.cs", "namespace Shop;\n\npublic async Task<int> ReadStock(int id)\n{\n}\n", ("ReadStock", 3)),
    ("cart.c", "#include <stdio.h>\n\nstatic int read_stock(int id) {\n    return id;\n}\n", ("read_stock", 3)),
    ("cart.cpp", "void Cart::readStock(int id) {\n    while (id) {\n    }\n}\n", ("Cart::readStock", 1)),
    ("cart.go", "package shop\n\nfunc (c *Cart) ReadStock(id int) int {\n}\n", ("ReadStock", 3)),
    ("Cart.kt", "class Cart {\n    suspend fun x() {}\n    fun readStock(id: Int) = id\n}\n", ("readStock", 3)),
    ("Cart.swift", "struct Cart {\n    func readStock(id: Int) -> Int { id }\n}\n", ("readStock", 2)),
    ("cart.php", "<?php\nclass Cart {\n    public function readStock($id) {\n    }\n}\n", ("readStock", 3)),
    ("cart.rb", "class Cart\n  def self.read_stock(id)\n  end\nend\n", ("read_stock", 2)),
    ("cart.ts", "class Cart {\n  private async readStock(id: number): Promise<void> {\n    for (const x of y) {\n    }\n  }\n}\n", ("readStock", 2)),
    ("cart.py", "class Cart:\n    async def read_stock(self):\n        pass\n", ("read_stock", 2)),
    ("limits.py", "import os\nREAD_STOCK_LIMIT: int = 5\n", ("READ_STOCK_LIMIT", 2)),
])
def test_knows_the_common_languages(tmp_path: Path, name: str, text: str, symbol: tuple[str, int]) -> None:
    found = CodeMap(_write(tmp_path / "one", {name: text})).search("read stock")[0]["symbols"]
    assert symbol in [(entry["name"], entry["line"]) for entry in found]
    assert not {"if", "while", "for"} & {entry["name"] for entry in found}


def test_an_exact_name_comes_first_and_the_real_code_before_its_tests(shop: Path) -> None:
    found = _files(CodeMap(shop).search("cart_total"))
    assert found[0] == "shop/cart.py" and "tests/test_cart.py" in found


def test_says_who_uses_it(shop: Path) -> None:
    best = CodeMap(shop).search("cart_total")[0]
    total = next(symbol for symbol in best["symbols"] if symbol["name"] == "cart_total")
    assert total["used_by"] == ["tests/test_cart.py"]


def test_no_match_gives_nothing(shop: Path) -> None:
    assert CodeMap(shop).search("zanzibar") == []
    assert CodeMap(shop).search("  ") == []


def test_follows_edits_new_files_and_deletions(shop: Path) -> None:
    atlas = CodeMap(shop)
    assert atlas.search("refund") == []
    _write(shop, {"shop/refund.py": "def refund_order(order):\n    return order\n"})
    assert _files(atlas.search("refund order"))[0] == "shop/refund.py"

    changed = shop / "shop/refund.py"
    changed.write_text("\n\ndef give_money_back(order):\n    return order\n", encoding="utf-8")
    os.utime(changed, (time.time() + 5, time.time() + 5))
    best = atlas.search("give money back")[0]
    assert [(symbol["name"], symbol["line"]) for symbol in best["symbols"]] == [("give_money_back", 3)]

    changed.unlink()
    assert "shop/refund.py" not in _files(atlas.search("refund give money back"))


def test_unchanged_files_are_not_read_again(shop: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    atlas = CodeMap(shop)
    atlas.search("cart")
    read: list[Path] = []
    original = Path.read_bytes
    monkeypatch.setattr(Path, "read_bytes", lambda self: read.append(self) or original(self))
    atlas.search("cart")
    assert read == []


def test_leaves_out_what_the_project_does_not_own(shop: Path) -> None:
    _write(shop, {
        ".gitignore": "/private/\n*.gen.ts\n!keep.gen.ts\n",
        "node_modules/lib/index.js": "function zebra() {}\n",
        "dist/bundle.js": "function zebra() {}\n",
        ".venv/lib/z.py": "def zebra(): pass\n",
        "private/z.py": "def zebra(): pass\n",
        "web/z.gen.ts": "export function zebra() {}\n",
        "web/keep.gen.ts": "export function zebra() {}\n",
        "package-lock.json": '{"zebra": 1}\n',
        ".env": "ZEBRA=1\n",
        "big.py": "def zebra(): pass\n" + "x = 1\n" * 100_000,
        "min.js": "function zebra(){}" + "a" * 6000,
    })
    (shop / "blob.py").write_bytes(b"def zebra(): pass\n\x00\x01")
    assert _files(CodeMap(shop).search("zebra")) == ["web/keep.gen.ts"]


def test_a_huge_project_is_mapped_only_in_part(shop: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(code_map, "MAX_FILES", 3)
    atlas = CodeMap(shop)
    atlas.refresh()
    assert atlas.file_count == 3
    assert atlas.partial is True


def test_the_same_project_shares_one_map(shop: Path) -> None:
    assert for_project(shop) is for_project(Path(str(shop) + os.sep))


def test_the_map_is_a_graph_of_files(shop: Path) -> None:
    drawn = CodeMap(shop).graph()
    names = {node["path"] for node in drawn["nodes"]}
    assert {"shop/cart.py", "shop/tax.py", "web/src/checkout.ts", "web/src/api.ts"} <= names
    links = {(edge["source"], edge["target"]) for edge in drawn["edges"]}
    assert ("shop/cart.py", "shop/tax.py") in links
    assert ("web/src/checkout.ts", "web/src/api.ts") in links
    assert ("shop/tax.py", "shop/cart.py") not in links


def test_the_graph_keeps_the_most_connected_files(tmp_path: Path) -> None:
    root = _write(tmp_path / "many", {f"m{i}.py": f"from core import the_heart\n\n\ndef part_{i}(): return the_heart()\n" for i in range(30)}
                  | {"core.py": "def the_heart(): return 1\n", "alone.py": "def nobody_calls(): return 1\n"})
    drawn = CodeMap(root).graph(limit=10)
    names = [node["path"] for node in drawn["nodes"]]
    assert len(names) == 10 and "core.py" in names and "alone.py" not in names
    assert all(edge["source"] in names and edge["target"] in names for edge in drawn["edges"])


# --- the tool the model calls -------------------------------------------------------------------------------------


def test_the_agent_gets_places_it_can_open_directly(shop: Path) -> None:
    result = execute_workspace_tool("find_code", {"query": "vat"}, workspace=shop)
    assert result.ok
    assert result.output.splitlines()[0].startswith("shop/tax.py")
    assert "4: def vat_for(items):" in result.output
    assert "shop/cart.py" in result.output  # who uses it


def test_the_best_matches_come_with_their_code(shop: Path) -> None:
    long = "def long_report():\n" + "".join(f"    step_{n}()\n" for n in range(200)) + "\n\ndef next_one():\n    pass\n"
    _write(shop, {"shop/report.py": long})
    output = execute_workspace_tool("find_code", {"query": "vat"}, workspace=shop).output
    assert "return sum(items) * RATE" in output and "shop/tax.py:4" in output
    code = CodeMap(shop).search("long report")[0]["code"]
    assert code.startswith("def long_report():") and "step_20()" in code
    assert "step_100()" not in code and "next_one" not in code


def test_only_the_first_files_carry_their_code(shop: Path) -> None:
    _write(shop, {f"shop/stock_{n}.py": f"def read_stock_{n}():\n    return {n}\n" for n in range(6)})
    found = CodeMap(shop).search("read stock")
    assert len(found) == 6
    assert [bool(entry.get("code")) for entry in found] == [True, True, False, False, False, False]


def test_a_file_can_be_opened_at_a_line(shop: Path) -> None:
    _write(shop, {"big.py": "".join(f"value_{n} = {n}\n" for n in range(1, 9001))})
    output = execute_workspace_tool("read_file", {"path": "big.py", "line": 7000}, workspace=shop).output
    assert output.startswith("value_7000 = 7000\nvalue_7001 = 7001\n")
    after = int(re.search(r"offset=(\d+)", output)[1])
    assert execute_workspace_tool("read_file", {"path": "big.py", "offset": after}, workspace=shop).output.split("\n... [")[0] in (
        (shop / "big.py").read_text(encoding="utf-8"))
    beyond = execute_workspace_tool("read_file", {"path": "big.py", "line": 9999}, workspace=shop)
    assert not beyond.ok and "9000" in beyond.output
    assert execute_workspace_tool("read_file", {"path": "big.py", "line": 1}, workspace=shop).output.startswith("value_1 = 1\n")
    offered = {tool["function"]["name"]: tool["function"] for tool in get_openai_tool_schemas()}
    assert "line" in offered["read_file"]["parameters"]["properties"]


def test_a_whole_drive_does_not_stop_the_chat(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(code_map, "MAX_FOLDERS", 5)
    atlas = CodeMap(_write(tmp_path / "drive", {f"folder_{n:02}/part.py": f"def part_{n}(): pass\n" for n in range(20)}))
    atlas.refresh()
    assert atlas.partial and 0 < atlas.file_count <= 5


def test_the_tool_only_reads_and_never_asks(shop: Path) -> None:
    risk = classify_tool("find_code", {"query": "vat"})
    assert (risk.risk, risk.requires_approval) == ("low", False)


def test_the_tool_says_what_to_do_when_nothing_matches(shop: Path) -> None:
    result = execute_workspace_tool("find_code", {"query": "zanzibar"}, workspace=shop)
    assert result.ok and "grep" in result.output
    assert not execute_workspace_tool("find_code", {"query": " "}, workspace=shop).ok


def test_secrets_in_the_code_stay_hidden(shop: Path) -> None:
    _write(shop, {"conf.py": "def payments_key(value='sk-abcdefghijklmnopqrstuvwxyz0123456789'): return value\n"})
    assert "abcdefghijklmnopqrstuvwxyz" not in execute_workspace_tool("find_code", {"query": "payments key"}, workspace=shop).output


def test_the_model_is_offered_the_tool() -> None:
    assert "find_code" in [tool["function"]["name"] for tool in get_openai_tool_schemas()]


# --- the graph the person sees ------------------------------------------------------------------------------------


def test_the_project_graph_shows_files_and_memories_together(shop: Path, tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "memory.sqlite3")
    with TestClient(app) as client:
        where = {"session_id": "chat-1", "project_key": f"folder:{shop}"}
        client.post("/v1/memory/ingest", json={**where, "turn_id": 1, "role": "user", "background": False,
                                               "content": "Per il database usiamo PostgreSQL. Correggi il bug nel file shop/cart.py"})
        event = client.get("/v1/memory/graph", params=where).json()
        labels = {node["label"]: node for node in event["nodes"]}
        assert "PostgreSQL" in labels
        assert labels["tax.py"]["canonical_name"] == "shop/tax.py"
        ids = [node["id"] for node in event["nodes"]]
        assert len(ids) == len(set(ids))
        assert all(edge["source_id"] in ids and edge["target_id"] in ids for edge in event["edges"])
        assert len({edge["id"] for edge in event["edges"]}) == len(event["edges"])
        # the file named in chat is the same dot as the file in the code, not a second one
        assert [node["canonical_name"] for node in event["nodes"]].count("shop/cart.py") == 1
        assert labels["cart.py"]["id"] > 0 and labels["cart.py"]["entity_type"] == "Code" and "cart_total" in labels["cart.py"]["summary"]
        assert "MODIFIES" not in {edge["relation_type"] for edge in event["edges"]}  # only named, not changed

        client.post("/v1/memory/retrieve", json={**where, "query": "Quale database usiamo?"})
        lit = client.get("/v1/memory/graph", params=where).json()
        assert "tax.py" in {node["label"] for node in lit["nodes"]}
        assert labels["PostgreSQL"]["id"] in lit["anchor_node_ids"] + lit["retrieved_node_ids"]
    app.state.pool.shutdown()


def test_a_file_named_in_two_ways_is_one_dot(shop: Path, tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "memory.sqlite3")
    with TestClient(app) as client:
        where = {"session_id": "chat-1", "project_key": f"folder:{shop}"}
        for turn, name in enumerate(["shop/cart.py", "cart.py", "shop\\cart.py"], 1):
            client.post("/v1/memory/ingest", json={**where, "turn_id": turn, "role": "user", "background": False, "content": f"Guarda il file {name} adesso"})
        event = client.get("/v1/memory/graph", params=where).json()
        assert [node["label"] for node in event["nodes"]].count("cart.py") == 1 and "shop/cart.py" not in [node["label"] for node in event["nodes"]]
        ids = {node["id"] for node in event["nodes"]}
        assert all(edge["source_id"] in ids and edge["target_id"] in ids for edge in event["edges"])
        client.post("/v1/memory/retrieve", json={**where, "query": "cosa fa cart.py?"})
        lit = client.get("/v1/memory/graph", params=where).json()
        assert set(lit["anchor_node_ids"] + lit["retrieved_node_ids"]) <= {node["id"] for node in lit["nodes"]}
    app.state.pool.shutdown()


@pytest.mark.parametrize("key", ["default", "folder:Blender", "folder:Una cartella che non esiste", "github:a/b"])
def test_without_a_real_folder_there_is_no_code_in_the_graph(tmp_path: Path, key: str) -> None:
    app = create_app(db_path=tmp_path / "memory.sqlite3")
    with TestClient(app) as client:
        assert client.get("/v1/memory/graph", params={"session_id": "c", "project_key": key}).json()["nodes"] == []
    app.state.pool.shutdown()


def test_an_outline_lists_what_each_file_defines(tmp_path: Path) -> None:
    (tmp_path / "shop.py").write_text("class Shop:\n    def cart_total(self):\n        pass\n", encoding="utf-8")
    (tmp_path / "page.py").write_text("print(Shop().cart_total())\n", encoding="utf-8")
    (tmp_path / "long.py").write_text("".join(f"def step_{n}():\n    pass\n" for n in range(500)), encoding="utf-8")
    code = code_map.CodeMap(tmp_path)
    assert code.outline(["shop.py", "missing.py"]) == "shop.py\n  1: class Shop:   <- used by page.py\n  2: def cart_total(self):   <- used by page.py"
    assert code.outline(["missing.py"]) == ""
    long = code.outline(["long.py", "shop.py"])
    assert len(long) < 4_000 and "class Shop" in long and "470 more" in long
