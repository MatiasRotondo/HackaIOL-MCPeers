PY := uv run --quiet python

.PHONY: help setup mock probar conexion

help: ## Lista los comandos
	@grep -E '^[a-z-]+:.*## ' Makefile | awk -F ':.*## ' '{printf "  %-12s %s\n", $$1, $$2}'

setup: ## Instala las dependencias y crea .env si falta
	uv sync
	@test -f .env || cp .env.example .env

mock: ## Mock de IOL: MCP en http://127.0.0.1:8765/mcp y API REST en http://127.0.0.1:8765/api
	$(PY) -m mcpeers.mock.server --port 8765

probar: ## Verifica que el mock responde (URL=http://127.0.0.1:8765/mcp para probarlo por HTTP)
	$(PY) -m mcpeers.mock.probe $(URL)

conexion: ## Prueba la conexión a IOL por MCP y por API (TARGET=mock|mock-http|sandbox|real; sandbox y real solo leen)
	$(PY) -m mcpeers.iol.probe $(TARGET)
