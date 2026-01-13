#!/usr/bin/env python3
"""
Local Web viewer for batch runs under docs/deploy/web_runs.

Zero external dependencies (stdlib only).

Start:
  python scripts/web_runs_viewer.py --runs-root docs/deploy/web_runs --port 7862

Then open:
  http://127.0.0.1:7862/
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import posixpath
import sys
from dataclasses import dataclass
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit


@dataclass(frozen=True)
class RunEntry:
    path: str  # relative to runs_root, posix-like (batch/app/task)
    meta_exists: bool
    events_exists: bool
    files_count: int
    meta: dict[str, Any] | None


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _safe_join(root: Path, rel_url_path: str) -> Path | None:
    rel_url_path = rel_url_path.lstrip("/")
    rel_url_path = posixpath.normpath(rel_url_path)
    if rel_url_path.startswith("../") or rel_url_path == "..":
        return None
    candidate = (root / rel_url_path).resolve()
    try:
        candidate.relative_to(root)
    except Exception:
        return None
    return candidate


def _iter_batches(runs_root: Path) -> list[str]:
    if not runs_root.exists():
        return []
    batches: list[str] = []
    for p in runs_root.iterdir():
        if p.is_dir():
            batches.append(p.name)
    return sorted(batches, reverse=True)


def _iter_runs(runs_root: Path, batch: str, include_meta: bool) -> list[RunEntry]:
    batch_dir = runs_root / batch
    if not batch_dir.exists():
        return []

    entries: list[RunEntry] = []
    for app_dir in batch_dir.iterdir():
        if not app_dir.is_dir():
            continue
        for task_dir in app_dir.iterdir():
            if not task_dir.is_dir():
                continue
            meta_path = task_dir / "meta.json"
            events_path = task_dir / "events.ndjson"
            files_dir = task_dir / "files"
            files_count = 0
            try:
                if files_dir.exists():
                    files_count = sum(1 for _ in files_dir.iterdir() if _.is_file())
            except Exception:
                files_count = 0

            rel = f"{batch}/{app_dir.name}/{task_dir.name}"
            meta_obj = _read_json(meta_path) if include_meta and meta_path.exists() else None
            entries.append(
                RunEntry(
                    path=rel,
                    meta_exists=meta_path.exists(),
                    events_exists=events_path.exists(),
                    files_count=files_count,
                    meta=meta_obj,
                )
            )

    def sort_key(e: RunEntry) -> tuple:
        meta = e.meta or {}
        updated_at = meta.get("updated_at") or meta.get("created_at") or ""
        # Prefer newer timestamps; keep stable tiebreaker by path.
        return (updated_at, e.path)

    entries.sort(key=sort_key, reverse=True)
    return entries


def _guess_content_type(path: Path) -> str:
    if path.suffix.lower() == ".ndjson":
        return "application/x-ndjson; charset=utf-8"
    ctype, _ = mimetypes.guess_type(str(path))
    return ctype or "application/octet-stream"


INDEX_HTML = r"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>AutoGLM Web Runs Viewer</title>
  <style>
    :root { color-scheme: light dark; }
    body { margin: 0; font-family: ui-sans-serif, system-ui, -apple-system, Segoe UI, Roboto, Helvetica, Arial, "Apple Color Emoji", "Segoe UI Emoji"; }
    header { padding: 12px 16px; border-bottom: 1px solid #3333; display: flex; gap: 12px; align-items: center; }
    header .title { font-weight: 700; }
    header .hint { opacity: 0.8; font-size: 12px; }
    .layout { display: flex; height: calc(100vh - 49px); }
    .pane { border-right: 1px solid #3333; overflow: auto; }
    .pane.left { width: 380px; }
    .pane.right { flex: 1; border-right: none; }
    .section { padding: 12px 16px; }
    .label { font-size: 12px; opacity: 0.8; margin-bottom: 6px; }
    .list { display: grid; gap: 6px; }
    .item { padding: 10px 12px; border: 1px solid #3333; border-radius: 8px; cursor: pointer; }
    .item:hover { border-color: #8888; }
    .item.active { outline: 2px solid #2b7cff66; }
    .row { display: flex; gap: 8px; align-items: baseline; justify-content: space-between; }
    .mono { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, "Liberation Mono", monospace; font-size: 12px; }
    .muted { opacity: 0.75; }
    .badges { display: flex; gap: 6px; flex-wrap: wrap; }
    .badge { padding: 2px 6px; border: 1px solid #3333; border-radius: 999px; font-size: 12px; }
    input[type="search"] { width: 100%; padding: 10px 12px; border-radius: 8px; border: 1px solid #3333; background: transparent; color: inherit; }
    pre { white-space: pre-wrap; word-break: break-word; margin: 0; }
    .grid-img { display: grid; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); gap: 10px; }
    .card { border: 1px solid #3333; border-radius: 10px; overflow: hidden; }
    .card img { width: 100%; display: block; background: #0001; }
    .card .cap { padding: 8px 10px; }
    .btn { padding: 8px 10px; border: 1px solid #3333; background: transparent; color: inherit; border-radius: 8px; cursor: pointer; }
    .btn:hover { border-color: #8888; }
    a { color: inherit; }
  </style>
</head>
<body>
  <header>
    <div class="title">AutoGLM Web Runs Viewer</div>
    <div class="hint mono" id="runsRoot"></div>
  </header>
  <div class="layout">
    <div class="pane left">
      <div class="section">
        <div class="label">Batches</div>
        <div class="list" id="batches"></div>
      </div>
      <div class="section">
        <div class="label">Runs</div>
        <input id="runFilter" type="search" placeholder="Filter runs (bundle/app/task/status)..." />
        <div style="height: 10px"></div>
        <div class="list" id="runs"></div>
      </div>
    </div>
    <div class="pane right">
      <div class="section" id="details">
        <div class="muted">Select a batch/run on the left.</div>
      </div>
    </div>
  </div>
  <script>
    const $ = (id) => document.getElementById(id);
    const state = { batch: null, run: null, runs: [] };

    function esc(s) {
      return (s ?? "").toString().replace(/[&<>"']/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
    }

    async function api(path) {
      const r = await fetch(path, { cache: "no-store" });
      if (!r.ok) throw new Error(`${r.status} ${r.statusText}`);
      return await r.json();
    }

    function renderBatches(batches) {
      const el = $("batches");
      el.innerHTML = "";
      for (const b of batches) {
        const div = document.createElement("div");
        div.className = "item" + (state.batch === b ? " active" : "");
        div.innerHTML = `<div class="row"><div class="mono">${esc(b)}</div></div>`;
        div.onclick = () => selectBatch(b);
        el.appendChild(div);
      }
    }

    function renderRuns(entries) {
      const el = $("runs");
      el.innerHTML = "";
      for (const e of entries) {
        const meta = e.meta || {};
        const status = meta.status || (e.meta_exists ? "UNKNOWN" : "NO_META");
        const bundle = meta.bundle_name || "";
        const taskIndex = meta.task_index ?? "";
        const div = document.createElement("div");
        div.className = "item" + (state.run === e.path ? " active" : "");
        div.innerHTML = `
          <div class="row">
            <div class="mono">${esc(e.path)}</div>
          </div>
          <div class="badges" style="margin-top: 6px">
            <span class="badge">${esc(status)}</span>
            <span class="badge">files=${esc(e.files_count)}</span>
            ${e.events_exists ? `<span class="badge">events</span>` : `<span class="badge muted">no-events</span>`}
            ${bundle ? `<span class="badge mono">${esc(bundle)}</span>` : ""}
            ${taskIndex !== "" ? `<span class="badge">t${esc(taskIndex)}</span>` : ""}
          </div>
        `;
        div.onclick = () => selectRun(e.path);
        el.appendChild(div);
      }
    }

    function applyRunFilter() {
      const q = $("runFilter").value.trim().toLowerCase();
      if (!q) return renderRuns(state.runs);
      const filtered = state.runs.filter((e) => {
        const meta = e.meta || {};
        const hay = [
          e.path,
          meta.status,
          meta.bundle_name,
          meta.ability,
          meta.device_id,
          meta.task,
        ].filter(Boolean).join(" ").toLowerCase();
        return hay.includes(q);
      });
      renderRuns(filtered);
    }

    async function selectBatch(batch) {
      state.batch = batch;
      state.run = null;
      $("details").innerHTML = `<div class="muted">Loading runs...</div>`;
      renderBatches(await api("/api/batches")); // refresh highlight
      const runs = await api(`/api/runs?batch=${encodeURIComponent(batch)}&meta=1`);
      state.runs = runs.entries || [];
      renderRuns(state.runs);
      $("details").innerHTML = `<div class="muted">Select a run.</div>`;
    }

    async function selectRun(runPath) {
      state.run = runPath;
      applyRunFilter();
      $("details").innerHTML = `<div class="muted">Loading run...</div>`;
      const info = await api(`/api/run?path=${encodeURIComponent(runPath)}`);
      const meta = info.meta || {};
      const files = info.files || [];
      const images = files.filter((f) => f.toLowerCase().endsWith(".png")).sort();
      const linkBase = `/web_runs/${runPath}`;
      const metaUrl = `${linkBase}/meta.json`;
      const eventsUrl = `${linkBase}/events.ndjson`;

      let html = `
        <div class="row">
          <div>
            <div class="mono">${esc(runPath)}</div>
            <div class="muted" style="margin-top: 4px">status=${esc(meta.status || "UNKNOWN")} device=${esc(meta.device_id || "")} model=${esc(meta.model || "")}</div>
          </div>
          <div style="display:flex; gap:8px; align-items:center">
            <a class="btn mono" href="${esc(metaUrl)}" target="_blank" rel="noreferrer">meta.json</a>
            <a class="btn mono" href="${esc(eventsUrl)}" target="_blank" rel="noreferrer">events.ndjson</a>
            <button class="btn" id="reloadBtn">Reload</button>
          </div>
        </div>
        <div style="height: 12px"></div>
        <div class="label">Meta</div>
        <div class="card"><div class="cap"><pre class="mono">${esc(JSON.stringify(meta, null, 2))}</pre></div></div>
        <div style="height: 14px"></div>
        <div class="label">Images (${images.length})</div>
        <div class="grid-img">
          ${images.map((name) => `
            <div class="card">
              <a href="${esc(linkBase + "/files/" + name)}" target="_blank" rel="noreferrer">
                <img loading="lazy" src="${esc(linkBase + "/files/" + name)}" />
              </a>
              <div class="cap"><div class="mono">${esc(name)}</div></div>
            </div>
          `).join("")}
        </div>
        <div style="height: 14px"></div>
        <div class="label">Events (tail)</div>
        <div class="card"><div class="cap"><pre class="mono" id="eventsPre">Loading...</pre></div></div>
      `;

      $("details").innerHTML = html;
      $("reloadBtn").onclick = () => selectRun(runPath);

      try {
        const r = await fetch(eventsUrl, { cache: "no-store" });
        if (!r.ok) throw new Error(`${r.status} ${r.statusText}`);
        const text = await r.text();
        const lines = text.split(/\r?\n/).filter((l) => l.trim().length > 0);
        const tail = lines.slice(Math.max(0, lines.length - 200));
        $("eventsPre").textContent = tail.join("\n");
      } catch (e) {
        $("eventsPre").textContent = `Failed to load events: ${e}`;
      }
    }

    async function init() {
      const root = await api("/api/info");
      $("runsRoot").textContent = `runs_root=${root.runs_root}`;
      const batches = await api("/api/batches");
      renderBatches(batches.batches || []);
      $("runFilter").addEventListener("input", applyRunFilter);
    }

    init().catch((e) => {
      $("details").innerHTML = `<div class="mono">Init failed: ${esc(e.toString())}</div>`;
    });
  </script>
</body>
</html>
"""


