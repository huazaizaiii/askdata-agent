PYTHON ?= python3.12
export PYTHONPATH := src
.PHONY: setup start ask test eval verify
setup:
	$(PYTHON) -m venv .venv
	.venv/bin/python -m pip install -r requirements-dev.txt
start:
	.venv/bin/python -m askdata
ask:
	.venv/bin/python -m askdata "$(Q)"
test:
	.venv/bin/python -m pytest -q tests
eval:
	.venv/bin/python -m pytest -q evals
verify: test eval
