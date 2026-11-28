"""Core Google My Maps -> GPX extractor and CLI.

Supports:
1. Direct KML fetch when the My Maps owner enables KML/KMZ download (preserves 3D elevation if present).
2. Automatic fallback to the public viewer's embedded `_pageData` JSON when `/kml` returns 403.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional
from xml.sax.saxutils import escape

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
GPX_NS = "http://www.topografix.com/GPX/1/1"
KML_NS = {"kml": "http://www.opengis.net/kml/2.2"}


@dataclass
class Waypoint:
    name: str
    lat: float
    lon: float
    ele: Optional[float] = None
    desc: str = ""


@dataclass
class Track:
    name: str
    segments: list[list[tuple[float, float, Optional[float]]]] = field(default_factory=list)
    desc: str = ""

    @property
    def point_count(self) -> int:
        return sum(len(seg) for seg in self.segments)

    @property
    def distance_km(self) -> float:
        total_m = 0.0
        for seg in self.segments:
            for a, b in zip(seg, seg[1:]):
                total_m += haversine_m(a[0], a[1], b[0], b[1])
        return total_m / 1000.0


@dataclass
class MapLayer:
    index: int
    layer_id: str
    name: str
    waypoints: list[Waypoint] = field(default_factory=list)
    tracks: list[Track] = field(default_factory=list)

    @property
    def total_distance_km(self) -> float:
        return sum(t.distance_km for t in self.tracks)

    @property
    def total_track_points(self) -> int:
        return sum(t.point_count for t in self.tracks)


@dataclass
class ParsedMap:
    mid: str
    title: str
    source: str  # "kml" or "viewer_pagedata"
    layers: list[MapLayer]


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Compute great-circle distance in meters between two WGS84 coordinates."""
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def sanitize_filename(name: str, fallback: str = "route") -> str:
    """Return a filesystem-safe filename stem."""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", name).strip(" .")
    return cleaned or fallback


def _http_get(url: str, timeout: int = 20) -> tuple[str, bytes]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.geturl(), resp.read()


def extract_mid_and_key(url: str) -> tuple[str, Optional[str]]:
    """Resolve redirects if needed and extract Google My Maps `mid` and optional `resourcekey`."""
    url = url.strip()
    if not url:
        raise ValueError("URL không được để trống.")
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url

    parsed = urllib.parse.urlparse(url)
    qs = urllib.parse.parse_qs(parsed.query)
    if "mid" not in qs:
        # Follow redirects (e.g. maps.app.goo.gl / goo.gl / l.facebook.com)
        final_url, _ = _http_get(url)
        parsed = urllib.parse.urlparse(final_url)
        qs = urllib.parse.parse_qs(parsed.query)

    mid_list = qs.get("mid")
    if not mid_list or not mid_list[0]:
        raise ValueError(
            "Không tìm thấy tham số `mid` của Google My Maps trong link. "
            "Hãy đảm bảo đây là link Google My Maps (/maps/d/...)."
        )
    rk_list = qs.get("resourcekey")
    resource_key = rk_list[0] if rk_list and rk_list[0] else None
    return mid_list[0], resource_key


def _parse_kml_coords(coord_text: str) -> list[tuple[float, float, Optional[float]]]:
    pts: list[tuple[float, float, Optional[float]]] = []
    for token in coord_text.strip().split():
        parts = token.split(",")
        if len(parts) < 2:
            continue
        lon = float(parts[0])
        lat = float(parts[1])
        ele = float(parts[2]) if len(parts) >= 3 and parts[2] != "" else None
        pts.append((lat, lon, ele))
    return pts


def _parse_kml_bytes(mid: str, raw_kml: bytes) -> ParsedMap:
    root = ET.fromstring(raw_kml)
    doc = root.find("kml:Document", KML_NS) or root
    title_el = doc.find("kml:name", KML_NS)
    title = title_el.text.strip() if title_el is not None and title_el.text else f"MyMap_{mid}"

    folders = doc.findall("kml:Folder", KML_NS)
    containers: list[tuple[str, list[ET.Element]]] = []
    if folders:
        for folder in folders:
            fn = folder.find("kml:name", KML_NS)
            fname = fn.text.strip() if fn is not None and fn.text else "Layer"
            containers.append((fname, folder.findall(".//kml:Placemark", KML_NS)))
    else:
        containers.append((title, doc.findall("kml:Placemark", KML_NS)))

    layers: list[MapLayer] = []
    for idx, (layer_name, placemarks) in enumerate(containers):
        wpts: list[Waypoint] = []
        trks: list[Track] = []
        for pm in placemarks:
            pn = pm.find("kml:name", KML_NS)
            pd = pm.find("kml:description", KML_NS)
            pname = pn.text.strip() if pn is not None and pn.text else f"Feature {idx + 1}"
            pdesc = pd.text.strip() if pd is not None and pd.text else ""

            pt_el = pm.find(".//kml:Point/kml:coordinates", KML_NS)
            if pt_el is not None and pt_el.text:
                coords = _parse_kml_coords(pt_el.text)
                if coords:
                    lat, lon, ele = coords[0]
                    wpts.append(Waypoint(name=pname, lat=lat, lon=lon, ele=ele, desc=pdesc))
                continue

            ls_els = pm.findall(".//kml:LineString/kml:coordinates", KML_NS)
            if ls_els:
                segs = []
                for ls_el in ls_els:
                    if ls_el.text:
                        coords = _parse_kml_coords(ls_el.text)
                        if coords:
                            segs.append(coords)
                if segs:
                    trks.append(Track(name=pname, segments=segs, desc=pdesc))

        layers.append(MapLayer(index=idx, layer_id=f"kml_{idx}", name=layer_name, waypoints=wpts, tracks=trks))

    return ParsedMap(mid=mid, title=title, source="kml", layers=layers)


