.PHONY: install test demo verify reset-demo

install:
	[ -d .venv ] || python3 -m venv .venv && .venv/bin/pip install -e .

test:
	.venv/bin/pytest -q

demo:
	PYTHON=.venv/bin/python bash demo/run_demo.sh

verify: test demo

reset-demo:
	.venv/bin/python -m cellwise reset-demo
