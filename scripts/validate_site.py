"""يتحقق من مجلد site قبل نشره: الولايات، الملفات، الأحجام، والبصمات.

تشغيل: python3 scripts/validate_site.py site data/states.json
"""

import gzip
import hashlib
import json
import sys
from pathlib import Path


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def check_file(site: Path, entry: dict, field: str, bytes_field: str,
               hash_field: str, errors: list[str]) -> Path | None:
    relative = entry.get(field)
    if not relative:
        errors.append(f"{entry.get('letter', '?')}: missing {field}")
        return None
    path = site / relative
    if not path.is_file():
        errors.append(f"{entry.get('letter', '?')}: missing file {relative}")
        return None
    size = path.stat().st_size
    if size == 0:
        errors.append(f"{entry.get('letter', '?')}: empty file {relative}")
    if entry.get(bytes_field) != size:
        errors.append(
            f"{entry.get('letter', '?')}: {bytes_field}={entry.get(bytes_field)} != {size}")
    expected_hash = entry.get(hash_field)
    if expected_hash and sha256(path) != expected_hash:
        errors.append(f"{entry.get('letter', '?')}: {hash_field} mismatch for {relative}")
    return path


def main() -> None:
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    site = Path(sys.argv[1])
    expected = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
    index_path = site / "index.json"
    if not index_path.is_file():
        raise SystemExit(f"missing {index_path}")
    index = json.loads(index_path.read_text(encoding="utf-8"))

    errors: list[str] = []
    for field in ("generated_at", "source", "graph_source", "attribution"):
        if not index.get(field):
            errors.append(f"index.json: missing {field}")

    states = index.get("states") or []
    expected_letters = [s["letter"] for s in expected]
    letters = [s.get("letter") for s in states]
    if letters != expected_letters:
        errors.append(f"index.json: letters {letters} != expected {expected_letters}")
    if len(set(letters)) != len(letters):
        errors.append("index.json: duplicate state letters")

    for entry in states:
        check_file(site, entry, "file", "bytes", "sha256", errors)
        graph = check_file(site, entry, "graph", "graph_bytes", "graph_sha256", errors)
        if graph is not None and graph.stat().st_size:
            try:
                with gzip.open(graph, "rb") as handle:
                    magic = handle.read(4)
            except OSError as exc:
                errors.append(f"{entry.get('letter', '?')}: unreadable graph gzip: {exc}")
            else:
                if magic != b"MKG1":
                    errors.append(f"{entry.get('letter', '?')}: graph does not start with MKG1")
        if not isinstance(entry.get("buildings"), int) or entry["buildings"] < 0:
            errors.append(f"{entry.get('letter', '?')}: buildings must be a non-negative integer")

    if errors:
        print("Site validation failed:", file=sys.stderr)
        for error in errors:
            print(f"- {error}", file=sys.stderr)
        raise SystemExit(1)
    print(f"Site OK: {len(states)} states, all files present with matching sizes and hashes")


if __name__ == "__main__":
    main()
