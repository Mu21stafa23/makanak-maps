"""شبكة طرق مضغوطة لولاية واحدة، يحسب عليها تطبيق مكانك الطريق داخل الهاتف بدون خادم.

المدخلات: طرق الولاية (geojsonseq من osmium) وإشارات المرور. المخرج ملف ثنائي (ثم gzip):

    "MKG1"  uint32 N (عقد)  uint32 E (حواف موجّهة)  uint32 حجم جدول الأسماء
    int32[2N]   lng, lat × 1e6 لكل عقدة
    uint32[N+1] بداية حواف كل عقدة (CSR)
    uint32[E]   العقدة الهدف
    uint16[E]   الطول بالمتر
    uint16[E]   رقم اسم الشارع (0 = بلا اسم)
    uint8[E]    نوع الطريق (انظر CLASSES)
    uint8[E]    أعلام: 1 = عكس الاتجاه الواحد (للمشي فقط)، 2 = ممنوع للسيارات،
                4 = ممنوع للمشي
    uint8[N]    أعلام العقدة: 1 = إشارة مرور
    UTF-8 JSON  قائمة أسماء الشوارع

كل الأعداد little-endian. التطبيق يجب أن يحترم أعلام المنع؛ الحافة التي لا تصلح
للسيارات ولا للمشي لا تُكتب أصلًا.

تشغيل: python3 scripts/build_graph.py roads.geojsonseq signals.geojsonseq out.mkg
"""

import json
import math
import struct
import sys
from array import array

CLASSES = ["motorway", "trunk", "primary", "secondary", "tertiary", "unclassified",
           "residential", "living_street", "service", "track", "road", "path"]
CLASS_OF = {c: i for i, c in enumerate(CLASSES)}
WALK_ONLY = {"footway", "path", "pedestrian", "steps", "cycleway", "bridleway"}
SKIP = {"proposed", "construction", "abandoned", "platform", "raceway", "bus_guideway",
        "corridor", "elevator", "escape", "via_ferrata"}

FLAG_WRONG_WAY = 1
FLAG_NO_CARS = 2
FLAG_NO_WALKING = 4

# قيم OSM التي تسمح بالمرور صراحة، والتي تمنعه. destination/customers تعني
# الوصول لغرض محلي فقط؛ نسمح بها حتى لا تنقطع البيوت والمحلات عن الشبكة.
ACCESS_ALLOWED = {"yes", "designated", "permissive", "official", "destination", "customers"}
ACCESS_DENIED = {"no", "private"}

MAX_NAME_ID = 65535
MAX_EDGE_METERS = 60_000  # أقل من حد uint16، مع تقسيم المقاطع الأطول
SIGNAL_SNAP_METERS = 30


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


def _access(props, *keys):
    """True/False عند وجود قيمة صريحة لأحد المفاتيح، وNone عند غيابها."""
    for name in keys:
        value = str(props.get(name) or "").strip().lower()
        if value in ACCESS_ALLOWED:
            return True
        if value in ACCESS_DENIED:
            return False
    return None


def access_flags(props, highway) -> int | None:
    """أعلام المنع لهذا الطريق، أو None إذا كان ممنوعًا على السيارات والمشي معًا."""
    base = highway.removesuffix("_link")
    cars = highway not in WALK_ONLY
    walking = base != "motorway"

    general = _access(props, "access")
    if general is not None:
        cars = walking = general
    vehicle = _access(props, "motor_vehicle", "motorcar", "vehicle")
    if vehicle is not None:
        cars = vehicle
    foot = _access(props, "foot")
    if foot is not None:
        walking = foot

    if not cars and not walking:
        return None
    flags = 0
    if not cars:
        flags |= FLAG_NO_CARS
    if not walking:
        flags |= FLAG_NO_WALKING
    return flags


def subdivided(points):
    """يقسّم المقاطع الطويلة حتى لا يتجاوز طول أي حافة حدّ uint16."""
    out = [points[0]]
    for a, b in zip(points, points[1:], strict=False):
        parts = max(1, math.ceil(meters(a, b) / MAX_EDGE_METERS))
        for i in range(1, parts + 1):
            t = i / parts
            out.append([a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t])
    return out


