PYTHON ?= $(if $(wildcard .venv/bin/python),.venv/bin/python,python3)
export PHASE

.PHONY: check handoff
check:
	@$(PYTHON) scripts/check.py

handoff:
	@$(PYTHON) scripts/build_review_bundle.py $(foreach file,$(SAMPLES),--sample "$(file)")
