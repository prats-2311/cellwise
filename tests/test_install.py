"""A regular install (what `pipx install` does) works outside the repo: demo, checks and the page."""
import json
import os
import re
import shutil
import site
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def installed(tmp_path_factory):
    work = tmp_path_factory.mktemp("install")
    wheels = work / "wheels"
    subprocess.run([sys.executable, "-m", "pip", "wheel", str(ROOT), "--no-deps", "-w", str(wheels), "-q"],
                   check=True, cwd=work)
    (wheel,) = wheels.glob("cellwise-*.whl")
    venv = work / "venv"
    subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True)
    bindir = venv / ("Scripts" if os.name == "nt" else "bin")
    py = bindir / ("python.exe" if os.name == "nt" else "python")
    subprocess.run([str(py), "-m", "pip", "install", "--no-deps", "-q", str(wheel)], check=True)
    # reuse this environment's dependencies (relate-db, openpyxl, mcp) without downloading them
    target = Path(subprocess.check_output([str(py), "-c", "import site; print(site.getsitepackages()[0])"],
                                          text=True).strip())
    (target / "_cellwise_test_deps.pth").write_text("\n".join(site.getsitepackages()) + "\n")
    outside = work / "elsewhere"
    outside.mkdir()
    return py, outside


def run(installed, *args, **kw):
    py, outside = installed
    env = {k: v for k, v in os.environ.items() if k not in ("CELLWISE_VAULT", "CELLWISE_WEB")}
    return subprocess.run([str(py), "-m", "cellwise", *args], capture_output=True, text=True, cwd=outside,
                          env=env, **kw)


def test_the_wheel_carries_the_vault_and_the_page():
    work = Path(os.environ.get("TMPDIR", "/tmp"))
    out = subprocess.run([sys.executable, "-m", "pip", "wheel", str(ROOT), "--no-deps", "-w",
                          str(work / "cw-wheel-check"), "-q"], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    import zipfile
    (wheel,) = (work / "cw-wheel-check").glob("cellwise-*.whl")
    names = zipfile.ZipFile(wheel).namelist()
    assert any(n.startswith("cellwise/_bundled/vault/Smell/") and n.endswith(".md") for n in names)
    assert "cellwise/_bundled/web/index.html" in names and "cellwise/_bundled/web/data/el-paso.json" in names
    assert not any("/_test_" in n for n in names)
    shutil.rmtree(work / "cw-wheel-check")


def test_demo_and_checks_work_from_a_regular_install(installed):
    p = run(installed, "demo", "--json")
    assert p.returncode == 0, p.stderr
    assert json.loads(p.stdout)["summary"]["after_fix_delta"] == pytest.approx(1_910_166, abs=1)
    p = run(installed, "checks", "--json")
    assert p.returncode == 0, p.stderr
    assert {"input-ignored", "near-miss-number"} <= {s["name"] for s in json.loads(p.stdout)["smells"]}
    py, outside = installed
    assert not (outside / "vault").exists()  # it used the bundled copy, not a stray folder


def test_the_page_is_served_from_a_regular_install(installed):
    py, outside = installed
    proc = subprocess.Popen([str(py), "-m", "cellwise", "web", "--port", "0"], stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, cwd=outside)
    try:
        url = proc.stdout.readline().strip()
        assert re.match(r"^http://127\.0\.0\.1:\d+/$", url), url
        for _ in range(50):
            try:
                html = urllib.request.urlopen(url, timeout=2).read().decode()
                break
            except OSError:
                time.sleep(0.1)
        assert "Cellwise" in html
        data = json.loads(urllib.request.urlopen(url + "data/el-paso.json", timeout=2).read())
        assert len(data["cells"]) == 71
        assert proc.stdout.readline().strip().startswith(f"workbook graph: {url}graph.html")
        graph = urllib.request.urlopen(url + "graph.html", timeout=2).read().decode()
        assert "Workbook graph" in graph and 'src="map.js"' in graph
        folder = json.loads(urllib.request.urlopen(url + "data/folder/index.json", timeout=2).read())
        assert len(folder["files"]) == 4
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def test_export_web_refuses_to_write_into_the_install(installed):
    p = run(installed, "export-web")
    assert p.returncode == 2 and "--out" in (p.stdout + p.stderr)
