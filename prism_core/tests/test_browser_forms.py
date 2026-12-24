"""The browser on real sites: when it is switched on, one question per site, and forms with suggestions, overlays and calendars."""

from __future__ import annotations

import datetime
import http.server
import re
import threading
import time
from pathlib import Path
from typing import Any, Iterator

import pytest
from test_agent_tools_and_reasoning import _answer, _call, _orchestrator, _scripted, ws  # noqa: F401

from prism_core import computer_use
from prism_core.computer_use import ComputerUsePolicy, ComputerUseService, classify_computer_action, discover_chromium_browser, prompt_requests_browser

LINKS = "".join(f'<a href="#n{i}">Voce di menu numero {i}</a> ' for i in range(400))
# A form in the style of the big travel sites: the field is replaced by another one, suggestions arrive late,
# the value is accepted only if it is picked from the list, the date only from the calendar.
FORM = f"""<!doctype html><meta charset="utf-8"><title>Voli</title>
<style>.over{{position:fixed;inset:0;background:#fffd;z-index:9}} [hidden]{{display:none!important}} li,[role=gridcell]{{padding:4px;cursor:pointer}}</style>
<button id="vecchio">Offerte</button>
<input id="a" aria-label="Destinazione" value="Roma">
<button id="data">Data di partenza</button><div role="grid" id="mese" hidden><div role="gridcell" aria-label="giovedì 31 dicembre 2026" id="g31">31</div></div>
<a id="cerca" target="_blank" href="/risultati">Cerca</a>
<p id="esito"></p><nav>{LINKS}</nav>
<div id="strato" class="over" hidden><input id="b" aria-label="Dove vuoi andare?"><ul role="listbox" id="lista"></ul></div>
<script>
  const $ = id => document.getElementById(id);
  let citta = '', giorno = '', last = '';
  $('a').addEventListener('focus', () => {{ $('strato').hidden = false; $('a').hidden = true; $('vecchio').hidden = true; setTimeout(() => $('b').focus(), 60); }});
  // like React: a value written by a script is not noticed, only what is really typed
  const real = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value');
  Object.defineProperty($('b'), 'value', {{ get() {{ return real.get.call(this); }}, set(v) {{ last = v; real.set.call(this, v); }} }});
  $('b').value = 'Milano';
  let timer;
  $('b').addEventListener('input', () => {{
    const now = real.get.call($('b')); if (now === last) return; last = now;
    clearTimeout(timer); $('lista').innerHTML = '';
    timer = setTimeout(() => {{ $('lista').innerHTML = ['Atene ATH', 'Atene, Georgia'].filter(x => x.toLowerCase().startsWith(now.toLowerCase())).map(x => `<li role="option">${{x}}</li>`).join(''); }}, 700);
  }});
  $('lista').addEventListener('click', e => {{ citta = e.target.textContent; $('strato').hidden = true; $('a').hidden = false; $('vecchio').hidden = false; $('a').value = citta; show(); }});
  $('data').addEventListener('click', () => {{ $('mese').hidden = false; }});
  $('g31').addEventListener('click', () => {{ giorno = '31/12'; $('mese').hidden = true; show(); }});
  const show = () => {{ $('esito').textContent = `Scelto: ${{citta}} ${{giorno}}`; }};
</script>"""
RESULTS = """<!doctype html><meta charset="utf-8"><title>Risultati</title><div id="r">Caricamento</div>
<script>let n = 0; const t = setInterval(() => { document.getElementById('r').innerHTML += '.'; if (++n > 9) { clearInterval(t);
document.getElementById('r').innerHTML = '<h1>Trovati</h1><button>Volo Aegean 143 €</button>'; } }, 120);</script>"""
CONSENT = """<!doctype html><meta charset="utf-8"><title>Consenso</title><button>Sotto</button><div id="host"></div>
<script>const s = document.getElementById('host').attachShadow({mode: 'open'});
s.innerHTML = '<div role="dialog" style="position:fixed;inset:0;background:#fff"><button id="no">Rifiuta tutto</button></div>';
s.getElementById('no').addEventListener('click', () => { document.getElementById('host').remove(); document.title = 'Rifiutato'; });</script>"""
# Controls made of plain boxes, a native date field, a box drawn by its label, a message that stops the page, a field that hands over to a password.
PLAIN = """<!doctype html><meta charset="utf-8"><title>Semplici</title><style>.v{cursor:pointer;padding:4px}</style>
<div class="v" onmousedown="esito.textContent='Bergamo scelta'"><span>Milano Bergamo</span></div>
<label>Partenza <input type="date" id="d"></label><input type="checkbox" id="c" style="opacity:0;position:absolute"><label for="c" class="v">Solo diretti</label>
<input id="ro" aria-label="Ritorno" readonly value="fisso"><input id="u" aria-label="Utente" onfocus="p.focus()"><input id="p" type="password" aria-label="Chiave">
<button onclick="alert('Compila tutti i campi'); esito.textContent='dopo il messaggio'">Prosegui</button><p id="esito"></p>"""
SLOW = """<!doctype html><meta charset="utf-8"><title>Lenta</title><select id="s" aria-label="Classe"><option>Economy</option><option>Business</option></select>
<button onclick="fetch('/attesa').then(r => r.text()).then(t => { document.body.innerHTML += t; })">Mostra</button>"""
PAGES = {"/lenta": SLOW, "/attesa": "<button>Risultato arrivato tardi</button>", "/": FORM, "/risultati": RESULTS, "/consenso": CONSENT, "/semplici": PLAIN, "/lungo": "<title>Lungo</title><p>" + "parola " * 4000 + "FINE</p>"}