def snap_signals(coords, signal_points) -> tuple[bytearray, int]:
    """يربط كل إشارة بأقرب عقدة ضمن SIGNAL_SNAP_METERS، لا بالمطابقة التامة فقط."""
    cell = 1000  # 0.001 درجة، نحو 110 أمتار
    grid: dict[tuple[int, int], list[int]] = {}
    for i, (lng, lat) in enumerate(coords):
        grid.setdefault((lng // cell, lat // cell), []).append(i)

    flags = bytearray(len(coords))
    matched = 0
    for point in signal_points:
        lng, lat = key(point)
        best, best_distance = None, SIGNAL_SNAP_METERS
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for i in grid.get((lng // cell + dx, lat // cell + dy), []):
                    node_point = (coords[i][0] / 1e6, coords[i][1] / 1e6)
                    distance = meters(point, node_point)
                    if distance <= best_distance:
                        best, best_distance = i, distance
        if best is not None:
            flags[best] = 1
            matched += 1
    return flags, matched


def _write_array(handle, typecode, values) -> None:
    data = array(typecode, values)
    if sys.byteorder == "big":
        data.byteswap()
    data.tofile(handle)


def main() -> None:
    if len(sys.argv) != 4:
        raise SystemExit(__doc__)
    roads_path, signals_path, out_path = sys.argv[1:4]
    index: dict[tuple[int, int], int] = {}
    coords: list[tuple[int, int]] = []
    edges: list[list[tuple[int, int, int, int, int]]] = []
    names = [""]
    name_id: dict[str, int] = {}
    dropped_names: set[str] = set()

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
        points = geometry.get("coordinates") or []
        if not highway or highway in SKIP or geometry.get("type") != "LineString" or len(points) < 2:
            continue
        flags = access_flags(props, highway)
        if flags is None:
            continue
        base = highway.removesuffix("_link")
        cls = CLASS_OF["path"] if highway in WALK_ONLY else CLASS_OF.get(base, CLASS_OF["road"])
        oneway = props.get("oneway") in ("yes", "1", "true") or props.get("junction") == "roundabout"
        reverse = props.get("oneway") == "-1"
        label = props.get("name:ar") or props.get("name") or ""
        nid = 0
        if label:
            nid = name_id.get(label, 0)
            if not nid and label not in dropped_names:
                if len(names) <= MAX_NAME_ID:
                    nid = name_id[label] = len(names)
                    names.append(label)
                else:
                    # لا نربط الاسم برقم اسم آخر؛ يبقى الطريق بلا اسم ونبلّغ في السجل.
                    dropped_names.add(label)
        if reverse:
            points = points[::-1]
        points = subdivided(points)
        for a, b in zip(points, points[1:], strict=False):
            u, v = node(a), node(b)
            if u == v:
                continue
            length = min(65535, max(1, round(meters(a, b))))
            edges[u].append((v, length, nid, cls, flags))
            wrong_way = FLAG_WRONG_WAY if (oneway or reverse) else 0
            edges[v].append((u, length, nid, cls, flags | wrong_way))

    signal_points = []
    for feature in read(signals_path):
        point = (feature.get("geometry") or {}).get("coordinates")
        if point and len(point) >= 2:
            signal_points.append(point)
    node_flags, signals = snap_signals(coords, signal_points)

    n = len(coords)
    e = sum(len(out) for out in edges)
    names_blob = json.dumps(names, ensure_ascii=False).encode("utf-8")
    with open(out_path, "wb") as f:
        f.write(b"MKG1" + struct.pack("<III", n, e, len(names_blob)))
        _write_array(f, "i", (c for pair in coords for c in pair))
        offsets, total = [], 0
        for out in edges:
            offsets.append(total)
            total += len(out)
        offsets.append(total)
        _write_array(f, "I", offsets)
        flat = [edge for out in edges for edge in out]
        _write_array(f, "I", (x[0] for x in flat))
        _write_array(f, "H", (x[1] for x in flat))
        _write_array(f, "H", (x[2] for x in flat))
        f.write(bytes(x[3] for x in flat))
        f.write(bytes(x[4] for x in flat))
        f.write(bytes(node_flags))
        f.write(names_blob)
    print(f"{out_path}: {n} nodes, {e} edges, {len(names) - 1} street names"
          f" ({len(dropped_names)} dropped over the {MAX_NAME_ID} limit),"
          f" {signals}/{len(signal_points)} signals")


if __name__ == "__main__":
    main()
