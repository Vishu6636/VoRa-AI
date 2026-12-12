.PHONY: dev test lint eval hw-eval migrate

PYTHON ?= apps/api/.venv/bin/python
ifeq ($(OS),Windows_NT)
	PYTHON := apps/api/.venv/Scripts/python.exe
endif

dev:
	@echo "Start API: cd apps/api && uvicorn app.main:app --reload --port 8000"
	@echo "Start Web: cd apps/web && npm run dev"

test:
	cd apps/api && $(if $(wildcard apps/api/.venv/Scripts/pytest.exe),.venv/Scripts/pytest.exe,pytest) -q
	cd apps/web && npm test

lint:
	cd apps/api && $(if $(wildcard apps/api/.venv/Scripts/ruff.exe),.venv/Scripts/ruff.exe,ruff) check app tests scripts
	cd apps/api && $(if $(wildcard apps/api/.venv/Scripts/mypy.exe),.venv/Scripts/mypy.exe,mypy) app
	cd apps/web && npm run lint && npx tsc --noEmit

eval:
	cd apps/api && python scripts/calibrate.py

hw-eval:
	cd apps/api && python -m pytest tests/hw -q

migrate:
	cd apps/api && alembic upgrade head
