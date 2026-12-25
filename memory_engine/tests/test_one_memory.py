"""One automatic memory: nothing to choose, readable, and deletable project by project."""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from memory_engine.server import create_app
from memory_engine.storage import MemoryStorage, resolve_memory_scope

SHOP = "folder:/work/negozio"
BLOG = "folder:/work/blog"


@pytest.fixture
def db(tmp_path: Path) -> Path:
    return tmp_path / "memory.sqlite3"


@pytest.fixture
def client(db: Path) -> Iterator[TestClient]:
    app = create_app(db_path=db)
    with TestClient(app) as opened:
        yield opened
    app.state.pool.shutdown()


def _say(client: TestClient, text: str, *, project: str = SHOP, chat: str = "chat-1", turn: int = 1, role: str = "user") -> None:
    sent = client.post("/v1/memory/ingest", json={
        "session_id": chat, "project_key": project, "turn_id": turn, "role": role, "content": text, "background": False,
    })
    assert sent.status_code == 200


def _ask(client: TestClient, question: str, *, project: str = SHOP, chat: str = "chat-2", **extra: Any) -> dict[str, Any]:
    return client.post("/v1/memory/retrieve", json={"session_id": chat, "project_key": project, "query": question, **extra}).json()


def _projects(client: TestClient) -> dict[str, dict[str, Any]]:
    return {entry["project_key"]: entry for entry in client.get("/v1/memory/projects").json()["projects"]}


def _forget(client: TestClient, scope_id: str) -> dict[str, Any]:
    reply = client.delete(f"/v1/memory/projects/{quote(scope_id, safe='')}")
    assert reply.status_code == 200
    return reply.json()


@pytest.mark.parametrize("old_choice", ["system_a", "system_b", "system_c"])
def test_a_project_saved_with_an_old_engine_choice_keeps_its_memories(db: Path, old_choice: str) -> None:
    store = MemoryStorage(db)
    scope, key, _ = resolve_memory_scope("chat-1", SHOP)
    store.ensure_session(scope, project_key=key, active_engine=old_choice)  # type: ignore[arg-type]
    store.save_raw_turn(scope, 1, "user", "Il magazzino dei ricambi sta a Pordenone.", 12, origin_session_id="chat-1", local_turn_id=1)
    store.close()

    app = create_app(db_path=db)
    with TestClient(app) as opened:
        found = _ask(opened, "Dove sta il magazzino dei ricambi?")
        assert found["engine_id"] == "hybrid_bc"
        assert "Pordenone" in found["retrieved_memory_text"]
    app.state.pool.shutdown()


def test_a_request_cannot_pick_another_engine(client: TestClient) -> None:
    _say(client, "Il magazzino dei ricambi sta a Pordenone.")
    assert _ask(client, "Dove sta il magazzino?", engine_id="system_a")["engine_id"] == "hybrid_bc"
    assert _ask(client, "Dove sta il magazzino?")["engine_id"] == "hybrid_bc"


def test_projects_are_listed_with_the_words_the_person_used(client: TestClient) -> None:
    _say(client, "Obiettivo: rifare il carrello del negozio entro marzo.", turn=1)
    _say(client, "Fatto.", turn=1, role="assistant")
    _say(client, "Ricorda che: il referente del cliente si chiama Marta.", turn=1, chat="chat-9")
    _say(client, "Ricorda che: il blog esce ogni martedì.", project=BLOG, chat="chat-3")

    listed = _projects(client)
    assert set(listed) == {SHOP, BLOG}
    shop = listed[SHOP]
    assert shop["goal"] == "rifare il carrello del negozio entro marzo"
    assert shop["chats"] == 2
    texts = [entry["text"] for entry in shop["remembered"]]
    assert "Ricorda che: il referente del cliente si chiama Marta." in texts
    assert not any("Fatto." in text or text.startswith("[T") for text in texts)
    assert shop["remembered_count"] == len(texts)
    assert [entry["text"] for entry in listed[BLOG]["remembered"]] == ["Ricorda che: il blog esce ogni martedì."]


