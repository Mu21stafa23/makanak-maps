import gzip
import hashlib
import json
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import build_graph  # noqa: E402
import validate_site  # noqa: E402


def feature(props, coordinates):
    return {"properties": props,
            "geometry": {"type": "LineString", "coordinates": coordinates}}


def write_seq(path, features):
    path.write_text(
        "\n".join("\x1e" + json.dumps(f, ensure_ascii=False) for f in features),
        encoding="utf-8")


def parse_graph(path):
    data = path.read_bytes()
    assert data[:4] == b"MKG1"
    n, e, names_size = struct.unpack_from("<III", data, 4)
    offset = 16
    coords = struct.unpack_from(f"<{2 * n}i", data, offset)
    offset += 8 * n
    offsets = struct.unpack_from(f"<{n + 1}I", data, offset)
    offset += 4 * (n + 1)
    targets = struct.unpack_from(f"<{e}I", data, offset)
    offset += 4 * e
    lengths = struct.unpack_from(f"<{e}H", data, offset)
    offset += 2 * e
    name_ids = struct.unpack_from(f"<{e}H", data, offset)
    offset += 2 * e
    classes = data[offset:offset + e]
    offset += e
    flags = data[offset:offset + e]
    offset += e
    node_flags = data[offset:offset + n]
    offset += n
    names = json.loads(data[offset:offset + names_size].decode("utf-8"))
    assert offset + names_size == len(data)
    return {"n": n, "e": e, "coords": coords, "offsets": offsets,
            "targets": targets, "lengths": lengths, "name_ids": name_ids,
            "classes": classes, "flags": flags, "node_flags": node_flags,
            "names": names}


class AccessFlagsTest(unittest.TestCase):
    def test_defaults(self):
        self.assertEqual(build_graph.access_flags({}, "residential"), 0)
        self.assertEqual(build_graph.access_flags({}, "footway"),
                         build_graph.FLAG_NO_CARS)
        self.assertEqual(build_graph.access_flags({}, "motorway"),
                         build_graph.FLAG_NO_WALKING)
        self.assertEqual(build_graph.access_flags({}, "motorway_link"),
                         build_graph.FLAG_NO_WALKING)

    def test_explicit_tags_override_defaults(self):
        self.assertEqual(
            build_graph.access_flags({"motor_vehicle": "no"}, "residential"),
            build_graph.FLAG_NO_CARS)
        self.assertEqual(
            build_graph.access_flags({"foot": "no"}, "residential"),
            build_graph.FLAG_NO_WALKING)
        self.assertEqual(
            build_graph.access_flags({"foot": "yes"}, "motorway"), 0)
        self.assertEqual(
            build_graph.access_flags({"motor_vehicle": "yes"}, "footway"), 0)

    def test_private_and_general_denial(self):
        self.assertIsNone(build_graph.access_flags({"access": "private"}, "service"))
        self.assertIsNone(build_graph.access_flags({"access": "no"}, "residential"))
        # منع عام مع سماح صريح للمشي يبقي الطريق للمشاة فقط.
        self.assertEqual(
            build_graph.access_flags({"access": "private", "foot": "yes"}, "service"),
            build_graph.FLAG_NO_CARS)


class BuildGraphTest(unittest.TestCase):
    def run_build(self, roads, signals=()):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        write_seq(folder / "roads.geojsonseq", roads)
        write_seq(folder / "signals.geojsonseq", [
            {"geometry": {"type": "Point", "coordinates": point}} for point in signals])
        out = folder / "out.mkg"
        result = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "build_graph.py"),
             str(folder / "roads.geojsonseq"), str(folder / "signals.geojsonseq"),
             str(out)],
            check=True, capture_output=True, text=True)
        return parse_graph(out), result.stdout

    def test_oneway_private_and_motorway(self):
        graph, output = self.run_build([
            feature({"highway": "residential", "oneway": "yes", "name:ar": "شارع أ"},
                    [[32.500, 15.500], [32.501, 15.500]]),
            feature({"highway": "service", "access": "private"},
                    [[32.501, 15.500], [32.502, 15.500]]),
            feature({"highway": "motorway"},
                    [[32.501, 15.500], [32.501, 15.501]]),
        ], signals=[[32.501, 15.500], [32.5011, 15.5001], [33.0, 16.0]])

        # الطريق الخاص لم يصنع عقدة ولا حافة.
        self.assertEqual(graph["n"], 3)
        self.assertEqual(graph["e"], 4)
        self.assertEqual(graph["names"], ["", "شارع أ"])
        flags = sorted(graph["flags"])
        self.assertEqual(flags, [0, build_graph.FLAG_WRONG_WAY,
                                 build_graph.FLAG_NO_WALKING,
                                 build_graph.FLAG_NO_WALKING])
        # إشارة مطابقة وأخرى قريبة انربطتا بنفس العقدة، والبعيدة سقطت.
        self.assertEqual(sorted(graph["node_flags"]), [0, 0, 1])
        self.assertIn("2/3 signals", output)

    def test_long_segment_is_subdivided(self):
        graph, _ = self.run_build([
            feature({"highway": "primary"}, [[32.0, 15.0], [33.0, 15.0]])])
        self.assertGreater(graph["n"], 2)
        self.assertTrue(all(length <= 65535 for length in graph["lengths"]))


class ValidateSiteTest(unittest.TestCase):
    def test_valid_site_and_hash_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            site = Path(tmp) / "site"
            (site / "states").mkdir(parents=True)
            map_file = site / "states" / "K.pmtiles"
            map_file.write_bytes(b"fake-pmtiles")
            graph_file = site / "states" / "K.mkg.gz"
            with gzip.open(graph_file, "wb") as handle:
                handle.write(b"MKG1rest")
            states = [{"letter": "K", "name_ar": "الخرطوم", "name_en": "Khartoum",
                       "bbox": [31.7, 15.17, 34.4, 16.62]}]
            index = {
                "generated_at": "2026-12-17T00:00:00Z",
                "source": "Protomaps test",
                "graph_source": "Geofabrik test",
                "attribution": "© OpenStreetMap contributors",
                "states": [dict(
                    states[0], file="states/K.pmtiles", bytes=map_file.stat().st_size,
                    sha256=validate_site.sha256(map_file),
                    graph="states/K.mkg.gz", graph_bytes=graph_file.stat().st_size,
                    graph_sha256=hashlib.sha256(graph_file.read_bytes()).hexdigest(),
                    buildings=3)],
            }
            (site / "index.json").write_text(json.dumps(index), encoding="utf-8")
            states_path = Path(tmp) / "states.json"
            states_path.write_text(json.dumps(states), encoding="utf-8")

            command = [sys.executable, str(ROOT / "scripts" / "validate_site.py"),
                       str(site), str(states_path)]
            subprocess.run(command, check=True, capture_output=True, text=True)

            map_file.write_bytes(b"tampered!")
            result = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(result.returncode, 1)
            self.assertIn("sha256 mismatch", result.stderr)


class StatesDataTest(unittest.TestCase):
    def test_states_are_well_formed(self):
        states = json.loads((ROOT / "data" / "states.json").read_text(encoding="utf-8"))
        self.assertEqual(len(states), 18)
        self.assertEqual(len({s["letter"] for s in states}), 18)
        for state in states:
            west, south, east, north = state["bbox"]
            self.assertLess(west, east, state["name_en"])
            self.assertLess(south, north, state["name_en"])


if __name__ == "__main__":
    unittest.main()