class _Site(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path == "/attesa":
            time.sleep(1.6)
        body = PAGES.get(self.path, "").encode("utf-8")
        self.send_response(200 if body else 404)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_a: Any) -> None:
        pass


@pytest.fixture(scope="module")
def site() -> Iterator[str]:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


@pytest.fixture(scope="module")
def service(tmp_path_factory: pytest.TempPathFactory) -> Iterator[ComputerUseService]:
    if not discover_chromium_browser()["available"]:
        pytest.skip("Nessun browser Chromium installato su questa macchina.")
    svc = ComputerUseService(data_dir=tmp_path_factory.mktemp("cu"))
    svc.browser._profile_dir = tmp_path_factory.mktemp("profilo")
    svc.browser.start(headless=True)
    yield svc
    svc.browser.stop()


def _run(svc: ComputerUseService, tool: str, **args: Any) -> dict[str, Any]:
    res = svc.execute_tool(tool, args, approved=True)
    assert res["ok"], res
    return res


def _ref(res: dict[str, Any], name: str) -> str:
    """The reference as the model finds it: in the text it receives."""
    found = re.search(rf'\[(e\d+)\] \S+\s+"{re.escape(name)}"', res["untrusted_observation"])
    assert found, f"{name!r} non è nel testo per il modello:\n{res['untrusted_observation'][:3000]}"
    return found[1]


# --- Forms ---


def test_a_travel_form_can_be_filled_and_its_result_read(service: ComputerUseService, site: str) -> None:
    page = _run(service, "browser_navigate", url=f"{site}/")
    typed = _run(service, "browser_type", ref=_ref(page, "Destinazione"), text="Atene")
    picked = _run(service, "browser_click", ref=_ref(typed, "Atene ATH"))
    calendar = _run(service, "browser_click", ref=_ref(picked, "Data di partenza"))
    chosen = _run(service, "browser_click", ref=_ref(calendar, "giovedì 31 dicembre 2026"))
    assert "Scelto: Atene ATH 31/12" in _run(service, "browser_extract")["text"]
    results = _run(service, "browser_click", ref=_ref(chosen, "Cerca"))  # opens a new tab on the real sites
    assert results["url"].endswith("/risultati") and _ref(results, "Volo Aegean 143 €")


def test_a_reference_never_points_to_a_field_that_disappeared(service: ComputerUseService, site: str) -> None:
    page = _run(service, "browser_navigate", url=f"{site}/")
    over = _run(service, "browser_click", ref=_ref(page, "Destinazione"))
    _run(service, "browser_type", ref=_ref(over, "Dove vuoi andare?"), text="Ate")
    value = service.browser._require_ws().call("Runtime.evaluate", {"expression": "document.getElementById('b').value", "returnByValue": True})
    assert value["result"]["value"] == "Ate"


