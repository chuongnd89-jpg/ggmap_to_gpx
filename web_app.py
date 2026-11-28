"""Local Web UI for Google My Maps -> GPX Exporter (pure Python stdlib)."""

from __future__ import annotations

import argparse
import io
import json
import socket
import threading
import urllib.parse
import webbrowser
import zipfile
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from mymaps_gpx import MapLayer, ParsedMap, build_gpx, compute_layer_preview, fetch_map_layers, sanitize_filename

_CACHE_LOCK = threading.Lock()
_MAP_CACHE: dict[str, ParsedMap] = {}


def _downsample_preview(layer: MapLayer, max_points: int = 180) -> dict[str, Any]:
    """Return normalized 0..100 SVG polyline coordinates & waypoint dots for preview."""
    preview = compute_layer_preview(layer, canvas_size=100.0, pad=8.0, max_points=max_points)
    return {
        "polylines": preview["polylines"],
        "dots": [[d["x"], d["y"]] for d in preview["dots"]],
    }


def _serialize_map(parsed: ParsedMap) -> dict[str, Any]:
    return {
        "mid": parsed.mid,
        "title": parsed.title,
        "source": parsed.source,
        "layers": [
            {
                "index": layer.index,
                "layer_id": layer.layer_id,
                "name": layer.name,
                "distance_km": round(layer.total_distance_km, 2),
                "track_count": len(layer.tracks),
                "track_points": layer.total_track_points,
                "waypoint_count": len(layer.waypoints),
                "waypoints": [w.name for w in layer.waypoints if not (w.name.startswith("Start of ") or w.name.startswith("End of "))],
                "preview": _downsample_preview(layer),
            }
            for layer in parsed.layers
        ],
    }


