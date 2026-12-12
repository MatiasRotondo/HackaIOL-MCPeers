PY := uv run --quiet python

.PHONY: help setup worker mock mise mcp-inspector

help: ## Lista los comandos
	@grep -E '^[a-z-]+:.*## ' Makefile | awk -F ':.*## ' '{printf "  %-12s %s\n", $$1, $$2}'

setup: ## Instala las dependencias y crea .env si falta
	uv sync
	@test -f .env || cp .env.example .env

mock: ## Mock del MCP de IOL por HTTP en http://127.0.0.1:8765/mcp
	$(PY) -m mcpeers.mock.server --port 8765

worker: ## Worker: escucha eventos SSE de WORKER_EVENTS_URL, los guarda en SQLite y los despacha
	$(PY) -m mcpeers.worker

mise: ## Prepara el entorno con mise: instala Python y uv, crea el .venv y sincroniza dependencias
	@command -v mise >/dev/null || (echo "Falta mise: brew install mise (o https://mise.jdx.dev/getting-started.html)" && exit 1)
	mise trust --quiet
	mise install
	mise exec -- uv sync
	@echo "\n✅ mise listo. Siguiente: make setup"


mcp-inspector: ## Abre el inspector del MCP
	npx @modelcontextprotocol/inspector