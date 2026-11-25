"""Three-dimensional visualizations for ChemQL.

All charts open in the user's default web browser using an inline three.js
scene served by ChemQL's existing lightweight web server.  The standard library
is used for the server; three.js and dat.GUI are loaded from cdnjs.

Supported chart types
---------------------
scatter3d(points, ...)          3-D scatter plot  — points = [(x,y,z), ...]
surface3d(z_matrix, ...)        Surface plot      — z_matrix[row][col] = z
line3d(points, ...)             3-D polyline      — points = [(x,y,z), ...]
bar3d(z_matrix, ...)            3-D bar chart     — height bars on a grid
"""
from __future__ import annotations

import json
import math
import secrets
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------

def _require_finite(value, name: str) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        raise TypeError(f"{name} must be a number, got {type(value).__name__!r}")
    if not math.isfinite(v):
        raise ValueError(f"{name} must be finite, got {v}")
    return v


def _check_point3(point, index: int) -> tuple[float, float, float]:
    if not isinstance(point, (list, tuple)) or len(point) != 3:
        raise TypeError(f"Point #{index} must be a 3-element list [x, y, z]")
    x = _require_finite(point[0], f"point[{index}].x")
    y = _require_finite(point[1], f"point[{index}].y")
    z = _require_finite(point[2], f"point[{index}].z")
    return x, y, z


def _check_points3(points, name: str = "points") -> list[tuple[float, float, float]]:
    if not isinstance(points, (list, tuple)) or not points:
        raise TypeError(f"{name} must be a non-empty list of [x, y, z] triples")
    return [_check_point3(p, i) for i, p in enumerate(points)]


def _check_matrix(matrix, name: str = "matrix") -> list[list[float]]:
    if not isinstance(matrix, (list, tuple)) or not matrix:
        raise TypeError(f"{name} must be a non-empty list of rows")
    rows = []
    n_cols = None
    for r, row in enumerate(matrix):
        if not isinstance(row, (list, tuple)):
            raise TypeError(f"{name}[{r}] must be a list")
        if n_cols is None:
            n_cols = len(row)
        if len(row) != n_cols:
            raise ValueError(f"{name} rows must all have the same length")
        rows.append([_require_finite(v, f"{name}[{r}][{c}]") for c, v in enumerate(row)])
    return rows

# ---------------------------------------------------------------------------
# HTML page template (three.js r128 from cdnjs)
# ---------------------------------------------------------------------------

_THREE_JS = "https://cdnjs.cloudflare.com/ajax/libs/three.js/r128/three.min.js"
_DAT_GUI  = "https://cdnjs.cloudflare.com/ajax/libs/dat-gui/0.7.9/dat.gui.min.js"

