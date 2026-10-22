"""شبكة طرق مضغوطة لولاية واحدة، يحسب عليها تطبيق مكانك الطريق داخل الهاتف بدون خادم.

المدخلات: طرق الولاية (geojsonseq من osmium) وإشارات المرور. المخرج ملف ثنائي (ثم gzip):

    "MKG1"  uint32 N (عقد)  uint32 E (حواف موجّهة)  uint32 حجم جدول الأسماء
    int32[2N]   lng, lat × 1e6 لكل عقدة
    uint32[N+1] بداية حواف كل عقدة (CSR)
    uint32[E]   العقدة الهدف
    uint16[E]   الطول بالمتر
    uint16[E]   رقم اسم الشارع (0 = بلا اسم)
    uint8[E]    نوع الطريق (انظر CLASSES)
    uint8[E]    أعلام: 1 = عكس الاتجاه الواحد (للمشي فقط)، 2 = ممنوع للسيارات
    uint8[N]    أعلام العقدة: 1 = إشارة مرور
    UTF-8 JSON  قائمة أسماء الشوارع

تشغيل: python3 scripts/build_graph.py roads.geojsonseq signals.geojsonseq out.mkg
"""

import json
import math
import struct
import sys

CLASSES = ["motorway", "trunk", "primary", "secondary", "tertiary", "unclassified",
           "residential", "living_street", "service", "track", "road", "path"]
CLASS_OF = {c: i for i, c in enumerate(CLASSES)}
WALK_ONLY = {"footway", "path", "pedestrian", "steps", "cycleway", "bridleway"}
SKIP = {"proposed", "construction", "abandoned", "platform", "raceway", "bus_guideway",
        "corridor", "elevator", "escape", "via_ferrata"}


def meters(a, b) -> float:
    lat = math.radians((a[1] + b[1]) / 2)
    return math.hypot((b[0] - a[0]) * 111_320 * math.cos(lat), (b[1] - a[1]) * 110_574)


def key(point) -> tuple[int, int]:
    return round(point[0] * 1e6), round(point[1] * 1e6)


def read(path):
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            line = line.strip().lstrip("\x1e")
            if line:
                yield json.loads(line)


def main() -> None:
    roads_path, signals_path, out_path = sys.argv[1:4]
    index: dict[tuple[int, int], int] = {}
    coords: list[tuple[int, int]] = []
    edges: list[list[tuple[int, int, int, int, int]]] = []
    names = [""]
    name_id: dict[str, int] = {}

    def node(point) -> int:
        k = key(point)
        found = index.get(k)
        if found is None:
            found = index[k] = len(coords)
            coords.append(k)
            edges.append([])
        return found

    for feature in read(roads_path):
        props = feature.get("properties") or {}
        highway = props.get("highway") or ""
        geometry = feature.get("geometry") or {}
        if not highway or highway in SKIP or geometry.get("type") != "LineString":
            continue
        base = highway.removesuffix("_link")
        walk_only = highway in WALK_ONLY
        cls = CLASS_OF["path"] if walk_only else CLASS_OF.get(base, CLASS_OF["road"])
        oneway = props.get("oneway") in ("yes", "1", "true") or props.get("junction") == "roundabout"
        reverse = props.get("oneway") == "-1"
        label = props.get("name:ar") or props.get("name") or ""
        nid = 0
        if label:
            nid = name_id.get(label)
            if nid is None:
                nid = name_id[label] = len(names)
                names.append(label)
        nid = min(nid, 65535)
        points = geometry["coordinates"][::-1] if reverse else geometry["coordinates"]
        for a, b in zip(points, points[1:], strict=False):
            u, v = node(a), node(b)
            if u == v:
                continue
            length = min(65535, max(1, round(meters(a, b))))
            car_flag = 2 if walk_only else 0
            edges[u].append((v, length, nid, cls, car_flag))
            edges[v].append((u, length, nid, cls, car_flag | (1 if oneway or reverse else 0)))

    node_flags = bytearray(len(coords))
    signals = 0
    for feature in read(signals_path):
        point = (feature.get("geometry") or {}).get("coordinates")
        if point and key(point) in index:
            node_flags[index[key(point)]] = 1
            signals += 1

    n = len(coords)
    e = sum(len(out) for out in edges)
    names_blob = json.dumps(names, ensure_ascii=False).encode("utf-8")
    with open(out_path, "wb") as f:
        f.write(b"MKG1" + struct.pack("<III", n, e, len(names_blob)))
        f.write(struct.pack(f"<{2 * n}i", *(c for pair in coords for c in pair)))
        offsets, total = [], 0
        for out in edges:
            offsets.append(total)
            total += len(out)
        offsets.append(total)
        f.write(struct.pack(f"<{n + 1}I", *offsets))
        flat = [edge for out in edges for edge in out]
        f.write(struct.pack(f"<{e}I", *(x[0] for x in flat)))
        f.write(struct.pack(f"<{e}H", *(x[1] for x in flat)))
        f.write(struct.pack(f"<{e}H", *(x[2] for x in flat)))
        f.write(bytes(x[3] for x in flat))
        f.write(bytes(x[4] for x in flat))
        f.write(bytes(node_flags))
        f.write(names_blob)
    print(f"{out_path}: {n} nodes, {e} edges, {len(names) - 1} street names, {signals} signals")


if __name__ == "__main__":
    main()