def _extract_attr_map(raw_attrs: object) -> dict[str, str]:
    attrs: dict[str, str] = {}
    if not isinstance(raw_attrs, list):
        return attrs
    for entry in raw_attrs:
        if isinstance(entry, list) and len(entry) >= 2 and isinstance(entry[0], str):
            val_box = entry[1]
            if isinstance(val_box, list) and val_box and val_box[0] is not None:
                attrs[entry[0]] = str(val_box[0])
    return attrs


def _parse_viewer_html(mid: str, html_bytes: bytes) -> ParsedMap:
    html = html_bytes.decode("utf-8", errors="replace")
    m = re.search(r'var\s+_pageData\s*=\s*"(.*?)";', html, re.S)
    if not m:
        raise ValueError("Không tìm thấy dữ liệu `_pageData` trên trang Google My Maps (có thể bản đồ đang ở chế độ riêng tư).")

    raw_json_str = json.loads('"' + m.group(1) + '"')
    data = json.loads(raw_json_str)

    map_info = data[1] if isinstance(data, list) and len(data) > 1 and isinstance(data[1], list) else None
    if not map_info:
        raise ValueError("Cấu trúc `_pageData` không hợp lệ.")

    title = str(map_info[2] or f"MyMap_{mid}")
    raw_layers = map_info[6] if len(map_info) > 6 and isinstance(map_info[6], list) else []

    layers: list[MapLayer] = []
    for idx, layer in enumerate(raw_layers):
        if not isinstance(layer, list):
            continue
        layer_id = str(layer[1] or f"layer_{idx}") if len(layer) > 1 else f"layer_{idx}"
        layer_name = str(layer[2] or f"Layer {idx + 1}") if len(layer) > 2 else f"Layer {idx + 1}"

        feats: list = []
        try:
            feats = layer[12][0][13][0] or []
        except (IndexError, TypeError):
            feats = []

        wpts: list[Waypoint] = []
        trks: list[Track] = []
        for f in feats:
            if not isinstance(f, list):
                continue
            attrs = _extract_attr_map(f[5] if len(f) > 5 else None)
            fname = attrs.get("name") or layer_name
            fdesc = attrs.get("description") or ""

            # Point geometry: f[1] -> [[[lat, lon]]]
            if len(f) > 1 and f[1]:
                try:
                    coord = f[1][0][0]
                    lat, lon = float(coord[0]), float(coord[1])
                    ele = float(coord[2]) if len(coord) >= 3 and coord[2] is not None else None
                    wpts.append(Waypoint(name=fname, lat=lat, lon=lon, ele=ele, desc=fdesc))
                except (IndexError, TypeError, ValueError):
                    pass

            # LineString geometry: f[2] -> [ [ [ [[lat, lon]], ... ] ], ... ]
            if len(f) > 2 and f[2]:
                segs: list[list[tuple[float, float, Optional[float]]]] = []
                for raw_seg in f[2]:
                    if not isinstance(raw_seg, list) or not raw_seg:
                        continue
                    pts_list = raw_seg[0]
                    if not isinstance(pts_list, list):
                        continue
                    seg_coords: list[tuple[float, float, Optional[float]]] = []
                    for pt in pts_list:
                        try:
                            coord = pt[0]
                            lat, lon = float(coord[0]), float(coord[1])
                            ele = float(coord[2]) if len(coord) >= 3 and coord[2] is not None else None
                            seg_coords.append((lat, lon, ele))
                        except (IndexError, TypeError, ValueError):
                            continue
                    if seg_coords:
                        segs.append(seg_coords)
                if segs:
                    trks.append(Track(name=fname, segments=segs, desc=fdesc))

        layers.append(MapLayer(index=idx, layer_id=layer_id, name=layer_name, waypoints=wpts, tracks=trks))

    return ParsedMap(mid=mid, title=title, source="viewer_pagedata", layers=layers)