_PAGE_TEMPLATE = """\
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title>
<style>
*{{box-sizing:border-box;margin:0;padding:0}}
body{{background:#0d1117;color:#e6edf3;font-family:system-ui,sans-serif;overflow:hidden}}
#c{{display:block;width:100vw;height:100vh}}
#info{{position:fixed;top:12px;left:50%;transform:translateX(-50%);
       background:rgba(0,0,0,.55);border:1px solid #30363d;border-radius:8px;
       padding:6px 14px;font-size:12px;pointer-events:none;white-space:nowrap}}
#tip{{position:fixed;bottom:14px;left:50%;transform:translateX(-50%);
      background:rgba(0,0,0,.45);border-radius:6px;padding:4px 12px;
      font-size:11px;color:#8b949e;pointer-events:none}}
</style>
</head>
<body>
<canvas id="c"></canvas>
<div id="info">{title}</div>
<div id="tip">Drag to rotate · scroll to zoom · right-drag to pan</div>
<script src="{three_js}"></script>
<script>
(function(){{
"use strict";
const DATA = {data_json};

// ── Renderer ───────────────────────────────────────────────────────────────
const canvas = document.getElementById("c");
const renderer = new THREE.WebGLRenderer({{canvas, antialias:true}});
renderer.setPixelRatio(window.devicePixelRatio);
renderer.setSize(window.innerWidth, window.innerHeight);
renderer.shadowMap.enabled = true;

const scene = new THREE.Scene();
scene.background = new THREE.Color(0x0d1117);

// ── Camera ─────────────────────────────────────────────────────────────────
const camera = new THREE.PerspectiveCamera(45, window.innerWidth/window.innerHeight, 0.01, 1000);
camera.position.set(2.5, 2, 3);
camera.lookAt(0, 0, 0);

// ── Lights ─────────────────────────────────────────────────────────────────
scene.add(new THREE.AmbientLight(0xffffff, 0.6));
const sun = new THREE.DirectionalLight(0xffffff, 0.8);
sun.position.set(5, 10, 5);
scene.add(sun);

// ── Axes helper ────────────────────────────────────────────────────────────
scene.add(new THREE.AxesHelper(1.2));

// ── Grid ───────────────────────────────────────────────────────────────────
const grid = new THREE.GridHelper(2, 10, 0x30363d, 0x21262d);
scene.add(grid);

// ── Colour scale ───────────────────────────────────────────────────────────
function colorScale(t) {{
  // blue → cyan → green → yellow → red
  const stops = [
    [0.0, [0.0,  0.2,  0.8]],
    [0.25,[0.0,  0.75, 0.9]],
    [0.5, [0.1,  0.85, 0.3]],
    [0.75,[1.0,  0.85, 0.0]],
    [1.0, [0.9,  0.1,  0.1]],
  ];
  t = Math.max(0, Math.min(1, t));
  for (let i = 1; i < stops.length; i++) {{
    const [t0, c0] = stops[i-1], [t1, c1] = stops[i];
    if (t <= t1) {{
      const f = (t - t0) / (t1 - t0);
      return new THREE.Color(
        c0[0]+(c1[0]-c0[0])*f,
        c0[1]+(c1[1]-c0[1])*f,
        c0[2]+(c1[2]-c0[2])*f
      );
    }}
  }}
  return new THREE.Color(...stops[stops.length-1][1]);
}}

// ── Normalise data to [-1, 1]^3 ───────────────────────────────────────────
function normRange(all, axis) {{
  let lo = Infinity, hi = -Infinity;
  all.forEach(p => {{ lo=Math.min(lo,p[axis]); hi=Math.max(hi,p[axis]); }});
  const span = hi - lo || 1;
  return {{ lo, hi, span }};
}}

// ── Build geometry ─────────────────────────────────────────────────────────
{draw_code}

// ── Orbit controls (manual — no OrbitControls in r128 UMD) ─────────────────
let isDragging = false, isRightDrag = false;
let prevX = 0, prevY = 0;
let theta = 0.6, phi = 1.0, radius = 4.5;
let targetX = 0, targetY = 0, targetZ = 0;

function updateCamera() {{
  camera.position.set(
    targetX + radius * Math.sin(phi) * Math.sin(theta),
    targetY + radius * Math.cos(phi),
    targetZ + radius * Math.sin(phi) * Math.cos(theta)
  );
  camera.lookAt(targetX, targetY, targetZ);
}}
updateCamera();

canvas.addEventListener("mousedown", e => {{
  isDragging = true;
  isRightDrag = e.button === 2;
  prevX = e.clientX; prevY = e.clientY;
}});
window.addEventListener("mouseup", () => isDragging = false);
window.addEventListener("mousemove", e => {{
  if (!isDragging) return;
  const dx = e.clientX - prevX, dy = e.clientY - prevY;
  prevX = e.clientX; prevY = e.clientY;
  if (isRightDrag) {{
    const right = new THREE.Vector3().crossVectors(
      new THREE.Vector3(0,1,0),
      new THREE.Vector3(camera.position.x-targetX,0,camera.position.z-targetZ)
    ).normalize();
    targetX -= right.x * dx * 0.005 * radius;
    targetZ -= right.z * dx * 0.005 * radius;
    targetY += dy * 0.005 * radius;
  }} else {{
    theta -= dx * 0.005;
    phi = Math.max(0.05, Math.min(Math.PI - 0.05, phi - dy * 0.005));
  }}
  updateCamera();
}});
canvas.addEventListener("wheel", e => {{
  radius = Math.max(0.5, Math.min(50, radius * (1 + e.deltaY * 0.001)));
  updateCamera();
  e.preventDefault();
}}, {{passive:false}});
canvas.addEventListener("contextmenu", e => e.preventDefault());
window.addEventListener("resize", () => {{
  camera.aspect = window.innerWidth / window.innerHeight;
  camera.updateProjectionMatrix();
  renderer.setSize(window.innerWidth, window.innerHeight);
}});

// ── Animation loop ─────────────────────────────────────────────────────────
(function animate() {{
  requestAnimationFrame(animate);
  renderer.render(scene, camera);
}})();

}})();
</script>
</body>
</html>
"""

