"""Real Headless Chrome CDP Verifier for Interactive Websites & Code-Driven Animations.

Uses Prism's pure-Python BrowserCdpController (`computer_use.py`) and pure-Python PNG decoder
(`computer_use_som.py`) — zero Playwright, zero Pillow, 0 MB GPU VRAM — to serve a model's
generated HTML/CSS/JS over ephemeral loopback HTTP, open it in isolated headless Chrome,
verify DOM structure, zero JS errors, real user clicks/state changes, visual non-blank
contrast, and real frame-to-frame pixel motion delta for procedural animations!
"""

from __future__ import annotations

import http.server
import math
import re
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from ..computer_use import BrowserCdpController, discover_chromium_browser
from ..computer_use_som import decode_png_rgba
from .models import CheckDetail, FailureKind

_HTML_FENCE_RE = re.compile(r"```(?:html|htm)\s*\r?\n([\s\S]*?)```", re.IGNORECASE)
_ANY_FENCE_RE = re.compile(r"```[a-zA-Z0-9_-]*\s*\r?\n([\s\S]*?)```")

_ERROR_HOOK_SCRIPT = """<script>
window.__prism_errors = [];
window.addEventListener('error', function(e) {
  window.__prism_errors.push(String(e.message || e.error || 'Runtime error'));
});
window.addEventListener('unhandledrejection', function(e) {
  window.__prism_errors.push('UnhandledRejection: ' + String(e.reason || ''));
});
</script>"""


def extract_html_document(raw_output: str) -> str:
    text = (raw_output or "").strip()
    if not text:
        return ""
    m = _HTML_FENCE_RE.search(text)
    if m and ("<html" in m.group(1).lower() or "<body" in m.group(1).lower() or "<canvas" in m.group(1).lower()):
        return m.group(1).strip()
    for m2 in _ANY_FENCE_RE.finditer(text):
        blk = m2.group(1).strip()
        if "<html" in blk.lower() or "<!doctype" in blk.lower() or ("<body" in blk.lower() and "<script" in blk.lower()):
            return blk
    low = text.lower()
    idx = low.find("<!doctype")
    if idx == -1:
        idx = low.find("<html")
    if idx != -1:
        end = low.rfind("</html>")
        return text[idx : end + 7].strip() if end > idx else text[idx:].strip()
    return ""


def _inject_error_hook(html: str) -> str:
    if re.search(r"<head[^>]*>", html, re.IGNORECASE):
        return re.sub(r"(<head[^>]*>)", r"\1\n" + _ERROR_HOOK_SCRIPT, html, count=1, flags=re.IGNORECASE)
    return _ERROR_HOOK_SCRIPT + "\n" + html