@pytest.mark.parametrize("said", [
    "La consegna è il 15 gennaio.", "Dobbiamo finire entro venerdì 9/1.", "Preferisco risposte brevi.", "Il budget è 5000 euro.",
    "Mi chiamo Anna e la mia azienda vende scarpe a Milano.", "Scrivi sempre i commenti in italiano.", "Abbiamo deciso di pubblicare su Netlify.",
    "Vogliamo creare un'app per prenotare campi da tennis.", "Mario si occupa della grafica, io del codice.",
    "Il budget è 5000 euro. Che hosting mi consigli?", "The deadline is January 15.", "I prefer short answers.", "Never use paid libraries.",
])
def test_what_a_person_would_expect_to_be_remembered_is_listed(client: TestClient, said: str) -> None:
    _say(client, said)
    assert [line["text"] for line in _projects(client)[SHOP]["remembered"]] == [said]


@pytest.mark.parametrize("said", [
    "ciao come stai?", "grazie, perfetto", "che ore sono a Tokyo?", "trova i bug in questa codebase", "Fammi un PDF con la documentazione",
    "Cerca i voli più economici per la Grecia fra una settimana", "continua", "Qual è la scadenza?", "Quando è la consegna, il 15 gennaio?",
    "Che cosa preferisci?", "Riassumi il testo del 15 gennaio", "What is the budget?", "thanks, perfect",
])
def test_requests_and_small_talk_are_not_listed(client: TestClient, said: str) -> None:
    _say(client, said)
    assert _projects(client)[SHOP]["remembered"] == []


CHOSEN = "Ricorda: per il database usiamo PostgreSQL e non vogliamo librerie a pagamento."


def _known(client: TestClient) -> str:
    bundle = _ask(client, "Che database usiamo?")
    return bundle["task_state_text"] + bundle["retrieved_memory_text"]


@pytest.mark.parametrize("change", [
    "Abbiamo deciso di passare da PostgreSQL a MySQL. Rispondi solo ok.", "Passiamo a MySQL.", "Cambiamo database: usiamo MySQL.",
    "Non usiamo più PostgreSQL ma MySQL.", "Usiamo MySQL al posto di PostgreSQL.", "Al posto di PostgreSQL mettiamo MySQL.",
    "Ho cambiato idea: voglio MySQL come database.", "Meglio MySQL invece di PostgreSQL.", "Da oggi il database è MySQL.",
    "Sostituisci PostgreSQL con MySQL.", "Lasciamo perdere PostgreSQL, andiamo su MySQL.", "Voglio passare a MySQL.",
    "Migriamo il database su MySQL.", "Cambia il database in MySQL.", "Abbiamo deciso di usare MySQL.",
    "We decided to switch from PostgreSQL to MySQL.", "Let's use MySQL instead of PostgreSQL.", "We moved to MySQL.",
])
def test_the_person_can_change_their_mind_in_their_own_words(client: TestClient, change: str) -> None:
    _say(client, CHOSEN)
    _say(client, change, chat="chat-3")
    known = _known(client)
    assert "tech:database: MySQL" in known and "tech:database: PostgreSQL" not in known
    assert "usiamo PostgreSQL" not in known and "non vogliamo librerie a pagamento" in known


@pytest.mark.parametrize("change", [
    "Porta aggiornata a 8443.", "Cambiamo la porta in 8443.", "La porta è 8443.", "Ora la porta passa a 8443.", "Usiamo la porta 8443.", "The port is now 8443.",
    "Cambia la porta da 8080 a 8443.",
])
def test_the_person_can_change_the_port(client: TestClient, change: str) -> None:
    _say(client, "Configuriamo la porta 8080.")
    _say(client, change, turn=2)
    state = _ask(client, "Quale porta usiamo?")["task_state_text"]
    assert "config:port: 8443" in state and "8080" not in state