# ---------------------------------------------------------------------------
# Per-chart draw code generators
# ---------------------------------------------------------------------------

def _scatter3d_js(points_norm, zlo, zspan) -> str:
    return f"""
const pts = {json.dumps(points_norm)};
const geo = new THREE.BufferGeometry();
const pos = new Float32Array(pts.length * 3);
const col = new Float32Array(pts.length * 3);
pts.forEach((p, i) => {{
  pos[i*3]=p[0]; pos[i*3+1]=p[1]; pos[i*3+2]=p[2];
  const c = colorScale((p[1] - ({zlo})) / ({zspan}));
  col[i*3]=c.r; col[i*3+1]=c.g; col[i*3+2]=c.b;
}});
geo.setAttribute('position', new THREE.BufferAttribute(pos, 3));
geo.setAttribute('color',    new THREE.BufferAttribute(col, 3));
const mat = new THREE.PointsMaterial({{size:0.04, vertexColors:true, sizeAttenuation:true}});
scene.add(new THREE.Points(geo, mat));
"""


def _line3d_js(series_norm) -> str:
    js_series = json.dumps(series_norm)
    return f"""
const series = {js_series};
const palette = [0x58a6ff, 0xff7b72, 0x3fb950, 0xe3b341, 0xd2a8ff, 0xffa657];
series.forEach((pts, si) => {{
  const geo = new THREE.BufferGeometry();
  const pos = new Float32Array(pts.length * 3);
  pts.forEach((p, i) => {{ pos[i*3]=p[0]; pos[i*3+1]=p[1]; pos[i*3+2]=p[2]; }});
  geo.setAttribute('position', new THREE.BufferAttribute(pos, 3));
  const mat = new THREE.LineBasicMaterial({{color: palette[si % palette.length], linewidth:2}});
  scene.add(new THREE.Line(geo, mat));
}});
"""


def _surface3d_js(rows_norm, zmin_n, zmax_n) -> str:
    return f"""
const rows = {json.dumps(rows_norm)};
const zlo = {zmin_n}, zhi = {zmax_n}, zspan = zhi - zlo || 1;
const nRows = rows.length, nCols = rows[0].length;
const geo = new THREE.BufferGeometry();
const pos = [], col = [], idx = [];
for (let r=0; r<nRows; r++) {{
  for (let c=0; c<nCols; c++) {{
    const [x,y,z] = rows[r][c];
    pos.push(x, y, z);
    const cv = colorScale((z - zlo) / zspan);
    col.push(cv.r, cv.g, cv.b);
  }}
}}
for (let r=0; r<nRows-1; r++) {{
  for (let c=0; c<nCols-1; c++) {{
    const a=r*nCols+c, b=a+1, d=a+nCols, e=d+1;
    idx.push(a,d,b, b,d,e);
  }}
}}
geo.setAttribute('position', new THREE.BufferAttribute(new Float32Array(pos),3));
geo.setAttribute('color',    new THREE.BufferAttribute(new Float32Array(col),3));
geo.setIndex(idx);
geo.computeVertexNormals();
const mat = new THREE.MeshPhongMaterial({{vertexColors:true, side:THREE.DoubleSide, shininess:40}});
scene.add(new THREE.Mesh(geo, mat));
// Wireframe overlay
const wmat = new THREE.MeshBasicMaterial({{color:0x000000, wireframe:true, opacity:0.08, transparent:true}});
scene.add(new THREE.Mesh(geo.clone(), wmat));
"""