def fetch_map_layers(url: str) -> ParsedMap:
    """Fetch a Google My Maps URL and parse all available layers/routes."""
    mid, resource_key = extract_mid_and_key(url)
    rk_param = f"&resourcekey={urllib.parse.quote(resource_key)}" if resource_key else ""

    kml_url = f"https://www.google.com/maps/d/u/0/kml?mid={urllib.parse.quote(mid)}&forcekml=1{rk_param}"
    try:
        _, kml_bytes = _http_get(kml_url)
        if b"<kml" in kml_bytes[:500]:
            return _parse_kml_bytes(mid, kml_bytes)
    except (urllib.error.HTTPError, urllib.error.URLError, ET.ParseError):
        pass

    viewer_url = f"https://www.google.com/maps/d/u/0/viewer?mid={urllib.parse.quote(mid)}{rk_param}"
    try:
        _, html_bytes = _http_get(viewer_url)
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Không thể truy cập bản đồ Google My Maps (HTTP {e.code}).") from e

    return _parse_viewer_html(mid, html_bytes)


def _is_redundant_auto_marker(wpt: Waypoint, layer_waypoints: list[Waypoint]) -> bool:
    if not (wpt.name.startswith("Start of ") or wpt.name.startswith("End of ")):
        return False
    # Skip auto Start/End marker when another explicit waypoint sits within ~25m
    for other in layer_waypoints:
        if other is wpt:
            continue
        if other.name.startswith("Start of ") or other.name.startswith("End of "):
            continue
        if haversine_m(wpt.lat, wpt.lon, other.lat, other.lon) < 25.0:
            return True
    return False


def build_gpx(
    title: str,
    layers: Iterable[MapLayer],
    include_waypoints: bool = True,
    skip_auto_start_end: bool = True,
) -> str:
    """Serialize one or more MapLayers into a valid GPX 1.1 XML string."""
    selected = list(layers)
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        (
            f'<gpx version="1.1" creator="MyMaps-to-GPX" xmlns="{GPX_NS}" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
            f'xsi:schemaLocation="{GPX_NS} http://www.topografix.com/GPX/1/1/gpx.xsd">'
        ),
        "  <metadata>",
        f"    <name>{escape(title)}</name>",
        "  </metadata>",
    ]

    if include_waypoints:
        seen_wpts: set[tuple[str, str, str]] = set()
        for layer in selected:
            for wpt in layer.waypoints:
                if skip_auto_start_end and _is_redundant_auto_marker(wpt, layer.waypoints):
                    continue
                key = (wpt.name, f"{wpt.lat:.6f}", f"{wpt.lon:.6f}")
                if key in seen_wpts:
                    continue
                seen_wpts.add(key)
                lines.append(f'  <wpt lat="{wpt.lat:.6f}" lon="{wpt.lon:.6f}">')
                if wpt.ele is not None:
                    lines.append(f"    <ele>{wpt.ele:.1f}</ele>")
                lines.append(f"    <name>{escape(wpt.name)}</name>")
                if wpt.desc:
                    lines.append(f"    <desc>{escape(wpt.desc)}</desc>")
                lines.append("  </wpt>")

    for layer in selected:
        for trk in layer.tracks:
            lines.append("  <trk>")
            lines.append(f"    <name>{escape(trk.name)}</name>")
            if trk.desc:
                lines.append(f"    <desc>{escape(trk.desc)}</desc>")
            for seg in trk.segments:
                lines.append("    <trkseg>")
                for lat, lon, ele in seg:
                    if ele is not None:
                        lines.append(f'      <trkpt lat="{lat:.6f}" lon="{lon:.6f}"><ele>{ele:.1f}</ele></trkpt>')
                    else:
                        lines.append(f'      <trkpt lat="{lat:.6f}" lon="{lon:.6f}"/>')
                lines.append("    </trkseg>")
            lines.append("  </trk>")

    lines.append("</gpx>")
    return "\n".join(lines) + "\n"