def test_the_model_is_told_which_of_two_dates_is_the_newer(client: TestClient) -> None:
    _say(client, "Consegna il 15 gennaio.")
    _say(client, "La consegna slitta al 20 gennaio.", turn=2)
    memory = _ask(client, "Quando si consegna?")["retrieved_memory_text"]
    assert "[T1 user] Consegna il 15 gennaio." in memory and "[T2 user] La consegna slitta al 20 gennaio." in memory
    assert "vale quello con il numero T più alto" in memory.splitlines()[0]


@pytest.mark.parametrize("said", ["Il budget sale a 5000 euro.", "Budget: 5000 euro.", "La consegna slitta al 20 gennaio.", "Our budget is now 5000 dollars."])
def test_a_new_amount_or_date_is_listed(client: TestClient, said: str) -> None:
    _say(client, said)
    assert [entry["text"] for entry in _projects(client)[SHOP]["remembered"]] == [said]


@pytest.mark.parametrize("said", ["Non usare la porta 8443.", "Porta in 10 minuti il file al cliente.", "La porta 8443 è libera?"])
def test_a_port_only_mentioned_changes_nothing(client: TestClient, said: str) -> None:
    _say(client, "Configuriamo la porta 8080.")
    _say(client, said, turn=2)
    assert "config:port: 8080" in _ask(client, "Quale porta usiamo?")["task_state_text"]


@pytest.mark.parametrize("said", [
    "Che differenza c'è fra PostgreSQL e MySQL?", "Un cliente usa MySQL.", "Non passare a MySQL.", "Non voglio usare MySQL.", "Non usiamo MySQL.", "Il problema è MySQL.",
    "Forse potremmo passare a MySQL.", "Dimmi se conviene passare da PostgreSQL a MySQL.", "Voglio capire MySQL.",
])
def test_talking_about_something_else_is_not_a_change_of_mind(client: TestClient, said: str) -> None:
    _say(client, CHOSEN)
    _say(client, said, turn=2)
    assert "tech:database: PostgreSQL" in _known(client)


def test_the_model_cannot_undo_a_choice_of_the_person(client: TestClient) -> None:
    _say(client, "Passiamo da PostgreSQL a MySQL.")
    _say(client, "In questo progetto usiamo PostgreSQL.", role="assistant")
    _say(client, "Per la grafica usiamo React.", role="assistant", turn=2)  # nobody had chosen yet
    known = _known(client)
    assert "tech:database: MySQL" in known and "tech:database: PostgreSQL" not in known and "React" in known


def test_a_rule_against_something_is_not_rewritten(client: TestClient) -> None:
    _say(client, "Ricorda: usiamo PostgreSQL. Ricorda: non toccare mai le tabelle di PostgreSQL vecchie.")
    _say(client, "Passiamo a MySQL.", turn=2)
    assert "tabelle di MySQL" not in _known(client)


def test_a_replaced_choice_is_no_longer_shown_as_remembered(client: TestClient) -> None:
    _say(client, "Per il database usiamo SQLite.", turn=1)
    _say(client, "Passiamo da SQLite a PostgreSQL.", turn=2)
    assert [entry["text"] for entry in _projects(client)[SHOP]["remembered"]] == ["Passiamo da SQLite a PostgreSQL."]


@pytest.mark.parametrize("change", ["Passiamo da PostgreSQL a MySQL.", "Passiamo a MySQL."])
def test_the_rest_of_a_message_stays_listed_when_one_choice_changes(client: TestClient, change: str) -> None:
    _say(client, CHOSEN)
    _say(client, change, turn=2)
    assert [entry["text"] for entry in _projects(client)[SHOP]["remembered"]] == [change, CHOSEN.replace("PostgreSQL", "MySQL")]