def _bar3d_js(matrix_norm, bar_w: float = 0.7) -> str:
    return f"""
const rows = {json.dumps(matrix_norm)};
const bw = {bar_w};
const nRows = rows.length, nCols = rows[0].length;
const allH = rows.flat().map(p=>p[1]);
const zlo = Math.min(...allH), zspan = Math.max(...allH) - zlo || 1;
rows.forEach((row, r) => {{
  row.forEach(([x, h, z], c) => {{
    if (Math.abs(h) < 1e-9) return;
    const geo = new THREE.BoxGeometry(bw/(nCols), Math.abs(h), bw/(nRows));
    const cv = colorScale((h - zlo) / zspan);
    const mat = new THREE.MeshPhongMaterial({{color:cv, shininess:30}});
    const mesh = new THREE.Mesh(geo, mat);
    mesh.position.set(x, h/2, z);
    scene.add(mesh);
  }});
}});
"""


# ---------------------------------------------------------------------------
# Data normalisation utilities
# ---------------------------------------------------------------------------

def _norm3(pts: list[tuple]) -> tuple[list, dict]:
    """Normalise a list of (x,y,z) triples to fit in [-1,1]^3."""
    xs = [p[0] for p in pts]; ys = [p[1] for p in pts]; zs = [p[2] for p in pts]
    def _rng(vals):
        lo, hi = min(vals), max(vals)
        return lo, hi, hi - lo or 1.0
    xlo, xhi, xsp = _rng(xs); ylo, yhi, ysp = _rng(ys); zlo, zhi, zsp = _rng(zs)
    normed = [
        [2*(x-xlo)/xsp - 1, 2*(y-ylo)/ysp - 1, 2*(z-zlo)/zsp - 1]
        for x, y, z in pts
    ]
    meta = dict(xlo=xlo, xhi=xhi, ylo=ylo, yhi=yhi, zlo=zlo, zhi=zhi,
                yspan=ysp, ynorm_min=-1.0, ynorm_max=1.0)
    return normed, meta


def _matrix_to_points(matrix: list[list[float]]) -> list[tuple]:
    nrows, ncols = len(matrix), len(matrix[0])
    return [
        (c / (ncols - 1 or 1), matrix[r][c], r / (nrows - 1 or 1))
        for r in range(nrows) for c in range(ncols)
    ]


def _matrix_to_grid(matrix: list[list[float]]) -> tuple[list, float, float]:
    nrows, ncols = len(matrix), len(matrix[0])
    pts_flat = [matrix[r][c] for r in range(nrows) for c in range(ncols)]
    ylo, yhi = min(pts_flat), max(pts_flat)
    ysp = yhi - ylo or 1.0
    grid = [
        [
            [2 * c / (ncols - 1 or 1) - 1,
             2 * (matrix[r][c] - ylo) / ysp - 1,
             2 * r / (nrows - 1 or 1) - 1]
            for c in range(ncols)
        ]
        for r in range(nrows)
    ]
    return grid, 2*(ylo-ylo)/ysp - 1, 2*(yhi-ylo)/ysp - 1   # -1, 1


# ---------------------------------------------------------------------------
# Browser server (same idiom as ChemQL's existing web.py)
# ---------------------------------------------------------------------------

_IDLE_LIMIT = 120.0

class _Plot3DServer:
    def __init__(self, html: str):
        self._html = html.encode()
        self._last = time.monotonic()

    def serve(self):
        token = secrets.token_hex(8)
        server = ThreadingHTTPServer(("127.0.0.1", 0), self._make_handler(token))
        host, port = server.server_address
        url = f"http://{host}:{port}/{token}"

        def _shutdown():
            while time.monotonic() - self._last < _IDLE_LIMIT:
                time.sleep(2)
            server.shutdown()

        threading.Thread(target=server.serve_forever, daemon=True).start()
        threading.Thread(target=_shutdown, daemon=True).start()
        webbrowser.open(url)
        try:
            while time.monotonic() - self._last < _IDLE_LIMIT:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
        server.shutdown()

    def _make_handler(self, token: str):
        html_bytes = self._html
        last_ref = self

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                last_ref._last = time.monotonic()
                if self.path == f"/{token}":
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(html_bytes)))
                    self.end_headers()
                    self.wfile.write(html_bytes)
                else:
                    self.send_error(404)

            def log_message(self, *_):
                pass

        return H