def test_what_is_open_on_top_comes_first(service: ComputerUseService, site: str) -> None:
    page = _run(service, "browser_navigate", url=f"{site}/")
    typed = _run(service, "browser_type", ref=_ref(page, "Destinazione"), text="Atene")
    names = re.findall(r'\[e\d+\] \S+\s+"([^"]*)"', typed["untrusted_observation"])
    assert names[:3] == ["Dove vuoi andare?", "Atene ATH", "Atene, Georgia"]


def test_a_cookie_banner_in_a_shadow_root_can_be_refused(service: ComputerUseService, site: str) -> None:
    page = _run(service, "browser_navigate", url=f"{site}/consenso")
    assert _run(service, "browser_click", ref=_ref(page, "Rifiuta tutto"))["title"] == "Rifiutato"


def test_an_old_reference_is_refused_instead_of_clicking_anywhere(service: ComputerUseService, site: str) -> None:
    ref = _ref(_run(service, "browser_navigate", url=f"{site}/consenso"), "Rifiuta tutto")
    service.browser._require_ws().call("Runtime.evaluate", {"expression": "document.getElementById('host').remove()"})
    res = service.execute_tool("browser_click", {"ref": ref}, approved=True)
    assert not res["ok"] and "browser_snapshot" in res["error"]


def test_a_reference_stays_the_same_while_the_page_changes(service: ComputerUseService, site: str) -> None:
    """A model often sends several actions at once, all with the references of the same reading."""
    page = _run(service, "browser_navigate", url=f"{site}/")
    typed = _run(service, "browser_type", ref=_ref(page, "Destinazione"), text="Atene")
    _run(service, "browser_click", ref=_ref(typed, "Atene ATH"))
    assert _ref(_run(service, "browser_click", ref=_ref(page, "Data di partenza")), "giovedì 31 dicembre 2026")


def _js(service: ComputerUseService, expression: str) -> Any:
    return service.browser._require_ws().call("Runtime.evaluate", {"expression": expression, "returnByValue": True})["result"].get("value")


def test_controls_without_a_role_can_be_used(service: ComputerUseService, site: str) -> None:
    page = _run(service, "browser_navigate", url=f"{site}/semplici")
    _run(service, "browser_click", ref=_ref(page, "Milano Bergamo"))
    assert _js(service, "esito.textContent") == "Bergamo scelta"
    ticked = _run(service, "browser_click", ref=_ref(page, "Solo diretti"))
    assert _js(service, "c.checked") is True and re.search(r'"Solo diretti".*checked', ticked["untrusted_observation"])


def test_a_native_date_field_takes_a_date(service: ComputerUseService, site: str) -> None:
    page = _run(service, "browser_navigate", url=f"{site}/semplici")
    _run(service, "browser_type", ref=_ref(page, "Partenza"), text="2026-12-31")
    assert _js(service, "d.value") == "2026-12-31"
    wrong = service.execute_tool("browser_type", {"ref": _ref(page, "Partenza"), "text": "31/12/2026"}, approved=True)
    assert not wrong["ok"] and "2026-12-31" in wrong["error"]


@pytest.mark.parametrize(("name", "field", "value"), [("Ritorno", "ro", "fisso"), ("Utente", "p", "")])
def test_text_never_lands_where_it_should_not(service: ComputerUseService, site: str, name: str, field: str, value: str) -> None:
    page = _run(service, "browser_navigate", url=f"{site}/semplici")
    assert not service.execute_tool("browser_type", {"ref": _ref(page, name), "text": "prova"}, approved=True)["ok"]
    assert _js(service, f"{field}.value") == value


def test_text_can_be_added_or_removed(service: ComputerUseService, site: str) -> None:
    over = _run(service, "browser_click", ref=_ref(_run(service, "browser_navigate", url=f"{site}/"), "Destinazione"))
    field = _ref(over, "Dove vuoi andare?")
    _run(service, "browser_type", ref=field, text="Ate")
    _run(service, "browser_type", ref=field, text="ne", clear=False)
    assert _js(service, "b.value") == "Atene"
    _run(service, "browser_type", ref=field, text="")
    assert _js(service, "b.value") == ""


