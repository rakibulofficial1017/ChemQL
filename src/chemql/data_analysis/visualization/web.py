"""Show the interactive charts in the user's web browser.

``Window`` is a page that holds one or more charts (one per ``Tab``).  Calling
``Window.run()`` starts a small web server bound to ``127.0.0.1``, opens the
page with :mod:`webbrowser`, and keeps serving until the browser tab is closed
(or Ctrl+C is pressed).

The charts keep all of their logic in Python.  The page only displays the SVG
they produce and forwards mouse and keyboard events, so hovering, tooltips and
legend clicks behave exactly as before.

Only the standard library is used.
"""

from __future__ import annotations

import json
import re
import secrets
import sys
import threading
import time
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

from .svg import FONT_FAMILY, text_width

DEFAULT_HINT = (
    "Hover for details · click legend to hide · double-click to isolate · "
    "right-click for menu · t = theme"
)
_PROBE = "Hamburgefonstiv 0123456789 The quick brown fox jumps over the lazy dog"
_MAX_RPC = 1 << 20
_MAX_UPLOAD = 256 << 20
_IDLE_LIMIT = 180.0   # seconds without any contact before the server stops
_CLOSE_GRACE = 3.0    # seconds to wait after the tab says it is closing


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", text).strip("_") or "chart"


class Tab:
    """One page of a ``Window``.  Pass it as ``master=`` when creating a chart."""

    def __init__(self, window: "Window", name: str) -> None:
        self.window = window
        self.name = name
        self.chart: Any = None

    def attach(self, chart: Any) -> None:
        self.chart = chart

    def clear(self) -> None:
        self.chart = None