def _png_luma_stddev(png_bytes: bytes) -> float:
    w, h, rgba = decode_png_rgba(png_bytes)
    step = max(1, (w * h) // 16000)
    vals: list[float] = []
    for px in range(0, w * h, step):
        i = px * 4
        y = 0.2126 * rgba[i] + 0.7152 * rgba[i + 1] + 0.0722 * rgba[i + 2]
        vals.append(y)
    if not vals:
        return 0.0
    mean = sum(vals) / len(vals)
    var = sum((v - mean) ** 2 for v in vals) / len(vals)
    return round(math.sqrt(var), 2)


def _png_motion_ratio(png_a: bytes, png_b: bytes) -> float:
    wa, ha, ra = decode_png_rgba(png_a)
    wb, hb, rb = decode_png_rgba(png_b)
    if (wa, ha) != (wb, hb) or wa == 0 or ha == 0:
        return 0.0
    step = max(1, (wa * ha) // 24000)
    total = 0
    changed = 0
    for px in range(0, wa * ha, step):
        i = px * 4
        diff = abs(ra[i] - rb[i]) + abs(ra[i + 1] - rb[i + 1]) + abs(ra[i + 2] - rb[i + 2])
        if diff >= 18:
            changed += 1
        total += 1
    return round(changed / max(1, total), 5)


def _score_checks(checks: list[CheckDetail]) -> float:
    tot_w = sum(c.weight for c in checks) or 1.0
    got_w = sum(c.weight for c in checks if c.passed)
    return round(got_w / tot_w, 4)


def run_web_cdp_benchmark(
    raw_output: str,
    check_spec: dict[str, Any],
    attempt_dir: Path,
    *,
    title: str = "Web Benchmark",
    timeout_s: float = 45.0,
) -> tuple[float, list[CheckDetail], dict[str, Any], str, FailureKind | None]:
    """Verify a self-contained HTML/CSS/JS website or procedural code animation in REAL headless Chrome CDP."""
    del title
    html = extract_html_document(raw_output)
    if not html or len(html) < 120:
        return (
            0.0,
            [CheckDetail(name="extract_html", passed=False, weight=1.0, detail="Documento HTML completo non trovato.")],
            {"kind": "web_cdp"},
            html,
            "format_error",
        )

    attempt_dir.mkdir(parents=True, exist_ok=True)
    html_path = attempt_dir / "index.html"
    html_path.write_text(html, encoding="utf-8")

    binfo = discover_chromium_browser()
    if not binfo["available"]:
        return (
            0.0,
            [CheckDetail(name="chrome_available", passed=False, detail="Browser Chromium/Chrome non trovato.")],
            {"kind": "web_cdp", "skipped_reason": "Chrome/Edge non installato su questo host", "html_path": str(html_path)},
            html,
            None,
        )

    served_html = _inject_error_hook(html).encode("utf-8")
    mode = str(check_spec.get("mode") or "interactive_website")

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(served_html)))
            self.end_headers()
            self.wfile.write(served_html)

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()

    with tempfile.TemporaryDirectory(prefix="prism_bench_cdp_", ignore_cleanup_errors=True) as td:
        browser = BrowserCdpController(profile_dir=Path(td) / "prof", artifacts_dir=attempt_dir)
        try:
            browser.start(headless=True, timeout_s=min(20.0, timeout_s))
            browser.navigate(f"http://127.0.0.1:{port}/")
            ws = browser._require_ws()

            def _eval(expr: str, *, await_promise: bool = False) -> Any:
                r = ws.call(
                    "Runtime.evaluate",
                    {"expression": expr, "returnByValue": True, "awaitPromise": await_promise},
                    timeout_s=10.0,
                )
                if r.get("exceptionDetails"):
                    return {"__eval_error__": str(r["exceptionDetails"])}
                return (r.get("result") or {}).get("value")

            errs = _eval("window.__prism_errors || []")
            js_errors = errs if isinstance(errs, list) else [str(errs)]

            if mode == "code_animation":
                info = _eval(
                    """(() => {
                      const qFirst = (root, sels) => { for (const s of sels) { const el = root.querySelector(s); if (el) return el; } return null; };
                      const c = qFirst(document, ['#stage', 'canvas']);
                      const btn = qFirst(document, ['#toggle-anim', '[data-toggle-anim]', 'button']);
                      const slider = qFirst(document, ['#speed-range', 'input[type="range"]']);
                      const r = c ? c.getBoundingClientRect() : null;
                      return {
                        has_canvas: !!c,
                        cw: r ? Math.round(r.width) : 0,
                        ch: r ? Math.round(r.height) : 0,
                        has_btn: !!btn,
                        btn_text_before: btn ? (btn.innerText || btn.textContent || '').trim() : '',
                        has_slider: !!slider,
                        has_raf: document.documentElement.outerHTML.includes('requestAnimationFrame'),
                      };
                    })()"""
                )
                if not isinstance(info, dict):
                    info = {}

                shot0 = browser.screenshot(with_som=False)
                p0 = Path(shot0["abs_path"])
                f0 = attempt_dir / "frame_0.png"
                p0.replace(f0)
                bytes0 = f0.read_bytes()

                time.sleep(0.55)

                shot1 = browser.screenshot(with_som=False)
                p1 = Path(shot1["abs_path"])
                f1 = attempt_dir / "frame_1.png"
                p1.replace(f1)
                bytes1 = f1.read_bytes()

                contrast = _png_luma_stddev(bytes1)
                motion_ratio = _png_motion_ratio(bytes0, bytes1)

                # Test interactive Play/Pause button & speed slider via DOM/CDP
                ctrl_probe = _eval(
                    """(() => {
                      const qFirst = (root, sels) => { for (const s of sels) { const el = root.querySelector(s); if (el) return el; } return null; };
                      const btn = qFirst(document, ['#toggle-anim', '[data-toggle-anim]', 'button']);
                      const slider = qFirst(document, ['#speed-range', 'input[type="range"]']);
                      let btnChanged = false;
                      if (btn) {
                        const sig = (el) => [
                          (el.innerText || el.textContent || '').trim(),
                          el.getAttribute('aria-pressed') || '',
                          el.getAttribute('aria-label') || '',
                          el.className || '',
                          JSON.stringify(el.dataset || {}),
                          el.innerHTML || '',
                        ].join('|');
                        const before = sig(btn);
                        btn.click();
                        const after = sig(btn);
                        btnChanged = before !== after;
                      }
                      let sliderOk = false;
                      if (slider) {
                        const prevVal = slider.value;
                        const maxVal = Number(slider.max || 3);
                        slider.value = String(maxVal);
                        slider.dispatchEvent(new Event('input', { bubbles: true }));
                        slider.dispatchEvent(new Event('change', { bubbles: true }));
                        sliderOk = slider.value !== prevVal || Number(slider.value) === maxVal;
                      }
                      return { btnChanged, sliderOk };
                    })()"""
                )
                if not isinstance(ctrl_probe, dict):
                    ctrl_probe = {}

                # Verify Pause actually froze canvas motion!
                time.sleep(0.15)
                shot_p0 = browser.screenshot(with_som=False)
                fp0 = Path(shot_p0["abs_path"])
                b_p0 = fp0.read_bytes()
                fp0.unlink(missing_ok=True)
                time.sleep(0.35)
                shot_p1 = browser.screenshot(with_som=False)
                fp1 = Path(shot_p1["abs_path"])
                b_p1 = fp1.read_bytes()
                fp1.unlink(missing_ok=True)
                paused_motion = _png_motion_ratio(b_p0, b_p1)
                pause_froze = bool(ctrl_probe.get("btnChanged")) and paused_motion < 0.001

                post_errs = _eval("window.__prism_errors || []")
                if isinstance(post_errs, list):
                    js_errors = post_errs

                checks = [
                    CheckDetail(
                        name="canvas_and_raf",
                        passed=bool(info.get("has_canvas")) and int(info.get("cw") or 0) >= 300 and int(info.get("ch") or 0) >= 180 and bool(info.get("has_raf")),
                        weight=1.5,
                        detail=f"Canvas {info.get('cw')}x{info.get('ch')}, rAF={info.get('has_raf')}",
                    ),
                    CheckDetail(
                        name="zero_js_errors",
                        passed=len(js_errors) == 0,
                        weight=1.5,
                        detail="0 errori JS runtime" if not js_errors else f"Errori JS: {js_errors[:2]}",
                    ),
                    CheckDetail(
                        name="visual_contrast",
                        passed=contrast >= 6.0,
                        weight=1.2,
                        detail=f"Contrasto luminanza stddev={contrast}",
                    ),
                    CheckDetail(
                        name="real_frame_motion",
                        passed=motion_ratio >= 0.0015,
                        weight=2.5,
                        detail=f"Pixel animati tra frame_0 e frame_1: {motion_ratio * 100:.2f}%",
                    ),
                    CheckDetail(
                        name="interactive_controls",
                        passed=bool(info.get("has_btn")) and bool(info.get("has_slider")) and bool(ctrl_probe.get("btnChanged")) and bool(ctrl_probe.get("sliderOk")),
                        weight=1.3,
                        detail=f"Toggle={ctrl_probe.get('btnChanged')}, Slider={ctrl_probe.get('sliderOk')}",
                    ),
                    CheckDetail(
                        name="pause_actually_freezes_loop",
                        passed=pause_froze,
                        weight=2.0,
                        detail=f"Moto dopo Pausa: {paused_motion * 100:.3f}% (atteso < 0.1%)",
                    ),
                ]
                score = _score_checks(checks)
                artifacts = {
                    "kind": "web_cdp",
                    "mode": "code_animation",
                    "screen_png": str(f1),
                    "frame0_png": str(f0),
                    "frame1_png": str(f1),
                    "html_path": str(html_path),
                    "stats": {
                        "canvas_w": info.get("cw", 0),
                        "canvas_h": info.get("ch", 0),
                        "contrast": contrast,
                        "motion_pct": round(motion_ratio * 100.0, 2),
                        "js_errors": len(js_errors),
                    },
                }
                fk: FailureKind | None = (
                    "runtime_error" if js_errors else (None if score >= 0.85 else "wrong_answer")
                )
                return score, checks, artifacts, html, fk

            # Default mode: interactive_website
            # Capture crisp initial hero screenshot BEFORE opening the modal overlay
            shot = browser.screenshot(with_som=False)
            p_shot = Path(shot["abs_path"])
            preview_png = attempt_dir / "web_preview.png"
            p_shot.replace(preview_png)
            contrast = _png_luma_stddev(preview_png.read_bytes())

            dom_probe = _eval(
                """(async () => {
                  const qFirst = (root, sels) => { for (const s of sels) { const el = root.querySelector(s); if (el) return el; } return null; };
                  const waitTick = () => new Promise(r => setTimeout(r, 90));
                  const styleText = Array.from(document.querySelectorAll('style')).map(s => s.textContent || '').join('\\n');
                  const hasKeyframes = /@keyframes/i.test(styleText);
                  const toggle = qFirst(document, ['#billing-toggle', '[data-billing-toggle]']);
                  const bodyBefore = (document.body.innerText || '');
                  let toggleChanged = false;
                  if (toggle) {
                    toggle.click();
                    await waitTick();
                    if ((document.body.innerText || '') !== bodyBefore) {
                      toggleChanged = true;
                    } else {
                      // Support segmented container toggles (<div id="billing-toggle"><button>Monthly</button><button>Yearly</button></div>)
                      // or wrapper containing <input type="checkbox">
                      const kids = Array.from(toggle.querySelectorAll('input, button, [role="tab"], [role="switch"], [data-period], [data-billing], .toggle-opt, label'));
                      for (const k of kids) {
                        k.click();
                        await waitTick();
                        if ((document.body.innerText || '') !== bodyBefore) {
                          toggleChanged = true;
                          break;
                        }
                      }
                    }
                  }
                  const filters = Array.from(document.querySelectorAll('[data-filter]'));
                  let filterWorked = false;
                  let cAll = 0;
                  let cFilt = 0;
                  const cardSel = document.querySelectorAll('[data-category]').length >= 2 ? '[data-category]' : '.card, article';
                  const visCards = () => Array.from(document.querySelectorAll(cardSel)).filter(el => {
                    const st = getComputedStyle(el);
                    return st.display !== 'none' && st.visibility !== 'hidden' && !el.hidden && el.offsetWidth > 0 && el.offsetHeight > 0;
                  });
                  const visCount = () => visCards().length;
                  if (filters.length >= 2) {
                    cAll = visCount();
                    const nonAll = filters.find(f => (f.getAttribute('data-filter') || '').toLowerCase() !== 'all') || filters[1];
                    nonAll.click();
                    cFilt = visCount();
                    filterWorked = cAll >= 2 && cFilt > 0 && cFilt < cAll;
                    const allBtn = filters.find(f => (f.getAttribute('data-filter') || '').toLowerCase() === 'all');
                    if (allBtn) allBtn.click();
                  }
                  const searchInp = qFirst(document, ['#plan-search', 'input[type="search"]']);
                  let searchWorked = false;
                  if (searchInp) {
                    const beforeSearch = visCount();
                    searchInp.value = 'zz_nomatch_prism_999';
                    searchInp.dispatchEvent(new Event('input', { bubbles: true }));
                    const zeroCount = visCount();
                    searchInp.value = '';
                    searchInp.dispatchEvent(new Event('input', { bubbles: true }));
                    const restoredCount = visCount();
                    searchWorked = beforeSearch >= 2 && zeroCount === 0 && restoredCount >= beforeSearch;
                  }
                  const openModal = qFirst(document, ['#open-modal', '[data-open-modal]']);
                  const modal = qFirst(document, ['#modal', '[role="dialog"]', 'dialog']);
                  let modalWorked = false;
                  let modalClosed = false;
                  if (openModal && modal) {
                    const isVisible = (el) => {
                      const st = getComputedStyle(el);
                      if (el.tagName === 'DIALOG') return !!el.open && st.display !== 'none';
                      return st.display !== 'none' && st.visibility !== 'hidden' && !el.hidden && (el.offsetWidth > 0 || el.offsetHeight > 0);
                    };
                    const beforeVis = isVisible(modal);
                    openModal.click();
                    const afterVis = isVisible(modal);
                    modalWorked = afterVis && !beforeVis;
                    if (modalWorked) {
                      const closeBtn = qFirst(modal, [
                        '#close-modal',
                        '[data-close-modal]',
                        'button[aria-label*="close" i]',
                        'button[aria-label*="chiudi" i]',
                        '.close',
                        '.modal-close',
                        'button',
                      ]);
                      if (closeBtn) closeBtn.click();
                      if (isVisible(modal)) {
                        document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
                      }
                      modalClosed = !isVisible(modal);
                    }
                  }
                  return {
                    has_keyframes: hasKeyframes,
                    has_toggle: !!toggle,
                    toggle_changed: toggleChanged,
                    filter_count: filters.length,
                    cards_all: cAll,
                    cards_filtered: cFilt,
                    filter_worked: filterWorked,
                    has_search: !!searchInp,
                    search_worked: searchWorked,
                    modal_worked: modalWorked,
                    modal_closed: modalClosed,
                    text_len: bodyBefore.trim().length,
                  };
                })()""",
                await_promise=True,
            )
            if not isinstance(dom_probe, dict):
                dom_probe = {}
            post_errs = _eval("window.__prism_errors || []")
            if isinstance(post_errs, list):
                js_errors = post_errs

            checks = [
                CheckDetail(
                    name="zero_js_errors",
                    passed=len(js_errors) == 0,
                    weight=1.5,
                    detail="0 errori JS runtime" if not js_errors else f"Errori JS: {js_errors[:2]}",
                ),
                CheckDetail(
                    name="billing_toggle_interactive",
                    passed=bool(dom_probe.get("has_toggle")) and bool(dom_probe.get("toggle_changed")),
                    weight=1.8,
                    detail=f"Toggle presente={dom_probe.get('has_toggle')}, muta prezzi={dom_probe.get('toggle_changed')}",
                ),
                CheckDetail(
                    name="category_filter_interactive",
                    passed=int(dom_probe.get("filter_count") or 0) >= 2 and bool(dom_probe.get("filter_worked")),
                    weight=1.8,
                    detail=f"Filtri={dom_probe.get('filter_count')}, filtraggio attivo={dom_probe.get('filter_worked')}",
                ),
                CheckDetail(
                    name="live_search_filter",
                    passed=bool(dom_probe.get("has_search")) and bool(dom_probe.get("search_worked")),
                    weight=1.8,
                    detail=f"Ricerca #plan-search presente={dom_probe.get('has_search')}, filtra live={dom_probe.get('search_worked')}",
                ),
                CheckDetail(
                    name="modal_open_and_close",
                    passed=bool(dom_probe.get("modal_worked")) and bool(dom_probe.get("modal_closed")),
                    weight=1.8,
                    detail=f"Modal apre={dom_probe.get('modal_worked')}, chiude={dom_probe.get('modal_closed')}",
                ),
                CheckDetail(
                    name="css_animation_and_visual",
                    passed=bool(dom_probe.get("has_keyframes")) and contrast >= 8.0 and int(dom_probe.get("text_len") or 0) >= 80,
                    weight=1.3,
                    detail=f"@keyframes={dom_probe.get('has_keyframes')}, contrasto={contrast}",
                ),
            ]
            score = _score_checks(checks)
            artifacts = {
                "kind": "web_cdp",
                "mode": "interactive_website",
                "screen_png": str(preview_png),
                "html_path": str(html_path),
                "stats": {
                    "contrast": contrast,
                    "js_errors": len(js_errors),
                    "filter_count": dom_probe.get("filter_count", 0),
                },
            }
            fk2: FailureKind | None = (
                "runtime_error" if js_errors else (None if score >= 0.85 else "wrong_answer")
            )
            return score, checks, artifacts, html, fk2
        except Exception as exc:
            return (
                0.0,
                [CheckDetail(name="web_cdp_exec", passed=False, detail=f"Errore CDP: {exc}")],
                {"kind": "web_cdp", "html_path": str(html_path)},
                html,
                "runtime_error",
            )
        finally:
            browser.stop()
            server.shutdown()
            server.server_close()