def test_a_message_box_does_not_stop_the_browser(service: ComputerUseService, site: str) -> None:
    page = _run(service, "browser_navigate", url=f"{site}/semplici")
    start = time.monotonic()
    after = _run(service, "browser_click", ref=_ref(page, "Prosegui"))
    assert time.monotonic() - start < 6 and "Compila tutti i campi" in after["untrusted_observation"]
    assert _js(service, "esito.textContent") == "dopo il messaggio"


def test_a_page_that_cannot_be_opened_is_an_error(service: ComputerUseService) -> None:
    res = service.execute_tool("browser_navigate", {"url": "http://127.0.0.1:9/"}, approved=True)
    assert not res["ok"] and "ERR_" in res["error"]


def test_results_that_arrive_late_are_waited_for(service: ComputerUseService, site: str) -> None:
    page = _run(service, "browser_navigate", url=f"{site}/lenta")
    assert _ref(_run(service, "browser_click", ref=_ref(page, "Mostra")), "Risultato arrivato tardi")


def test_nothing_is_chosen_in_a_menu_that_left_the_page(service: ComputerUseService, site: str) -> None:
    ref = _ref(_run(service, "browser_navigate", url=f"{site}/lenta"), "Classe")
    _js(service, "s.remove()")
    assert not service.execute_tool("browser_type", {"ref": ref, "text": "Business"}, approved=True)["ok"]


def test_a_long_page_can_be_read_to_the_end(service: ComputerUseService, site: str) -> None:
    _run(service, "browser_navigate", url=f"{site}/lungo")
    text, offset = "", 0
    for _ in range(9):
        part = _run(service, "browser_extract", offset=offset)
        text += part["text"]
        more = re.search(r"offset=(\d+)", part["untrusted_observation"])
        if not more:
            break
        offset = int(more[1])
    assert text.endswith("FINE") and text.count("parola") == 4000


# --- One question per site ---


def test_a_site_is_asked_about_once_but_risky_ones_every_time() -> None:
    policy = ComputerUsePolicy()

    def look(url: str) -> Any:
        return classify_computer_action("browser_navigate", {"url": url}, policy=policy, trust_session=True)

    assert look("https://www.example.org/voli").requires_approval and look("https://www.example.org/voli").once_per_target
    for url in ("https://paypal.com/x", "https://accounts.google.com/x", "https://github.com/settings/keys"):
        assert look(url).requires_approval and not look(url).once_per_target
    blocked = classify_computer_action("browser_navigate", {"url": "https://no.example"}, policy=ComputerUsePolicy(blocked_domains=["no.example"]), trust_session=True)
    assert blocked.hard_blocked


