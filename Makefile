PYTHON ?= .venv/bin/python

.PHONY: thesis-tables
thesis-tables:
	PYTHONPATH=src $(PYTHON) -m cv_analyzer.research.thesis_tables src/cv_analyzer/research/configs/thesis-tables-cvds-v2.yaml