class Window:
    """A browser page showing charts, optionally on several tabs."""

    def __init__(
        self,
        title: str = "Chart",
        *,
        theme: str = "light",
        toolbar: bool = False,
        hint: str | None = None,
    ) -> None:
        if theme not in ("light", "dark"):
            raise ValueError("theme must be 'light' or 'dark'")
        self.title = title
        self.theme = theme
        self.toolbar = toolbar
        self.hint = DEFAULT_HINT if hint is None else hint
        self.tabs: list[Tab] = []
        self.active = 0
        self.stage_size: tuple[int, int] | None = None
        self.text_scale = 1.0
        self.status_text = ""
        self._error: str | None = None
        self._lock = threading.RLock()
        self._last_seen = time.monotonic()
        self._connected = False
        self._closing_since: float | None = None

    # ----- model ----------------------------------------------------------

    def add_tab(self, name: str) -> Tab:
        tab = Tab(self, name)
        self.tabs.append(tab)
        return tab

    @property
    def active_chart(self) -> Any:
        if 0 <= self.active < len(self.tabs):
            return self.tabs[self.active].chart
        return None

    def report_error(self, message: str) -> None:
        """Show ``message`` in a banner the next time the page updates."""
        self._error = message

    # ----- hooks for subclasses (custom controls) -------------------------

    def controls(self) -> list[dict] | None:
        return None

    def on_action(self, control: str, value: Any) -> None:
        raise ValueError(f"Unknown control: {control}")

    def on_upload(self, name: str, data: bytes) -> None:
        raise ValueError("This window does not accept files.")

    # ----- page state -----------------------------------------------------

    def ui_state(self) -> dict:
        chart = self.active_chart
        error, self._error = self._error, None
        return {
            "title": self.title,
            "theme": chart.theme_name if chart is not None else self.theme,
            "toolbar": self.toolbar,
            "hint": self.hint,
            "tabs": [tab.name for tab in self.tabs],
            "active": self.active,
            "controls": self.controls(),
            "status": self.status_text,
            "error": error,
        }

    def _frame(self, force: bool = False) -> dict:
        chart = self.active_chart
        if chart is None:
            width, height = self.stage_size or (800, 500)
            return {
                "base": "", "overlay": "", "cursor": "", "w": width, "h": height,
                "bg": "#1e1f24" if self.theme == "dark" else "#ffffff",
            }
        return chart.take_frame(force)

    def _reply(self, ui: bool = False, full: bool = False) -> dict:
        reply: dict[str, Any] = {"frame": self._frame(full)}
        if ui:
            reply["ui"] = self.ui_state()
        return reply

    def _fit(self, params: dict) -> None:
        width, height = int(params["w"]), int(params["h"])
        if width < 1 or height < 1:
            return
        self.stage_size = (width, height)
        probe = float(params.get("probe") or 0)
        expected = text_width(_PROBE, 1.0)
        if probe > 0 and expected > 0:
            self.text_scale = max(0.8, min(1.3, probe / expected))
        chart = self.active_chart
        if chart is not None:
            chart.resize(width, height)

    # ----- RPC methods (called from the page) -----------------------------

    def handle_rpc(self, method: str, params: dict) -> dict:
        with self._lock:
            handler = getattr(self, "_rpc_" + method, None)
            if handler is None or method.startswith("_"):
                raise ValueError(f"Unknown method: {method}")
            return handler(params or {})

    def _rpc_init(self, p: dict) -> dict:
        self._fit(p)
        return self._reply(ui=True, full=True)

    def _rpc_resize(self, p: dict) -> dict:
        self._fit(p)
        return self._reply(full=True)

    def _rpc_motion(self, p: dict) -> dict:
        chart = self.active_chart
        if chart is not None:
            chart.on_motion(float(p["x"]), float(p["y"]))
        return self._reply()

    def _rpc_leave(self, p: dict) -> dict:
        chart = self.active_chart
        if chart is not None:
            chart.on_leave()
        return self._reply()

    def _rpc_click(self, p: dict) -> dict:
        chart = self.active_chart
        if chart is not None:
            chart.on_click(float(p["x"]), float(p["y"]))
        return self._reply()

    def _rpc_dblclick(self, p: dict) -> dict:
        chart = self.active_chart
        if chart is not None:
            chart.on_double_click(float(p["x"]), float(p["y"]))
        return self._reply()

    def _rpc_key(self, p: dict) -> dict:
        chart = self.active_chart
        key = p.get("key")
        if chart is not None:
            if key == "t":
                chart.toggle_theme()
            elif key == "r":
                chart.show_all()
        return self._reply(ui=True)

    def _rpc_theme(self, p: dict) -> dict:
        name = p.get("name")
        if name not in ("light", "dark"):
            raise ValueError("theme must be 'light' or 'dark'")
        self.theme = name
        for tab in self.tabs:
            if tab.chart is not None:
                tab.chart.set_theme(name)
        return self._reply(ui=True, full=True)

    def _rpc_select_tab(self, p: dict) -> dict:
        index = int(p["index"])
        if not 0 <= index < len(self.tabs):
            raise ValueError("No such tab")
        self.active = index
        chart = self.active_chart
        if chart is not None and self.stage_size:
            chart.resize(*self.stage_size)
        return self._reply(ui=True, full=True)

    def _rpc_action(self, p: dict) -> dict:
        self.on_action(str(p.get("id")), p.get("value"))
        return self._reply(ui=True, full=True)

    def _rpc_export_svg(self, p: dict) -> dict:
        chart = self.active_chart
        if chart is None:
            raise ValueError("There is no chart to export.")
        name = self.tabs[self.active].name if len(self.tabs) > 1 else self.title
        return {"svg": chart.to_svg(), "name": _slug(name), "w": chart._w, "h": chart._h}

    def _rpc_print_terminal(self, p: dict) -> dict:
        chart = self.active_chart
        if chart is not None:
            chart.print_to_terminal()
        return {}

    def handle_upload(self, name: str, data: bytes) -> dict:
        with self._lock:
            self.on_upload(name, data)
            return self._reply(ui=True, full=True)

    # ----- serving --------------------------------------------------------

    def _touch(self) -> None:
        self._last_seen = time.monotonic()
        self._connected = True
        self._closing_since = None

    def _watch(self, server: ThreadingHTTPServer) -> None:
        while True:
            time.sleep(0.5)
            now = time.monotonic()
            closing = self._closing_since
            if closing is not None and now - closing > _CLOSE_GRACE:
                break
            if self._connected and now - self._last_seen > _IDLE_LIMIT:
                break
        server.shutdown()

    def run(self, *, open_browser: bool = True, port: int = 0) -> None:
        """Serve the page and open it in the browser; returns when it is closed."""
        token = secrets.token_urlsafe(16)
        server = ThreadingHTTPServer(("127.0.0.1", port), _Handler)
        server.daemon_threads = True
        server.window = self  # type: ignore[attr-defined]
        server.token = token  # type: ignore[attr-defined]
        actual = server.server_address[1]
        server.allowed_hosts = {  # type: ignore[attr-defined]
            f"127.0.0.1:{actual}", f"localhost:{actual}",
        }
        server.allowed_origins = {  # type: ignore[attr-defined]
            f"http://127.0.0.1:{actual}", f"http://localhost:{actual}",
        }
        server.nonce = secrets.token_urlsafe(12)  # type: ignore[attr-defined]
        url = f"http://127.0.0.1:{actual}/{token}/"
        self._last_seen = time.monotonic()
        self._connected = False
        self._closing_since = None
        threading.Thread(target=self._watch, args=(server,), daemon=True).start()
        opened = False
        if open_browser:
            try:
                opened = webbrowser.open(url)
            except Exception:  # pragma: no cover - platform specific
                opened = False
        if opened:
            print(f"Showing charts in your browser: {url}", file=sys.stderr)
        else:
            print(f"Open this address in your browser to see the charts: {url}",
                  file=sys.stderr)
        print("Close the browser tab or press Ctrl+C to stop.", file=sys.stderr)
        try:
            server.serve_forever(poll_interval=0.2)
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()

    def page(self, nonce: str) -> str:
        config = {"probe": _PROBE, "fontFamily": FONT_FAMILY, "ui": self.ui_state()}
        blob = json.dumps(config).replace("<", "\\u003c")
        return (
            _PAGE.replace("__NONCE__", nonce)
            .replace("__FONT__", FONT_FAMILY)
            .replace("__TITLE__", _html_escape(self.title))
            .replace("__CONFIG__", blob)
        )


