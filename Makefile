.PHONY: install test demo verify reset-demo neo4j-browser

install:
	[ -d .venv ] || python3 -m venv .venv && .venv/bin/pip install -e .

test:
	.venv/bin/pytest -q

demo:
	PYTHON=.venv/bin/python bash demo/run_demo.sh

# eval --check will be added once the agent eval exists
verify: test demo

reset-demo:
	.venv/bin/python -m cellwise reset-demo

neo4j-browser:
	@command -v relate >/dev/null 2>&1 || { echo "relate CLI is not installed. Install it with: curl -sSfL https://relatedb.ai/install.sh | bash" >&2; exit 1; }
	@echo "Open https://browser.neo4j.io → connect to bolt://localhost:7687 → No authentication"
	@echo "Ctrl-C to stop"
	relate serve --database data/el-paso --bolt 7687 --http 7474 --read-only=live --auth none
