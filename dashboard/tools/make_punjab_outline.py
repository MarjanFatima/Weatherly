"""Builds dashboard/punjab.js: a simplified outline of Punjab (Pakistan) for the background of the motorway map.

Source: Natural Earth 1:10m "Admin 1 - States, Provinces" (public domain, https://www.naturalearthdata.com).
Run once, only if you want to rebuild the outline (the output is committed):
    curl -L -o /tmp/adm1.geojson https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_10m_admin_1_states_provinces.geojson
    python dashboard/tools/make_punjab_outline.py /tmp/adm1.geojson
"""
import json
import sys
from pathlib import Path

TOLERANCE = 0.03   # degrees (about 3 km): keeps the shape, drops most of the 1000s of points


def simplify(pts, tol):
    """Douglas-Peucker line simplification."""
    if len(pts) < 3:
        return pts
    (x1, y1), (x2, y2) = pts[0], pts[-1]
    dx, dy = x2 - x1, y2 - y1
    norm = (dx * dx + dy * dy) ** 0.5 or 1e-12
    dists = [abs(dy * (x - x1) - dx * (y - y1)) / norm for x, y in pts[1:-1]]
    i = max(range(len(dists)), key=dists.__getitem__)
    if dists[i] <= tol:
        return [pts[0], pts[-1]]
    return simplify(pts[: i + 2], tol)[:-1] + simplify(pts[i + 1:], tol)


def simplify_ring(ring, tol):
    """A closed ring starts and ends on the same point, so split it at the point farthest from the start first."""
    x0, y0 = ring[0]
    k = max(range(len(ring)), key=lambda i: (ring[i][0] - x0) ** 2 + (ring[i][1] - y0) ** 2)
    return simplify(ring[: k + 1], tol)[:-1] + simplify(ring[k:], tol)


def main(src):
    feats = json.loads(Path(src).read_text(encoding="utf-8"))["features"]
    f = next(x for x in feats if x["properties"]["adm0_a3"] == "PAK" and x["properties"]["name"] == "Punjab")
    g = f["geometry"]
    polys = g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]
    rings = [simplify_ring(p[0], TOLERANCE) for p in polys]
    rings = [[[round(lat, 3), round(lon, 3)] for lon, lat in r] for r in rings if len(r) > 3]
    out = Path(__file__).resolve().parents[1] / "punjab.js"
    out.write_text("// Outline of Punjab (Pakistan) as [lat, lon] rings, simplified. Made with Natural Earth (public domain).\n"
                   "// Rebuild with dashboard/tools/make_punjab_outline.py\n"
                   f"window.PUNJAB_OUTLINE = {json.dumps(rings, separators=(',', ':'))};\n", encoding="utf-8")
    print(f"{out}: {len(rings)} ring(s), {sum(map(len, rings))} points")


if __name__ == "__main__":
    main(sys.argv[1])
