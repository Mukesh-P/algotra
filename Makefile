# Algotra — local dev orchestration
# Requires: python3 (3.11+), node, npm, and GNU make.

BACKEND_DIR  := backend
FRONTEND_DIR := frontend
VENV         := $(BACKEND_DIR)/.venv
PIP          := $(VENV)/bin/pip

.DEFAULT_GOAL := help

.PHONY: help
help:
	@echo "Algotra — available commands:"
	@echo "  make setup      Install backend (venv) + frontend (npm) deps"
	@echo "  make dev        Run backend (:8000) and frontend (:5173) together"
	@echo "  make backend    Run only the FastAPI backend"
	@echo "  make frontend   Run only the Vite frontend"
	@echo "  make clean      Remove venv, node_modules, and the local database"

# ── Setup ────────────────────────────────────────────────────────────
.PHONY: setup
setup: $(VENV) $(FRONTEND_DIR)/node_modules
	@echo "Setup complete. Next:  cp .env.example .env  &&  make dev"

$(VENV):
	cd $(BACKEND_DIR) && python3 -m venv .venv
	$(PIP) install -U pip
	$(PIP) install -r $(BACKEND_DIR)/requirements.txt
	-$(PIP) install -r $(BACKEND_DIR)/requirements-broker.txt || \
		echo "WARN: broker SDK failed to install — live login disabled, everything else works."

$(FRONTEND_DIR)/node_modules:
	cd $(FRONTEND_DIR) && npm install

# ── Run ──────────────────────────────────────────────────────────────
.PHONY: dev
dev: setup
	@echo "Backend  → http://localhost:8000  (docs: /docs)"
	@echo "Frontend → http://localhost:5173"
	@trap 'kill 0' INT TERM EXIT; \
		(cd $(BACKEND_DIR) && .venv/bin/uvicorn app.main:app --reload --port 8000) & \
		(cd $(FRONTEND_DIR) && npm run dev) & \
		wait

.PHONY: backend
backend: $(VENV)
	cd $(BACKEND_DIR) && .venv/bin/uvicorn app.main:app --reload --port 8000

.PHONY: frontend
frontend: $(FRONTEND_DIR)/node_modules
	cd $(FRONTEND_DIR) && npm run dev

# ── Clean ────────────────────────────────────────────────────────────
.PHONY: clean
clean:
	rm -rf $(VENV) $(FRONTEND_DIR)/node_modules $(BACKEND_DIR)/algotra.db