def test_browsing_one_site_takes_one_approval(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    service = ComputerUseService(data_dir=tmp_path / "cu")
    monkeypatch.setattr(computer_use, "_GLOBAL_SERVICE", service)
    opened: list[str] = []

    def navigate(url: str, **_k: Any) -> dict[str, Any]:
        opened.append(url)
        service.browser._last_url = url
        return {"ok": True, "url": url, "untrusted_observation": url}

    monkeypatch.setattr(service.browser, "navigate", navigate)
    urls = ["https://www.voli.example/a", "https://www.voli.example/b", "https://voli.example/c", "https://altro.example/", "https://accounts.google.com/1", "https://accounts.google.com/2"]
    _scripted(monkeypatch, lambda n, _m: _call("browser_navigate", {"url": urls[n - 1]}) if n <= len(urls) else _answer("fatto"))
    orch = _orchestrator(tmp_path)
    result = orch.start_turn(session_id="s", project_key="p", messages=[{"role": "user", "content": "vai sul browser e cerca i voli"}], workspace=str(ws), model_spec={"endpoint": "http://127.0.0.1:1"})
    asked = []
    while result.status == "approval_required":
        asked.append(result.pending_approval.arguments["url"])
        assert result.pending_approval.once_per_target == ("accounts" not in asked[-1])
        result = orch.resume_turn(run_id=result.run_id, decision="approved")
    assert result.answer == "fatto" and opened == urls
    assert asked == [urls[0], urls[3], urls[4], urls[5]]


# --- When the browser is needed ---


@pytest.mark.parametrize("text", [
    "vai sul browser e cerca tutti i voli per la Grecia fra 1 settimana i più economici",
    "Apri il browser e guarda le notizie", "cerca online il prezzo della RTX 5090", "cercami su internet un idraulico a Roma",
    "Cerca sul web le novità di Python 3.14", "usa il browser per controllare il meteo", "cerca su Google voli Milano Atene",
    "vai su www.trenitalia.com e guarda gli orari", "apri https://example.com/listino e dimmi i prezzi", "trova i voli più economici per Atene",
    "search the web for the latest Rust release", "look up flights to Athens online", "open the browser and check the news",
])
def test_requests_that_need_the_browser(text: str) -> None:
    assert prompt_requests_browser(text)


@pytest.mark.parametrize("text", [
    "crea un gioco per browser in un file index.html", "Correggi il web server in server.py", "cerca nel codice dove si apre la connessione",
    "analizza questa code base e trova dei bug", "scrivi una pagina web per il mio ristorante", "clona https://github.com/a/b",
    "aggiungi il supporto ai browser vecchi", "Crea documentazione.pdf con la documentazione del progetto", "ciao come stai", "",
    "aggiungi al file README il link https://example.com",
])
def test_requests_that_do_not_need_the_browser(text: str) -> None:
    assert not prompt_requests_browser(text)


def _first_request(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch, request: str) -> tuple[list[str], str]:
    seen: dict[str, Any] = {}

    def fake(_self: Any, _spec: Any, messages: list[dict[str, Any]], tools: Any) -> dict[str, Any]:
        seen.update(tools=[t["function"]["name"] for t in tools or []], system=messages[0]["content"])
        return _answer("ok")

    monkeypatch.setattr("prism_core.agent.AgentOrchestrator._call_llm", fake)
    _orchestrator(tmp_path).start_turn(session_id="s", project_key="p", messages=[{"role": "user", "content": request}], workspace=str(ws), model_spec={"endpoint": "http://127.0.0.1:1"})
    return seen["tools"], seen["system"]


def test_the_agent_switches_the_browser_on_by_itself_and_knows_the_date(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tools, system = _first_request(tmp_path, ws, monkeypatch, "[memoria] vai sul browser\n\n[USER_QUERY]\nvai sul browser e cerca i voli per la Grecia")
    today = datetime.date.today()
    assert "browser_navigate" in tools and "browser_type" in tools
    assert f"{today.day} " in system and str(today.year) in system and today.isoformat() in system


def test_words_in_the_context_do_not_switch_the_browser_on(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tools, _ = _first_request(tmp_path, ws, monkeypatch, "[memoria] vai sul browser e cerca\n\n[USER_QUERY]\nspiega questo codice")
    assert "browser_navigate" not in tools


# --- What the model sees ---


@pytest.mark.parametrize("vision", [True, False])
def test_a_screenshot_reaches_a_model_that_can_see(tmp_path: Path, ws: Path, monkeypatch: pytest.MonkeyPatch, vision: bool) -> None:
    service = ComputerUseService(data_dir=tmp_path / "cu")
    monkeypatch.setattr(computer_use, "_GLOBAL_SERVICE", service)
    monkeypatch.setattr(service.browser, "screenshot", lambda **_k: {"ok": True, "artifact_path": "x.png", "abs_path": "C:\\segreto\\x.png", "data_url": "data:image/png;base64,AAAA"})
    seen: list[Any] = []

    def reply(n: int, messages: list[dict[str, Any]]) -> dict[str, Any]:
        seen.append(messages[-1]["content"])
        return _call("browser_screenshot", {}) if n == 1 else _answer("visto")

    _scripted(monkeypatch, reply)
    _orchestrator(tmp_path).start_turn(
        session_id="s", project_key="p", messages=[{"role": "user", "content": "apri il browser"}], workspace=str(ws),
        model_spec={"endpoint": "http://127.0.0.1:1"}, vision_capable=vision,
    )
    if vision:
        assert seen[1][-1] == {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}
    else:
        assert "browser_snapshot" in seen[1]
    assert "segreto" not in str(seen[1])