HTML_PAGE = r"""<!DOCTYPE html>
<html lang="vi">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Google My Maps → GPX Exporter</title>
  <style>
    :root {
      --bg: #0f172a;
      --card: #1e293b;
      --card-hover: #263449;
      --border: #334155;
      --text: #f1f5f9;
      --muted: #94a3b8;
      --accent: #38bdf8;
      --accent-hover: #0ea5e9;
      --success: #22c55e;
      --danger: #f87171;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.5;
    }
    .container {
      max-width: 920px;
      margin: 32px auto;
      padding: 0 18px 48px;
    }
    header {
      margin-bottom: 24px;
    }
    h1 {
      margin: 0 0 6px;
      font-size: 1.65rem;
      font-weight: 700;
    }
    .subtitle {
      color: var(--muted);
      font-size: 0.95rem;
      margin: 0;
    }
    .panel {
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 18px;
      margin-bottom: 18px;
    }
    .input-row {
      display: flex;
      gap: 10px;
      flex-wrap: wrap;
    }
    input[type="text"] {
      flex: 1;
      min-width: 240px;
      background: #0f172a;
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 11px 14px;
      font-size: 0.95rem;
      outline: none;
    }
    input[type="text"]:focus {
      border-color: var(--accent);
    }
    button {
      border: none;
      border-radius: 8px;
      padding: 11px 18px;
      font-size: 0.95rem;
      font-weight: 600;
      cursor: pointer;
      transition: background 0.15s ease, opacity 0.15s ease;
    }
    button:disabled {
      opacity: 0.55;
      cursor: not-allowed;
    }
    .btn-primary {
      background: var(--accent);
      color: #082f49;
    }
    .btn-primary:hover:not(:disabled) {
      background: var(--accent-hover);
    }
    .btn-success {
      background: var(--success);
      color: #052e16;
    }
    .btn-success:hover:not(:disabled) {
      filter: brightness(1.08);
    }
    .btn-ghost {
      background: transparent;
      color: var(--muted);
      border: 1px solid var(--border);
      padding: 6px 12px;
      font-size: 0.85rem;
    }
    .btn-ghost:hover:not(:disabled) {
      color: var(--text);
      border-color: var(--muted);
    }
    .status {
      margin-top: 10px;
      font-size: 0.9rem;
      color: var(--muted);
      min-height: 20px;
    }
    .status.error { color: var(--danger); }
    .status.ok { color: var(--success); }
    .map-header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 10px;
      margin-bottom: 14px;
    }
    .map-title {
      font-size: 1.15rem;
      font-weight: 700;
    }
    .badge {
      display: inline-block;
      font-size: 0.75rem;
      padding: 2px 8px;
      border-radius: 999px;
      background: #0f172a;
      border: 1px solid var(--border);
      color: var(--accent);
      margin-left: 8px;
      vertical-align: middle;
    }
    .route-list {
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
      gap: 12px;
    }
    .route-card {
      display: flex;
      gap: 12px;
      align-items: flex-start;
      background: #0f172a;
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 12px;
      cursor: pointer;
      transition: border-color 0.15s ease, background 0.15s ease;
    }
    .route-card:hover {
      background: var(--card-hover);
    }
    .route-card.selected {
      border-color: var(--accent);
      background: #13283f;
    }
    .route-card input[type="checkbox"] {
      margin-top: 4px;
      width: 18px;
      height: 18px;
      accent-color: var(--accent);
      cursor: pointer;
      flex-shrink: 0;
    }
    .route-info {
      flex: 1;
      min-width: 0;
    }
    .route-name {
      font-weight: 600;
      font-size: 0.96rem;
      word-break: break-word;
      margin-bottom: 4px;
    }
    .route-meta {
      font-size: 0.82rem;
      color: var(--muted);
    }
    .route-svg {
      width: 68px;
      height: 68px;
      flex-shrink: 0;
      background: #020617;
      border: 1px solid var(--border);
      border-radius: 8px;
    }
    .options-grid {
      display: flex;
      flex-wrap: wrap;
      gap: 18px;
      margin: 14px 0 18px;
      font-size: 0.9rem;
    }
    .opt-label {
      display: inline-flex;
      align-items: center;
      gap: 8px;
      cursor: pointer;
    }
    .opt-label select {
      background: #0f172a;
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 6px;
      padding: 6px 10px;
      font-size: 0.88rem;
    }
    .hidden { display: none; }
  </style>
</head>
<body>
  <div class="container">
    <header>
      <h1>Google My Maps → GPX Exporter</h1>
      <p class="subtitle">Dán link Google My Maps có nhiều cự ly / layer, tick chọn route bạn muốn và tải về file <code>.gpx</code>.</p>
    </header>

    <div class="panel">
      <div class="input-row">
        <input id="urlInput" type="text" placeholder="https://www.google.com/maps/d/u/0/viewer?mid=..." />
        <button id="loadBtn" class="btn-primary" onclick="loadMap()">Tải danh sách Route</button>
      </div>
      <div id="status" class="status"></div>
    </div>

    <div id="resultPanel" class="panel hidden">
      <div class="map-header">
        <div>
          <span id="mapTitle" class="map-title"></span>
          <span id="mapSource" class="badge"></span>
        </div>
        <div style="display:flex; gap:8px;">
          <button class="btn-ghost" onclick="selectAll(true)">Chọn tất cả</button>
          <button class="btn-ghost" onclick="selectAll(false)">Bỏ chọn</button>
        </div>
      </div>

      <div id="routeList" class="route-list"></div>

      <div class="options-grid">
        <label class="opt-label">
          <input id="optWaypoints" type="checkbox" checked />
          Bao gồm Waypoints (các điểm mốc / CP)
        </label>
        <label class="opt-label">
          <input id="optSkipAuto" type="checkbox" checked />
          Bỏ mốc Start/End tự sinh nếu trùng START-FINISH
        </label>
        <label class="opt-label">
          Chế độ xuất:
          <select id="optMode">
            <option value="combined">Gộp các route đã chọn vào 1 file GPX</option>
            <option value="split">Xuất riêng từng file (.zip nếu chọn &gt;1)</option>
          </select>
        </label>
      </div>

      <button id="exportBtn" class="btn-success" onclick="exportGpx()">Xuất file GPX</button>
    </div>
  </div>

  <script>
    let currentMap = null;

    function setStatus(msg, cls = "") {
      const el = document.getElementById("status");
      el.textContent = msg;
      el.className = "status " + cls;
    }

    function escapeHtml(s) {
      return String(s).replace(/[&<>"']/g, c => ({
        "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
      }[c]));
    }

    function renderSvg(preview) {
      const lines = (preview.polylines || []).map(pts => {
        const ptStr = pts.map(p => p[0] + "," + p[1]).join(" ");
        return `<polyline fill="none" stroke="#38bdf8" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" points="${ptStr}" />`;
      }).join("");
      const dots = (preview.dots || []).map(d =>
        `<circle cx="${d[0]}" cy="${d[1]}" r="2.3" fill="#facc15" />`
      ).join("");
      return `<svg class="route-svg" viewBox="0 0 100 100">${lines}${dots}</svg>`;
    }

    async function loadMap() {
      const url = document.getElementById("urlInput").value.trim();
      if (!url) {
        setStatus("Vui lòng dán link Google My Maps trước.", "error");
        return;
      }
      const btn = document.getElementById("loadBtn");
      btn.disabled = true;
      setStatus("Đang tải dữ liệu bản đồ...");
      try {
        const res = await fetch("/api/inspect", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ url })
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || "Lỗi không xác định");
        currentMap = data;
        renderMap(data);
        setStatus(`Đã tải ${data.layers.length} route/layer thành công.`, "ok");
      } catch (err) {
        setStatus(err.message, "error");
      } finally {
        btn.disabled = false;
      }
    }

    function renderMap(data) {
      document.getElementById("resultPanel").classList.remove("hidden");
      document.getElementById("mapTitle").textContent = data.title;
      document.getElementById("mapSource").textContent = data.source === "kml" ? "KML" : "Viewer";

      const list = document.getElementById("routeList");
      list.innerHTML = "";
      data.layers.forEach((layer, i) => {
        const card = document.createElement("label");
        card.className = "route-card";
        card.innerHTML = `
          <input type="checkbox" class="layer-cb" value="${layer.index}" onchange="syncCardStyle(this)" />
          <div class="route-info">
            <div class="route-name">${escapeHtml(layer.name)}</div>
            <div class="route-meta">
              ${layer.distance_km.toFixed(2)} km • ${layer.track_points} điểm<br/>
              ${layer.waypoint_count} waypoints
            </div>
          </div>
          ${renderSvg(layer.preview)}
        `;
        list.appendChild(card);
      });
    }

    function syncCardStyle(cb) {
      cb.closest(".route-card").classList.toggle("selected", cb.checked);
    }

    function selectAll(checked) {
      document.querySelectorAll(".layer-cb").forEach(cb => {
        cb.checked = checked;
        syncCardStyle(cb);
      });
    }

    async function exportGpx() {
      if (!currentMap) return;
      const selected = Array.from(document.querySelectorAll(".layer-cb:checked")).map(cb => Number(cb.value));
      if (selected.length === 0) {
        setStatus("Hãy tick chọn ít nhất 1 route để xuất.", "error");
        return;
      }

      const btn = document.getElementById("exportBtn");
      btn.disabled = true;
      setStatus("Đang tạo file GPX...");
      try {
        const res = await fetch("/api/export", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            mid: currentMap.mid,
            url: document.getElementById("urlInput").value.trim(),
            layers: selected,
            include_waypoints: document.getElementById("optWaypoints").checked,
            skip_auto_start_end: document.getElementById("optSkipAuto").checked,
            mode: document.getElementById("optMode").value
          })
        });
        if (!res.ok) {
          const errData = await res.json().catch(() => ({}));
          throw new Error(errData.error || "Xuất file thất bại.");
        }
        const blob = await res.blob();
        const disp = res.headers.get("Content-Disposition") || "";
        let filename = "route.gpx";
        const utf8Match = disp.match(/filename\*=UTF-8''([^;]+)/i);
        const asciiMatch = disp.match(/filename="([^"]+)"/i);
        if (utf8Match) filename = decodeURIComponent(utf8Match[1]);
        else if (asciiMatch) filename = asciiMatch[1];

        const a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = filename;
        document.body.appendChild(a);
        a.click();
        a.remove();
        URL.revokeObjectURL(a.href);
        setStatus(`Đã xuất và tải xuống: ${filename}`, "ok");
      } catch (err) {
        setStatus(err.message, "error");
      } finally {
        btn.disabled = false;
      }
    }

    document.getElementById("urlInput").addEventListener("keydown", e => {
      if (e.key === "Enter") loadMap();
    });
  </script>
</body>
</html>
"""


class AppHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        return  # keep console clean

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length > 0 else b"{}"
        return json.loads(raw.decode("utf-8"))

    def do_GET(self) -> None:
        if self.path in ("/", "/index.html"):
            body = HTML_PAGE.encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

    def do_POST(self) -> None:
        if self.path == "/api/inspect":
            try:
                body = self._read_json()
                url = str(body.get("url", "")).strip()
                parsed = fetch_map_layers(url)
                with _CACHE_LOCK:
                    _MAP_CACHE[parsed.mid] = parsed
                self._send_json(HTTPStatus.OK, _serialize_map(parsed))
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return

        if self.path == "/api/export":
            try:
                body = self._read_json()
                mid = str(body.get("mid", "")).strip()
                url = str(body.get("url", "")).strip()
                indices = body.get("layers") or []
                include_wpts = bool(body.get("include_waypoints", True))
                skip_auto = bool(body.get("skip_auto_start_end", True))
                mode = str(body.get("mode", "combined"))

                with _CACHE_LOCK:
                    parsed = _MAP_CACHE.get(mid)
                if parsed is None:
                    parsed = fetch_map_layers(url)
                    with _CACHE_LOCK:
                        _MAP_CACHE[parsed.mid] = parsed

                selected = [parsed.layers[int(i)] for i in indices if 0 <= int(i) < len(parsed.layers)]
                if not selected:
                    raise ValueError("Không có route hợp lệ nào được chọn.")

                if mode == "split" and len(selected) > 1:
                    buf = io.BytesIO()
                    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                        used_names: set[str] = set()
                        for layer in selected:
                            stem = sanitize_filename(layer.name)
                            fname = f"{stem}.gpx"
                            n = 2
                            while fname in used_names:
                                fname = f"{stem}_{n}.gpx"
                                n += 1
                            used_names.add(fname)
                            gpx = build_gpx(layer.name, [layer], include_waypoints=include_wpts, skip_auto_start_end=skip_auto)
                            zf.writestr(fname, gpx.encode("utf-8"))
                    content = buf.getvalue()
                    out_name = f"{sanitize_filename(parsed.title)}_gpx.zip"
                    mime = "application/zip"
                else:
                    title = selected[0].name if len(selected) == 1 else parsed.title
                    gpx = build_gpx(title, selected, include_waypoints=include_wpts, skip_auto_start_end=skip_auto)
                    content = gpx.encode("utf-8")
                    out_name = f"{sanitize_filename(title)}.gpx"
                    mime = "application/gpx+xml; charset=utf-8"

                ascii_name = out_name.encode("ascii", "ignore").decode("ascii") or "route.gpx"
                quoted_name = urllib.parse.quote(out_name)
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Disposition", f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quoted_name}")
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})


def _pick_port(preferred: int) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if s.connect_ex(("127.0.0.1", preferred)) != 0:
            return preferred
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def main() -> None:
    parser = argparse.ArgumentParser(description="Start Google My Maps -> GPX Web UI.")
    parser.add_argument("--port", type=int, default=8765, help="Preferred port (default: 8765)")
    parser.add_argument("--no-browser", action="store_true", help="Do not open the browser automatically")
    args = parser.parse_args()

    port = _pick_port(args.port)
    server = ThreadingHTTPServer(("127.0.0.1", port), AppHandler)
    url = f"http://127.0.0.1:{port}"
    print(f"Google My Maps -> GPX Exporter đang chạy tại: {url}")
    print("Nhấn Ctrl+C để dừng chương trình.")

    if not args.no_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nĐã dừng server.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
