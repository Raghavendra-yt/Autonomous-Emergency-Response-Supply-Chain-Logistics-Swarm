.PHONY: dev test lint build docker

PYTHON ?= python
ifeq ($(OS),Windows_NT)
  ifneq ("$(wildcard .venv/Scripts/python.exe)","")
    PYTHON := .venv/Scripts/python.exe
  endif
  ifneq ("$(wildcard .venv/Scripts/ruff.exe)","")
    RUFF := .venv/Scripts/ruff.exe
  else
    RUFF := ruff
  endif
else
  ifneq ("$(wildcard .venv/bin/python)","")
    PYTHON := .venv/bin/python
  endif
  ifneq ("$(wildcard .venv/bin/ruff)","")
    RUFF := .venv/bin/ruff
  else
    RUFF := ruff
  endif
endif

dev:
	$(PYTHON) -m uvicorn backend.main:app --reload --port 8000

test:
	$(PYTHON) -m pytest -q --cov=backend --cov-report=term-missing --cov-fail-under=80
	cd frontend && npm test

lint:
	$(RUFF) check .
	$(PYTHON) scripts/check_no_secrets.py
	cd frontend && npm run format:check

build:
	cd frontend && npm ci --no-audit --no-fund && npm run build

docker:
	docker build -t aegisswarm:latest .