def _html_escape(text: str) -> str:
    return (
        text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        .replace('"', "&quot;")
    )


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "ChartServer"

    def log_message(self, format: str, *args: Any) -> None:  # silence request log
        pass

    # ----- helpers --------------------------------------------------------

    def _send(self, status: int, body: bytes, content_type: str,
              extra: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, payload: dict, status: int = 200) -> None:
        self._send(status, json.dumps(payload).encode(), "application/json")

    def _route(self) -> tuple[str, dict] | None:
        server = self.server
        if self.headers.get("Host", "") not in server.allowed_hosts:  # type: ignore[attr-defined]
            self._json({"error": "Forbidden"}, 403)
            return None
        origin = self.headers.get("Origin")
        if origin and origin not in server.allowed_origins:  # type: ignore[attr-defined]
            self._json({"error": "Forbidden"}, 403)
            return None
        parts = urlsplit(self.path)
        prefix = f"/{server.token}/"  # type: ignore[attr-defined]
        if not parts.path.startswith(prefix):
            self._json({"error": "Not found"}, 404)
            return None
        return parts.path[len(prefix):], parse_qs(parts.query)

    def _body(self, limit: int) -> bytes | None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = -1
        if length < 0 or length > limit:
            self.close_connection = True
            self._json({"error": "Request too large."}, 413)
            return None
        return self.rfile.read(length) if length else b""

    # ----- verbs ----------------------------------------------------------

    def do_GET(self) -> None:
        route = self._route()
        if route is None:
            return
        name, _ = route
        window: Window = self.server.window  # type: ignore[attr-defined]
        if name != "":
            self._json({"error": "Not found"}, 404)
            return
        with window._lock:
            window._touch()
            nonce = self.server.nonce  # type: ignore[attr-defined]
            body = window.page(nonce).encode()
        csp = (
            "default-src 'none'; "
            f"script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; "
            "connect-src 'self'; img-src blob: data:; base-uri 'none'; form-action 'none'"
        )
        self._send(200, body, "text/html; charset=utf-8", {"Content-Security-Policy": csp})

    def do_POST(self) -> None:
        route = self._route()
        if route is None:
            return
        name, query = route
        window: Window = self.server.window  # type: ignore[attr-defined]
        if name == "close":
            self._body(_MAX_RPC)
            window._closing_since = time.monotonic()
            self._send(204, b"", "text/plain")
            return
        window._touch()
        if name == "ping":
            self._body(_MAX_RPC)
            self._send(204, b"", "text/plain")
            return
        try:
            if name == "rpc":
                raw = self._body(_MAX_RPC)
                if raw is None:
                    return
                request = json.loads(raw or b"{}")
                result = window.handle_rpc(str(request.get("method")), request.get("params"))
            elif name == "upload":
                raw = self._body(_MAX_UPLOAD)
                if raw is None:
                    return
                filename = (query.get("name") or ["upload"])[0]
                result = window.handle_upload(filename, raw)
            else:
                self._body(_MAX_RPC)
                self._json({"error": "Not found"}, 404)
                return
        except (ValueError, TypeError, KeyError) as exc:
            self._json({"error": str(exc) or type(exc).__name__})
            return
        except Exception as exc:  # keep the server alive; show the problem
            traceback.print_exc()
            self._json({"error": f"{type(exc).__name__}: {exc}"})
            return
        self._json(result)