# ---------------------------------------------------------------------------
# Public chart functions
# ---------------------------------------------------------------------------

def scatter3d(
    points,
    *,
    title: str = "3D Scatter",
    point_size: float = 0.04,
    series_name: str = "points",
) -> None:
    """3-D scatter plot.  ``points`` is a list of ``[x, y, z]`` triples."""
    pts = _check_points3(points, "points")
    normed, meta = _norm3(pts)
    zlo, zspan = meta["ylo"], meta["yspan"]
    draw = _scatter3d_js(normed, -1.0, 2.0)
    html = _PAGE_TEMPLATE.format(
        title=title, three_js=_THREE_JS,
        data_json=json.dumps({"type": "scatter3d"}),
        draw_code=draw,
    )
    _Plot3DServer(html).serve()


def line3d(
    points_or_series,
    *,
    title: str = "3D Line",
) -> None:
    """3-D polyline.  Pass a list of ``[x,y,z]`` triples, or a dict of
    ``{name: [[x,y,z], ...]}`` for multiple named series."""
    if isinstance(points_or_series, dict):
        raw_series = {k: _check_points3(v, k) for k, v in points_or_series.items()}
    else:
        raw_series = {"": _check_points3(points_or_series, "points")}

    all_pts = [p for pts in raw_series.values() for p in pts]
    _, meta = _norm3(all_pts)
    xlo, xsp = meta["xlo"], meta["xhi"] - meta["xlo"] or 1.0
    ylo, ysp = meta["ylo"], meta["yhi"] - meta["ylo"] or 1.0
    zlo, zsp = meta["zlo"], meta["zhi"] - meta["zlo"] or 1.0

    def _n(pts):
        return [[2*(x-xlo)/xsp-1, 2*(y-ylo)/ysp-1, 2*(z-zlo)/zsp-1] for x,y,z in pts]

    series_norm = [_n(pts) for pts in raw_series.values()]
    draw = _line3d_js(series_norm)
    html = _PAGE_TEMPLATE.format(
        title=title, three_js=_THREE_JS,
        data_json=json.dumps({"type": "line3d"}),
        draw_code=draw,
    )
    _Plot3DServer(html).serve()


def surface3d(
    z_matrix,
    *,
    title: str = "3D Surface",
) -> None:
    """3-D surface plot.  ``z_matrix[row][col]`` is the height at that grid cell."""
    matrix = _check_matrix(z_matrix, "z_matrix")
    grid, zmin_n, zmax_n = _matrix_to_grid(matrix)
    draw = _surface3d_js(grid, zmin_n, zmax_n)
    html = _PAGE_TEMPLATE.format(
        title=title, three_js=_THREE_JS,
        data_json=json.dumps({"type": "surface3d"}),
        draw_code=draw,
    )
    _Plot3DServer(html).serve()


def bar3d(
    z_matrix,
    *,
    title: str = "3D Bar Chart",
    bar_width: float = 0.7,
) -> None:
    """3-D bar chart.  Each ``z_matrix[row][col]`` becomes a bar of that height."""
    matrix = _check_matrix(z_matrix, "z_matrix")
    nrows, ncols = len(matrix), len(matrix[0])
    flat = [matrix[r][c] for r in range(nrows) for c in range(ncols)]
    ylo, yhi = min(flat), max(flat)
    ysp = yhi - ylo or 1.0
    # Normalise positions to [-1,1]; heights keep their proportional scale.
    grid_norm = [
        [
            [2*c/(ncols-1 or 1)-1, 2*(matrix[r][c]-ylo)/ysp-1, 2*r/(nrows-1 or 1)-1]
            for c in range(ncols)
        ]
        for r in range(nrows)
    ]
    draw = _bar3d_js(grid_norm, bar_w=bar_width)
    html = _PAGE_TEMPLATE.format(
        title=title, three_js=_THREE_JS,
        data_json=json.dumps({"type": "bar3d"}),
        draw_code=draw,
    )
    _Plot3DServer(html).serve()
