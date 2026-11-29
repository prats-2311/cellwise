"""Fetch and convert the CC0-1.0 SheetJS/enron_xls nuix/ corpus (dev tool only)."""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path

REPO = "SheetJS/enron_xls"
SHA = "5b73fc395cbe4727a986ab02a5028c1c1585617f"
LICENSE = "CC0-1.0"
ROOT = Path(__file__).resolve().parents[1]


def select_paths(paths: list[str]) -> list[str]:
    """Keep only .xls paths strictly inside nuix/, sorted."""
    return sorted(p for p in paths if p.startswith("nuix/") and p.lower().endswith(".xls"))


def _get_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "cellwise-fetch"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _download(url: str, dst: Path) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": "cellwise-fetch"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        dst.write_bytes(resp.read())


def _cells_name(rel: str) -> str:
    flat = rel.removeprefix("nuix/").replace("/", "__")
    if flat.lower().endswith(".xls"):
        flat = flat[:-4]
    return f"{flat}.cells.json"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Fetch and convert SheetJS/enron_xls nuix/ .xls files.")
    ap.add_argument("--dest", default="data/cache/enron-nuix")
    ap.add_argument("--limit", type=int, default=None)
    args = ap.parse_args(argv)

    dest = Path(args.dest)
    xls_dir = dest / "xls"
    cells_dir = dest / "cells"
    xls_dir.mkdir(parents=True, exist_ok=True)
    cells_dir.mkdir(parents=True, exist_ok=True)

    tree_url = f"https://api.github.com/repos/{REPO}/git/trees/{SHA}?recursive=1"
    tree = _get_json(tree_url).get("tree", [])
    sizes = {item["path"]: item.get("size", 0) for item in tree if item.get("type") == "blob"}
    selected = select_paths(list(sizes))
    if args.limit is not None:
        selected = selected[: args.limit]

    converter = ROOT / "tools" / "xls_to_cells.mjs"
    records = []
    total = len(selected)
    for idx, rel in enumerate(selected, 1):
        if not rel.startswith("nuix/"):
            raise ValueError(f"refusing path outside nuix/: {rel}")
        xls_path = xls_dir / rel
        xls_path.parent.mkdir(parents=True, exist_ok=True)
        expected_size = sizes[rel]
        if not (xls_path.exists() and xls_path.stat().st_size == expected_size):
            raw_url = f"https://raw.githubusercontent.com/{REPO}/{SHA}/{urllib.parse.quote(rel)}"
            _download(raw_url, xls_path)

        data = xls_path.read_bytes()
        sha256 = hashlib.sha256(data).hexdigest()

        cells_path = cells_dir / _cells_name(rel)
        converted = False
        if cells_path.exists() and cells_path.stat().st_size > 0:
            converted = True
        else:
            p = subprocess.run(
                ["node", str(converter), str(xls_path), str(cells_path)],
                capture_output=True,
                text=True,
                cwd=ROOT,
            )
            if p.returncode == 0 and cells_path.exists() and cells_path.stat().st_size > 0:
                converted = True
            else:
                if cells_path.exists():
                    cells_path.unlink()
                print(f"warn: failed to convert {rel}: {p.stderr.strip()}", file=sys.stderr)

        records.append({
            "path": rel,
            "size": len(data),
            "sha256": sha256,
            "converted": converted,
        })
        if idx % 50 == 0 or idx == total:
            ok_n = sum(1 for r in records if r["converted"])
            print(f"[{idx}/{total}] fetched & converted ({ok_n} converted)", flush=True)

    manifest = {"repo": REPO, "sha": SHA, "license": LICENSE, "files": records}
    (dest / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
