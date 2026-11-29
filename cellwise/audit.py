"""Audit every workbook in a directory and optionally write findings into a Relate vault."""
from __future__ import annotations

import hashlib
import importlib.metadata
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from cellwise.checks import DEFAULT_VAULT
from cellwise.graph import load_smells

RARE_KINDS = ("input_ignored", "near_miss_number")


def _is_workbook(path: Path) -> bool:
    name = path.name.lower()
    return path.is_file() and (name.endswith(".cells.json") or path.suffix.lower() in (".xlsx", ".xlsm"))


def _slug(filename: str) -> str:
    base = filename
    for ext in (".cells.json", ".xlsx", ".xlsm"):
        if base.lower().endswith(ext):
            base = base[: -len(ext)]
            break
    return re.sub(r"[^a-z0-9]+", "-", base.lower()).strip("-")


def _git_sha() -> str | None:
    try:
        p = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True)
        return p.stdout.strip() or None if p.returncode == 0 else None
    except Exception:
        return None


def _child_error(p: subprocess.CompletedProcess[str]) -> str:
    for stream in (p.stdout, p.stderr):
        text = (stream or "").strip()
        if not text:
            continue
        try:
            err = json.loads(text).get("error")
            if isinstance(err, dict) and err.get("message"):
                return str(err["message"])
        except Exception:
            pass
        return text.splitlines()[-1]
    return f"exit code {p.returncode}"