class RunsViewerHandler(BaseHTTPRequestHandler):
    server: "RunsViewerServer"  # type: ignore[assignment]

    def log_message(self, fmt: str, *args: Any) -> None:
        # Keep console tidy.
        sys.stderr.write(
            "%s - - [%s] %s\n"
            % (
                self.client_address[0],
                datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                fmt % args,
            )
        )

    def _send_json(self, obj: Any, status: int = 200) -> None:
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _send_text(self, text: str, status: int = 200, content_type: str = "text/html; charset=utf-8") -> None:
        data = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _send_file(self, path: Path) -> None:
        try:
            st = path.stat()
            ctype = _guess_content_type(path)
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(st.st_size))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            with path.open("rb") as f:
                while True:
                    chunk = f.read(1024 * 256)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
        except FileNotFoundError:
            self.send_error(HTTPStatus.NOT_FOUND, "Not found")
        except Exception as e:
            self.send_error(HTTPStatus.INTERNAL_SERVER_ERROR, f"Failed to read file: {e}")

    def do_GET(self) -> None:
        u = urlsplit(self.path)
        path = u.path or "/"
        qs = parse_qs(u.query or "")

        if path == "/" or path == "/index.html":
            return self._send_text(INDEX_HTML)

        if path == "/api/info":
            return self._send_json({"runs_root": str(self.server.runs_root)})

        if path == "/api/batches":
            batches = _iter_batches(self.server.runs_root)
            return self._send_json({"batches": batches})

        if path == "/api/runs":
            batch = (qs.get("batch") or [""])[0].strip()
            include_meta = ((qs.get("meta") or ["0"])[0] or "0").lower() in ("1", "true", "yes", "on")
            if not batch:
                return self._send_json({"error": "missing batch"}, status=400)
            entries = _iter_runs(self.server.runs_root, batch=batch, include_meta=include_meta)
            payload = {
                "batch": batch,
                "count": len(entries),
                "entries": [
                    {
                        "path": e.path,
                        "meta_exists": e.meta_exists,
                        "events_exists": e.events_exists,
                        "files_count": e.files_count,
                        "meta": e.meta,
                    }
                    for e in entries
                ],
            }
            return self._send_json(payload)

        if path == "/api/run":
            rel = (qs.get("path") or [""])[0].strip()
            if not rel:
                return self._send_json({"error": "missing path"}, status=400)

            rel_posix = rel.replace("\\", "/").strip("/")
            run_dir = _safe_join(self.server.runs_root, rel_posix)
            if not run_dir or not run_dir.exists() or not run_dir.is_dir():
                return self._send_json({"error": "run_dir not found"}, status=404)

            meta = _read_json(run_dir / "meta.json")
            files_dir = run_dir / "files"
            files: list[str] = []
            try:
                if files_dir.exists():
                    for p in files_dir.iterdir():
                        if p.is_file():
                            files.append(p.name)
            except Exception:
                files = []
            files.sort()
            return self._send_json(
                {
                    "path": rel_posix,
                    "meta": meta,
                    "files": files,
                    "has_events": (run_dir / "events.ndjson").exists(),
                }
            )

        if path.startswith("/web_runs/"):
            rel_url_path = unquote(path[len("/web_runs/") :])
            rel_url_path = rel_url_path.replace("\\", "/")
            file_path = _safe_join(self.server.runs_root, rel_url_path)
            if not file_path or not file_path.exists() or not file_path.is_file():
                return self.send_error(HTTPStatus.NOT_FOUND, "Not found")
            return self._send_file(file_path)

        return self.send_error(HTTPStatus.NOT_FOUND, "Not found")


class RunsViewerServer(ThreadingHTTPServer):
    def __init__(self, server_address: tuple[str, int], runs_root: Path):
        super().__init__(server_address, RunsViewerHandler)
        self.runs_root = runs_root


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Local Web viewer for docs/deploy/web_runs (stdlib only).")
    p.add_argument("--runs-root", default=str(Path("docs/deploy/web_runs")))
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=int(os.getenv("PHONE_AGENT_WEB_PORT", "7862")))
    return p.parse_args()


def main() -> int:
    args = parse_args()
    runs_root = Path(args.runs_root).expanduser().resolve()
    server = RunsViewerServer((args.host, int(args.port)), runs_root=runs_root)
    print(f"[web] runs_root={runs_root}")
    print(f"[web] url=http://{args.host}:{args.port}/")
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        print("\n[web] stopping...")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

