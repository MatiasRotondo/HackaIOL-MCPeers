PY := uv run --quiet python

.PHONY: help setup mock probar

help: ## Lista los comandos
	@grep -E '^[a-z-]+:.*## ' Makefile | awk -F ':.*## ' '{printf "  %-12s %s\n", $$1, $$2}'

setup: ## Instala las dependencias y crea .env si falta
	uv sync
	@test -f .env || cp .env.example .env

mock: ## Mock del MCP de IOL por HTTP en http://127.0.0.1:8765/mcp
	$(PY) -m mcpeers.mock.server --port 8765

probar: ## Verifica que el mock responde (URL=http://127.0.0.1:8765/mcp para probarlo por HTTP)
	$(PY) -m mcpeers.mock.probe $(URL)