def _audit_one(wb_path: Path, timeout: float, smell_kinds: list[str]) -> tuple[dict, list[dict]]:
    t0 = time.perf_counter()
    base = {"file": wb_path.name, "cells": 0, "feeds": 0, "counts": {k: 0 for k in smell_kinds}}
    with tempfile.TemporaryDirectory() as tmp:
        store_dir = Path(tmp) / "store"
        try:
            p_load = subprocess.run(
                [sys.executable, "-m", "cellwise", "load", str(wb_path), "--store", str(store_dir), "--json"],
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            return {**base, "status": "timeout", "seconds": round(time.perf_counter() - t0, 3),
                    "error": f"load timed out after {timeout}s"}, []

        if p_load.returncode != 0:
            return {**base, "status": "load_error", "seconds": round(time.perf_counter() - t0, 3),
                    "error": _child_error(p_load)}, []

        try:
            p_risks = subprocess.run(
                [sys.executable, "-m", "cellwise", "risks", "--store", str(store_dir), "--json"],
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            return {**base, "status": "timeout", "seconds": round(time.perf_counter() - t0, 3),
                    "error": f"risks timed out after {timeout}s"}, []

        if p_risks.returncode != 0:
            return {**base, "status": "risks_error", "seconds": round(time.perf_counter() - t0, 3),
                    "error": _child_error(p_risks)}, []

    load_data = json.loads(p_load.stdout)
    risks_data = json.loads(p_risks.stdout)
    counts = {k: risks_data["counts"].get(k, 0) for k in smell_kinds}
    findings = []
    for r in risks_data["risks"]:
        if r["kind"] not in RARE_KINDS:
            continue
        fid = "f-" + hashlib.sha1(f"{wb_path.name}|{r['kind']}|{r['cell']}".encode()).hexdigest()[:10]
        findings.append({
            "id": fid,
            "kind": r["kind"],
            "file": wb_path.name,
            "cell": r["cell"],
            "label": r["label"],
            "detail": r["detail"],
            "evidence": r["evidence"],
            "totals": r["totals"],
        })
    wb_entry = {
        "file": wb_path.name,
        "status": "ok",
        "cells": load_data["cells"],
        "feeds": load_data["feeds"],
        "counts": counts,
        "seconds": round(time.perf_counter() - t0, 3),
        "error": None,
    }
    return wb_entry, findings


def _summary_md(results: dict) -> str:
    f = results["files"]
    lines = [
        "# Cellwise Corpus Audit",
        "",
        f"- Date: `{results['date']}` | Git SHA: `{results['git_sha']}` | `relate-db`: `{results['relate_db']}`",
        f"- Source: `{results['source']['dir']}`" + (f" ({results['source']['note']})" if results["source"]["note"] else ""),
        f"- Workbooks: {f['total']} total · {f['ok']} ok · {f['with_formulas']} with formulas · "
        f"{f['load_error']} load_error · {f['risks_error']} risks_error · {f['timeout']} timeout",
        "",
        "| Smell | Findings | Workbooks |",
        "|---|---:|---:|",
    ]
    for kind, cnt in results["counts"].items():
        lines.append(f"| `{kind}` | {cnt} | {results['files_with'][kind]} |")
    ranked = sorted(
        results["findings"],
        key=lambda x: (0 if x["kind"] == "near_miss_number" else 1, x["file"], x["cell"]),
    )[:15]
    if ranked:
        lines.extend(["", "## Sample Findings", ""])
        for item in ranked:
            lines.append(f"- `{item['file']}` · `{item['cell']}` · {item['detail']}")
    return "\n".join(lines) + "\n"


def _parse_finding_review(path: Path) -> tuple[str, str, str | None]:
    """Read (review, review_note, workbook_slug) from an existing Finding markdown file."""
    text = path.read_text()
    review = "unreviewed"
    review_note = ""
    wb_slug = None
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return review, review_note, wb_slug
    in_wb = False
    for line in lines[1:]:
        if line.strip() == "---":
            break
        if line.startswith("review:"):
            raw = line.split(":", 1)[1].strip()
            review = json.loads(raw) if raw.startswith('"') else raw
            in_wb = False
        elif line.startswith("review_note:"):
            raw = line.split(":", 1)[1].strip()
            review_note = json.loads(raw) if raw.startswith('"') else raw
            in_wb = False
        elif line.startswith("IN_WORKBOOK:"):
            in_wb = True
        elif in_wb and line.strip().startswith("-"):
            m = re.search(r"\[\[Workbook/([^\]]+)\]\]", line)
            if m:
                wb_slug = m.group(1)
        elif not line.startswith(" ") and not line.startswith("\t"):
            in_wb = False
    return review, review_note, wb_slug


def _write_vault(vault_dir: Path, results: dict, smell_by_kind: dict[str, str]) -> None:
    finding_dir = vault_dir / "Finding"
    wb_dir = vault_dir / "Workbook"
    finding_dir.mkdir(parents=True, exist_ok=True)
    wb_dir.mkdir(parents=True, exist_ok=True)

    slug_by_file: dict[str, str] = {}
    used_slugs: set[str] = set()
    for w in results["workbooks"]:
        base = _slug(w["file"]) or "workbook"
        slug = base
        n = 2
        while slug in used_slugs:
            slug = f"{base}-{n}"
            n += 1
        used_slugs.add(slug)
        slug_by_file[w["file"]] = slug

    wb_by_file = {w["file"]: w for w in results["workbooks"]}
    current_ids: set[str] = set()
    linked_slugs: set[str] = set()

    for f in results["findings"]:
        fid = f["id"]
        current_ids.add(fid)
        slug = slug_by_file[f["file"]]
        linked_slugs.add(slug)
        fpath = finding_dir / f"{fid}.md"

        review, review_note = "unreviewed", ""
        if fpath.exists():
            old_rev, old_note, _ = _parse_finding_review(fpath)
            if old_rev != "unreviewed":
                review, review_note = old_rev, old_note

        smell_name = smell_by_kind[f["kind"]]
        ev_json_str = json.dumps(f["evidence"])
        content = "\n".join([
            "---",
            "type: Finding",
            f"name: {json.dumps(fid)}",
            f"kind: {json.dumps(f['kind'])}",
            f"cell: {json.dumps(f['cell'])}",
            f"label: {json.dumps(f['label'])}",
            f"detail: {json.dumps(f['detail'])}",
            f"evidence_json: {json.dumps(ev_json_str)}",
            f"totals: {json.dumps(f['totals'])}",
            f"review: {review}",
            f"review_note: {json.dumps(review_note)}",
            "FOUND_BY:",
            f'  - "[[Smell/{smell_name}]]"',
            "IN_WORKBOOK:",
            f'  - "[[Workbook/{slug}]]"',
            "---",
            f["detail"],
            "",
        ])
        fpath.write_text(content)

    for p in list(finding_dir.glob("*.md")):
        if p.stem in current_ids:
            continue
        old_rev, _, old_wb = _parse_finding_review(p)
        if old_rev == "unreviewed":
            p.unlink()
        elif old_wb:
            linked_slugs.add(old_wb)

    for fname, slug in slug_by_file.items():
        if slug not in linked_slugs:
            continue
        w = wb_by_file[fname]
        if w["counts"].get("input_ignored", 0) + w["counts"].get("near_miss_number", 0) == 0:
            continue
        wpath = wb_dir / f"{slug}.md"
        wpath.write_text("\n".join([
            "---",
            "type: Workbook",
            f"name: {json.dumps(slug)}",
            f"file: {json.dumps(w['file'])}",
            f"cells: {w['cells']}",
            f"feeds: {w['feeds']}",
            f"status: {json.dumps(w['status'])}",
            "---",
            f"Audited by cellwise audit on {results['date']}.",
            "",
        ]))

    for p in list(wb_dir.glob("*.md")):
        if p.stem not in linked_slugs:
            p.unlink()


def audit_corpus(
    directory: str | Path,
    *,
    out: str | Path | None = None,
    write_vault: str | Path | None = None,
    timeout: float = 120.0,
    jobs: int | None = None,
    source_note: str | None = None,
) -> dict:
    dir_path = Path(directory)
    if not dir_path.is_dir():
        raise ValueError(f"not a directory: {directory}")
    files = sorted((p for p in dir_path.iterdir() if _is_workbook(p)), key=lambda p: p.name)
    if not files:
        raise ValueError(f"no workbooks (.cells.json, .xlsx, .xlsm) in {directory}")

    smells = load_smells(DEFAULT_VAULT)
    smell_kinds = [s.kind for s in smells]
    smell_by_kind = {s.kind: s.name for s in smells}
    workers = jobs if jobs is not None else min(4, os.cpu_count() or 1)

    workbooks = []
    findings = []
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = [pool.submit(_audit_one, p, timeout, smell_kinds) for p in files]
        for fut in futures:
            wb_entry, wb_findings = fut.result()
            workbooks.append(wb_entry)
            findings.extend(wb_findings)

    workbooks.sort(key=lambda w: w["file"])
    findings.sort(key=lambda f: (f["file"], f["kind"], f["cell"]))

    counts = {k: 0 for k in smell_kinds}
    files_with = {k: 0 for k in smell_kinds}
    file_stats = {"total": len(workbooks), "ok": 0, "load_error": 0, "risks_error": 0, "timeout": 0, "with_formulas": 0}
    for w in workbooks:
        st = w["status"]
        file_stats[st] = file_stats.get(st, 0) + 1
        if st == "ok":
            if w["feeds"] > 0:
                file_stats["with_formulas"] += 1
            for k, v in w["counts"].items():
                counts[k] = counts.get(k, 0) + v
                if v > 0:
                    files_with[k] = files_with.get(k, 0) + 1

    results = {
        "generated_by": "cellwise audit",
        "date": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "git_sha": _git_sha(),
        "relate_db": importlib.metadata.version("relate-db"),
        "source": {"dir": str(directory), "note": source_note},
        "files": file_stats,
        "counts": counts,
        "files_with": files_with,
        "workbooks": workbooks,
        "findings": findings,
    }

    if out is not None:
        out_path = Path(out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(results, indent=2) + "\n")
        (out_path.parent / "summary.md").write_text(_summary_md(results))

    if write_vault is not None:
        _write_vault(Path(write_vault), results, smell_by_kind)

    return results