def _graph(client: TestClient) -> tuple[set[str], list[str]]:
    graph = client.get("/v1/memory/graph", params={"session_id": "chat-1", "project_key": SHOP}).json()
    return {node["label"] for node in graph["nodes"]}, [edge["relation_type"] for edge in graph["edges"]]


def test_a_message_sent_twice_is_kept_once(client: TestClient, db: Path) -> None:
    for _ in range(2):
        _say(client, "Che colori usiamo per la vetrina?")
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM memory_items WHERE content LIKE '%vetrina%'").fetchone()[0] == 1
    _say(client, "Che caratteri usiamo per la vetrina?")  # corrected and sent again
    assert "caratteri" in _ask(client, "caratteri vetrina")["retrieved_memory_text"]


def test_an_explanation_by_the_model_does_not_fill_the_graph_with_broken_sentences(client: TestClient) -> None:
    _say(client, "Il riavvio del server in caso di modifica ai file è gestito dai supervisors.\n"
                 "- `run`: Il loop principale che attende gli eventi di modifica dai file e innesca il riavvio.\n"
                 "- `run`: Gestisce il loop di ascolto e il riavvio.\nLa funzione principale che gestisce questo processo è `run`.", role="assistant")
    assert _graph(client) == (set(), [])


def test_links_between_named_things_stay_whoever_says_them(client: TestClient) -> None:
    _say(client, "AuthGateway dipende da TokenVault.", role="assistant")
    _say(client, "Il carrello dipende dal magazzino.", turn=2)
    names, relations = _graph(client)
    assert {"AuthGateway", "TokenVault", "carrello", "magazzino"} <= names and relations == ["DEPENDS_ON", "DEPENDS_ON"]


def test_files_with_similar_names_are_different_files(client: TestClient) -> None:
    _say(client, "Guarda supervisors/watchfilesreload.py e supervisors/watchgodreload.py, poi src/user.service.ts e src/users.service.ts")
    assert {"supervisors/watchfilesreload.py", "supervisors/watchgodreload.py", "src/user.service.ts", "src/users.service.ts"} <= _graph(client)[0]


def test_a_saved_decision_does_not_invent_a_link(client: TestClient) -> None:
    _say(client, "Decisione salvata: Il progetto utilizza PostgreSQL come database e richiede esclusivamente librerie gratuite.")
    assert not [name for name in _graph(client)[0] if "esclusivamente" in name or " come " in name]


def test_looking_at_a_chat_does_not_make_it_a_project(client: TestClient) -> None:
    client.get("/v1/memory/inspect", params={"session_id": "vuota", "project_key": "folder:/work/vuoto"})
    assert _projects(client) == {}


def test_forgetting_a_project_leaves_the_others_alone(client: TestClient) -> None:
    _say(client, "Per il database usiamo SQLite.", turn=1)
    _say(client, "Passiamo da SQLite a PostgreSQL. Il magazzino sta a Pordenone.", turn=2)
    _say(client, "Ricorda che: il blog esce ogni martedì.", project=BLOG, chat="chat-3")
    _ask(client, "Dove sta il magazzino?")

    assert _forget(client, _projects(client)[SHOP]["scope_id"])["forgotten"] is True

    assert set(_projects(client)) == {BLOG}
    after = _ask(client, "Dove sta il magazzino e quale database usiamo?")
    assert "Pordenone" not in json.dumps(after["retrieved_items"]) + after["formatted_prompt_block"]
    assert "PostgreSQL" not in after["formatted_prompt_block"]
    assert client.get("/v1/memory/graph", params={"session_id": "chat-2", "project_key": SHOP}).json()["nodes"] == []
    assert "martedì" in _ask(client, "Quando esce il blog?", project=BLOG)["retrieved_memory_text"]


