PY := .venv/bin/python

.PHONY: check test-fast test-full full redline static drills gate health doctor clean

check: static test-fast

static:
	$(PY) scripts/project_static_checks.py --sha HEAD

test-fast:
	$(PY) -m pytest -q tests

test-full: test-fast

redline:
	$(PY) -m pytest -q tests -m redline

full: test-full drills

drills:
	$(PY) scripts/run_drills.py

gate:
	$(PY) devkit/gate.py verify HEAD

health:
	$(PY) devkit/health.py --root . --no-route

doctor:
	.venv/bin/devgovern --root . doctor