def compute_layer_preview(
    layer: MapLayer,
    canvas_size: float = 100.0,
    pad: float = 8.0,
    max_points: int = 180,
) -> dict[str, Any]:
    """Project a layer's track polylines and waypoints onto a 2D preview box."""
    all_pts: list[tuple[float, float]] = []
    for trk in layer.tracks:
        for seg in trk.segments:
            all_pts.extend((p[0], p[1]) for p in seg)
    for wpt in layer.waypoints:
        all_pts.append((wpt.lat, wpt.lon))

    if not all_pts:
        return {"polylines": [], "dots": []}

    lats = [p[0] for p in all_pts]
    lons = [p[1] for p in all_pts]
    min_lat, max_lat = min(lats), max(lats)
    min_lon, max_lon = min(lons), max(lons)

    mid_lat = (min_lat + max_lat) / 2.0
    lon_scale = max(0.1, math.cos(math.radians(mid_lat)))
    span_x = max(1e-6, (max_lon - min_lon) * lon_scale)
    span_y = max(1e-6, max_lat - min_lat)
    span = max(span_x, span_y)

    drawable = max(1.0, canvas_size - 2.0 * pad)
    off_x = pad + (drawable - (span_x / span) * drawable) / 2.0
    off_y = pad + (drawable - (span_y / span) * drawable) / 2.0

    def project(lat: float, lon: float) -> list[float]:
        x = off_x + (((lon - min_lon) * lon_scale) / span) * drawable
        y = off_y + ((max_lat - lat) / span) * drawable
        return [round(x, 1), round(y, 1)]

    polylines: list[list[list[float]]] = []
    for trk in layer.tracks:
        for seg in trk.segments:
            if not seg:
                continue
            step = max(1, len(seg) // max_points)
            sampled = seg[::step]
            if sampled[-1] != seg[-1]:
                sampled.append(seg[-1])
            polylines.append([project(p[0], p[1]) for p in sampled])

    dots = [
        {
            "x": project(w.lat, w.lon)[0],
            "y": project(w.lat, w.lon)[1],
            "name": w.name,
        }
        for w in layer.waypoints
        if not (w.name.startswith("Start of ") or w.name.startswith("End of "))
    ]
    return {"polylines": polylines, "dots": dots}


def _select_layers(parsed: ParsedMap, indices: Optional[str], match: Optional[str]) -> list[MapLayer]:
    if indices:
        chosen = []
        for part in indices.split(","):
            idx = int(part.strip())
            if idx < 0 or idx >= len(parsed.layers):
                raise ValueError(f"Index layer không hợp lệ: {idx} (hợp lệ: 0..{len(parsed.layers) - 1})")
            chosen.append(parsed.layers[idx])
        return chosen
    if match:
        kw = match.lower()
        chosen = [layer for layer in parsed.layers if kw in layer.name.lower()]
        if not chosen:
            raise ValueError(f"Không tìm thấy layer nào khớp '{match}'.")
        return chosen
    return list(parsed.layers)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Export routes from a Google My Maps link to GPX 1.1.")
    parser.add_argument("--url", required=True, help="Google My Maps URL (viewer/edit/short link)")
    parser.add_argument("--list", action="store_true", help="List available layers/routes and exit")
    parser.add_argument("--layers", help="Comma-separated layer indices to export (e.g. 1 or 0,1)")
    parser.add_argument("--match", help="Filter layers whose name contains this substring (case-insensitive)")
    parser.add_argument("--out", help="Output .gpx file path (or output directory when --split is set)")
    parser.add_argument("--split", action="store_true", help="Export each selected layer as a separate .gpx file")
    parser.add_argument("--no-waypoints", action="store_true", help="Exclude <wpt> checkpoints")
    parser.add_argument("--keep-auto-markers", action="store_true", help="Keep auto-generated 'Start of ...' / 'End of ...' waypoints")
    args = parser.parse_args(argv)

    parsed = fetch_map_layers(args.url)
    if args.list:
        print(f"Map: {parsed.title} (mid={parsed.mid}, source={parsed.source})")
        for layer in parsed.layers:
            print(
                f"  [{layer.index}] {layer.name} | "
                f"tracks={len(layer.tracks)}, pts={layer.total_track_points}, "
                f"dist={layer.total_distance_km:.2f} km, wpts={len(layer.waypoints)}"
            )
        return 0

    selected = _select_layers(parsed, args.layers, args.match)
    include_wpts = not args.no_waypoints
    skip_auto = not args.keep_auto_markers

    if args.split:
        out_dir = Path(args.out) if args.out else Path.cwd()
        out_dir.mkdir(parents=True, exist_ok=True)
        for layer in selected:
            gpx_text = build_gpx(layer.name, [layer], include_waypoints=include_wpts, skip_auto_start_end=skip_auto)
            target = out_dir / f"{sanitize_filename(layer.name)}.gpx"
            target.write_text(gpx_text, encoding="utf-8")
            print(f"Exported: {target} ({layer.total_distance_km:.2f} km, {layer.total_track_points} pts)")
    else:
        title = selected[0].name if len(selected) == 1 else parsed.title
        out_file = Path(args.out) if args.out else Path(f"{sanitize_filename(title)}.gpx")
        gpx_text = build_gpx(title, selected, include_waypoints=include_wpts, skip_auto_start_end=skip_auto)
        out_file.write_text(gpx_text, encoding="utf-8")
        total_km = sum(l.total_distance_km for l in selected)
        total_pts = sum(l.total_track_points for l in selected)
        print(f"Exported: {out_file} ({total_km:.2f} km, {total_pts} pts)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