def test_forgotten_words_are_really_gone_from_the_disk(client: TestClient, db: Path) -> None:
    _say(client, "Ricorda che: la parola segreta del cliente è zanzibar-quarantadue.")
    _ask(client, "Qual è la parola segreta?")
    _forget(client, _projects(client)[SHOP]["scope_id"])
    left = b"".join(path.read_bytes() for path in db.parent.glob(db.name + "*"))
    assert b"zanzibar" not in left


def test_no_table_keeps_rows_of_a_forgotten_project(client: TestClient, db: Path) -> None:
    _say(client, "Per il database usiamo SQLite.", turn=1)
    _say(client, "Passiamo da SQLite a PostgreSQL.", turn=2)
    _ask(client, "Quale database usiamo?")
    scope = _projects(client)[SHOP]["scope_id"]
    _forget(client, scope)
    with sqlite3.connect(db) as raw:
        tables = [name for (name,) in raw.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        with_scope = [name for name in tables if any(col[1] == "session_id" for col in raw.execute(f"PRAGMA table_info({name})"))]
        assert len(with_scope) >= 9
        assert {name: raw.execute(f"SELECT COUNT(*) FROM {name} WHERE session_id = ?", (scope,)).fetchone()[0] for name in with_scope} \
            == dict.fromkeys(with_scope, 0)


def test_chats_of_a_forgotten_project_are_not_offered_for_import_again(client: TestClient) -> None:
    _say(client, "Il magazzino sta a Pordenone.", chat="chat-1")
    _say(client, "Il magazzino chiude alle 18.", chat="chat-7")
    _forget(client, _projects(client)[SHOP]["scope_id"])
    assert set(client.get("/v1/memory/projects").json()["known_chats"]) == {"chat-1", "chat-7"}


def test_a_forgotten_project_starts_learning_again(client: TestClient) -> None:
    _say(client, "Il magazzino sta a Pordenone.")
    _forget(client, _projects(client)[SHOP]["scope_id"])
    _say(client, "Il magazzino si è spostato a Udine.", turn=2)
    assert "Udine" in _ask(client, "Dove sta il magazzino?")["retrieved_memory_text"]


def test_a_thought_in_progress_cannot_bring_back_a_forgotten_project(db: Path) -> None:
    """The background reflection may be waiting for the model while the person deletes the project."""
    app = create_app(db_path=db)
    pool = app.state.pool
    thinking, go_on = threading.Event(), threading.Event()

    def slow_model(_system: str, _user: str) -> str:
        thinking.set()
        assert go_on.wait(10)
        return json.dumps({"decisions": [{"slot": "tech:database", "value": "PostgreSQL"}], "triples": [], "constraints": []})

    pool.reflection_worker._custom_caller = slow_model
    pool.reflection_worker.idle_delay_s = 0.0
    with TestClient(app) as opened:
        _say(opened, "Alla fine per i dati prendiamo quello con l'elefante, come dicevamo ieri con tutto il gruppo di lavoro.")
        assert thinking.wait(10)
        _forget(opened, _projects(opened)[SHOP]["scope_id"])
        go_on.set()
        pool.reflection_worker.flush(10)
        assert _projects(opened) == {}
        with sqlite3.connect(db) as raw:
            assert raw.execute("SELECT COUNT(*) FROM memory_sessions").fetchone()[0] == 0
            assert raw.execute("SELECT COUNT(*) FROM graph_entities").fetchone()[0] == 0
    pool.shutdown()


def test_forgetting_twice_is_harmless(client: TestClient) -> None:
    _say(client, "Il magazzino sta a Pordenone.")
    scope = _projects(client)[SHOP]["scope_id"]
    assert _forget(client, scope)["forgotten"] is True
    assert _forget(client, scope)["forgotten"] is False


def test_the_list_and_the_delete_need_the_app_token(db: Path) -> None:
    app = create_app(db_path=db, api_token="chiave")
    with TestClient(app) as opened:
        assert opened.get("/v1/memory/projects").status_code == 401
        assert opened.delete("/v1/memory/projects/qualcosa").status_code == 401
    app.state.pool.shutdown()