_PAGE = r"""<!doctype html>
<html lang="en" data-theme="light">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style nonce="__NONCE__">
:root{--bg:#fff;--fg:#222;--muted:#777;--line:#d9d9de;--panel:#f4f4f6;--accent:#4e79a7;--err:#b3261e}
:root[data-theme=dark]{--bg:#1e1f24;--fg:#e8e8e8;--muted:#9aa0a6;--line:#33353c;--panel:#26282e;--accent:#7aa2d4;--err:#f2b8b5}
html,body{height:100%;margin:0}
body{display:flex;flex-direction:column;background:var(--bg);color:var(--fg);font:13px/1.4 __FONT__}
[hidden]{display:none!important}
#toolbar{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:6px 10px;color:var(--muted)}
#toolbar label{display:flex;align-items:center;gap:6px;color:var(--fg);white-space:nowrap}
#tabs{display:flex;gap:2px;padding:0 8px;border-bottom:1px solid var(--line);overflow-x:auto}
#tabs button{font:inherit;color:var(--muted);background:none;border:1px solid transparent;border-bottom:0;padding:6px 14px;border-radius:6px 6px 0 0;cursor:pointer}
#tabs button[aria-selected=true]{color:var(--fg);background:var(--panel);border-color:var(--line)}
#controls{display:flex;flex-wrap:wrap;align-items:flex-end;gap:12px;padding:8px 10px;border-bottom:1px solid var(--line)}
#controls .field{display:flex;flex-direction:column;gap:2px}
#controls .field span{color:var(--muted);font-size:12px}
#controls select,#controls button,#controls .btn{font:inherit;color:var(--fg);background:var(--panel);border:1px solid var(--line);border-radius:4px;padding:4px 8px}
#controls button,#controls .btn{cursor:pointer}
#banner{padding:6px 10px;color:var(--err);border-bottom:1px solid var(--line)}
#stage{flex:1;min-height:0;position:relative;overflow:hidden;user-select:none;-webkit-user-select:none}
#svg{position:absolute;left:0;top:0;display:block}
#overlay{pointer-events:none}
#status{padding:4px 10px;color:var(--muted);border-top:1px solid var(--line)}
#menu{position:fixed;z-index:10;min-width:190px;padding:4px 0;background:var(--panel);border:1px solid var(--line);border-radius:6px;box-shadow:0 4px 16px rgba(0,0,0,.25)}
#menu button{display:block;width:100%;text-align:left;font:inherit;color:var(--fg);background:none;border:0;padding:6px 14px;cursor:pointer}
#menu button:hover,#menu button:focus{background:var(--accent);color:#fff;outline:none}
#menu hr{border:0;border-top:1px solid var(--line);margin:4px 0}
</style>
</head>
<body>
<div id="toolbar" hidden><span id="hint"></span><label><input type="checkbox" id="dark"> Dark mode</label></div>
<div id="tabs" role="tablist" hidden></div>
<div id="controls" hidden></div>
<div id="banner" role="alert" hidden></div>
<div id="stage">
<svg id="svg" xmlns="http://www.w3.org/2000/svg" width="800" height="500">
<rect id="bg" width="100%" height="100%" fill="#ffffff"></rect>
<g id="base"></g><g id="overlay"></g>
</svg>
</div>
<div id="status" hidden></div>
<div id="menu" role="menu" hidden></div>
<script nonce="__NONCE__">
(() => {
"use strict";
const CONFIG = __CONFIG__;
const $ = (id) => document.getElementById(id);
const stage = $("stage"), svg = $("svg"), baseG = $("base"), overlayG = $("overlay"), bgRect = $("bg");
const menu = $("menu"), banner = $("banner");

// ---- requests: one at a time, in order; pointer moves are coalesced ------
async function rpc(method, params) {
  const res = await fetch("rpc", {
    method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify({method, params: params || {}}),
  });
  if (!res.ok) throw new Error("Server error " + res.status);
  return res.json();
}
const jobs = [];
let running = false;
function enqueue(method, params, coalesce) {
  if (coalesce) {
    const i = jobs.findIndex((j) => j.method === method);
    if (i >= 0) jobs.splice(i, 1);
  }
  jobs.push({method, params});
  pump();
}
async function pump() {
  if (running) return;
  running = true;
  while (jobs.length) {
    const job = jobs.shift();
    try { handle(await rpc(job.method, job.params)); }
    catch (err) { setBanner("Lost connection to the chart server. Close this tab and run again."); jobs.length = 0; }
  }
  running = false;
}
function handle(r) {
  if (r.error) setBanner(r.error);
  if (r.ui) applyUi(r.ui);
  if (r.frame) applyFrame(r.frame);
}

// ---- drawing --------------------------------------------------------------
function applyFrame(f) {
  if (f.base !== null && f.base !== undefined) baseG.innerHTML = f.base;
  overlayG.innerHTML = f.overlay || "";
  svg.setAttribute("width", f.w);
  svg.setAttribute("height", f.h);
  bgRect.setAttribute("fill", f.bg);
  stage.style.background = f.bg;
  stage.style.cursor = f.cursor || "default";
}
function setBanner(text) { banner.textContent = text || ""; banner.hidden = !text; }

// ---- page chrome ------------------------------------------------------------
let tabsSig = "";
function applyUi(ui) {
  document.documentElement.dataset.theme = ui.theme;
  document.title = ui.title;
  $("toolbar").hidden = !ui.toolbar;
  $("hint").textContent = ui.hint || "";
  $("dark").checked = ui.theme === "dark";
  const sig = JSON.stringify([ui.tabs, ui.active]);
  if (sig !== tabsSig) {
    tabsSig = sig;
    const bar = $("tabs");
    bar.replaceChildren();
    ui.tabs.forEach((name, index) => {
      const b = document.createElement("button");
      b.setAttribute("role", "tab");
      b.setAttribute("aria-selected", String(index === ui.active));
      b.textContent = name;
      b.addEventListener("click", () => { if (index !== ui.active) enqueue("select_tab", {index}); });
      bar.appendChild(b);
    });
    bar.hidden = ui.tabs.length < 2;
  }
  renderControls(ui.controls);
  const status = $("status");
  status.textContent = ui.status || "";
  status.hidden = !ui.status;
  setBanner(ui.error || "");
}

// ---- optional controls (used by the spreadsheet dashboard) -------------------
const bar = $("controls");
function ctlSig(c) { return JSON.stringify([c.type, c.label, c.options || null, c.accept || null, c.size || null]); }
function buildControl(c) {
  let node;
  if (c.type === "file") {
    node = document.createElement("label");
    node.className = "btn";
    node.append(c.label);
    const input = document.createElement("input");
    input.type = "file"; input.hidden = true;
    if (c.accept) input.accept = c.accept;
    input.addEventListener("change", () => {
      const file = input.files && input.files[0];
      if (file) upload(file);
      input.value = "";
    });
    node.appendChild(input);
  } else if (c.type === "button") {
    node = document.createElement("button");
    node.type = "button";
    node.textContent = c.label;
    node.addEventListener("click", () => enqueue("action", {id: c.id, value: null}));
  } else {
    node = document.createElement("label");
    node.className = "field";
    const span = document.createElement("span");
    span.textContent = c.label;
    const sel = document.createElement("select");
    if (c.type === "multiselect") { sel.multiple = true; sel.size = c.size || 4; }
    (c.options || []).forEach((o) => {
      const opt = document.createElement("option");
      opt.value = o; opt.textContent = o;
      sel.appendChild(opt);
    });
    sel.addEventListener("change", () => {
      const value = c.type === "multiselect"
        ? Array.from(sel.selectedOptions).map((o) => o.value) : sel.value;
      enqueue("action", {id: c.id, value});
    });
    node.append(span, sel);
  }
  return node;
}
function setControlValue(node, c) {
  const sel = node.querySelector("select");
  if (!sel) return;
  if (c.type === "multiselect") {
    const wanted = new Set(c.value || []);
    Array.from(sel.options).forEach((o) => { o.selected = wanted.has(o.value); });
  } else if (c.value !== undefined && c.value !== null) {
    sel.value = c.value;
  }
}
function renderControls(list) {
  list = list || [];
  bar.hidden = list.length === 0;
  const wanted = new Set(list.map((c) => c.id));
  Array.from(bar.children).forEach((n) => { if (!wanted.has(n.dataset.id)) n.remove(); });
  list.forEach((c, i) => {
    let node = Array.from(bar.children).find((n) => n.dataset.id === c.id);
    if (node && node.dataset.sig !== ctlSig(c)) { node.remove(); node = null; }
    if (!node) { node = buildControl(c); node.dataset.id = c.id; node.dataset.sig = ctlSig(c); }
    bar.insertBefore(node, bar.children[i] || null);
    setControlValue(node, c);
  });
}
async function upload(file) {
  try {
    const res = await fetch("upload?name=" + encodeURIComponent(file.name), {method: "POST", body: file});
    handle(await res.json());
  } catch (err) { setBanner("Could not send the file: " + err); }
}
$("dark").addEventListener("change", (e) => enqueue("theme", {name: e.target.checked ? "dark" : "light"}));

// ---- pointer and keyboard ----------------------------------------------------
function pos(e) { const r = svg.getBoundingClientRect(); return {x: e.clientX - r.left, y: e.clientY - r.top}; }
svg.addEventListener("mousemove", (e) => enqueue("motion", pos(e), true));
svg.addEventListener("mouseleave", () => enqueue("leave", {}, true));
svg.addEventListener("click", (e) => {
  closeMenu();
  if (e.detail === 1) enqueue("click", pos(e));
  else if (e.detail === 2) enqueue("dblclick", pos(e));
});
window.addEventListener("keydown", (e) => {
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  if (/^(INPUT|SELECT|TEXTAREA)$/.test((e.target && e.target.tagName) || "")) return;
  const k = e.key.toLowerCase();
  if (k === "t" || k === "r") enqueue("key", {key: k});
  else if (k === "escape") closeMenu();
});

// ---- context menu ---------------------------------------------------------------
const MENU = [
  ["Toggle dark mode (t)", () => enqueue("key", {key: "t"})],
  ["Show all series (r)", () => enqueue("key", {key: "r"})],
  null,
  ["Save as PNG…", () => exportChart("png")],
  ["Save as SVG…", () => exportChart("svg")],
  ["Print chart in terminal", () => enqueue("print_terminal", {})],
];
function openMenu(x, y) {
  menu.replaceChildren();
  MENU.forEach((item) => {
    if (!item) { menu.appendChild(document.createElement("hr")); return; }
    const b = document.createElement("button");
    b.type = "button"; b.setAttribute("role", "menuitem"); b.textContent = item[0];
    b.addEventListener("click", () => { closeMenu(); item[1](); });
    menu.appendChild(b);
  });
  menu.hidden = false;
  menu.style.left = Math.max(0, Math.min(x, window.innerWidth - menu.offsetWidth - 4)) + "px";
  menu.style.top = Math.max(0, Math.min(y, window.innerHeight - menu.offsetHeight - 4)) + "px";
}
function closeMenu() { menu.hidden = true; }
svg.addEventListener("contextmenu", (e) => { e.preventDefault(); openMenu(e.clientX, e.clientY); });
document.addEventListener("click", (e) => { if (!menu.contains(e.target)) closeMenu(); });
window.addEventListener("blur", closeMenu);

function download(blob, name) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url; a.download = name;
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}
async function exportChart(kind) {
  let r;
  try { r = await rpc("export_svg"); } catch (err) { setBanner(String(err)); return; }
  if (r.error) { setBanner(r.error); return; }
  if (kind === "svg") { download(new Blob([r.svg], {type: "image/svg+xml"}), r.name + ".svg"); return; }
  const url = URL.createObjectURL(new Blob([r.svg], {type: "image/svg+xml;charset=utf-8"}));
  const img = new Image();
  img.onload = () => {
    const scale = 2;
    const canvas = document.createElement("canvas");
    canvas.width = Math.round(r.w * scale); canvas.height = Math.round(r.h * scale);
    canvas.getContext("2d").drawImage(img, 0, 0, canvas.width, canvas.height);
    URL.revokeObjectURL(url);
    canvas.toBlob((blob) => { if (blob) download(blob, r.name + ".png"); }, "image/png");
  };
  img.onerror = () => { URL.revokeObjectURL(url); setBanner("Could not render the PNG; try SVG instead."); };
  img.src = url;
}

// ---- start-up, resizing, shutdown --------------------------------------------------
function probe() {
  const ctx = document.createElement("canvas").getContext("2d");
  ctx.font = "100px " + CONFIG.fontFamily;
  return ctx.measureText(CONFIG.probe).width / 100;
}
function size() { return {w: Math.floor(stage.clientWidth), h: Math.floor(stage.clientHeight), probe: probe()}; }
applyUi(CONFIG.ui);
enqueue("init", size());
new ResizeObserver(() => enqueue("resize", size(), true)).observe(stage);
setInterval(() => { fetch("ping", {method: "POST"}).catch(() => {}); }, 5000);
window.addEventListener("pagehide", () => { navigator.sendBeacon("close"); });
window.addEventListener("pageshow", (e) => { if (e.persisted) location.reload(); });
})();
</script>
</body>
</html>
"""
