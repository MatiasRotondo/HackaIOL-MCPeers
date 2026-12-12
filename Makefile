PY := uv run --quiet python

.PHONY: help setup mock probar gateway probar-gateway reloj reglas audit pendientes

help: ## Lista los comandos
	@grep -E '^[a-z-]+:.*## ' Makefile | awk -F ':.*## ' '{printf "  %-12s %s\n", $$1, $$2}'

setup: ## Instala las dependencias y crea .env si falta
	uv sync
	@test -f .env || cp .env.example .env

mock: ## Mock del MCP de IOL por HTTP en http://127.0.0.1:8765/mcp
	$(PY) -m mcpeers.mock.server --port 8765

probar: ## Verifica que el mock responde (URL=http://127.0.0.1:8765/mcp para probarlo por HTTP)
	$(PY) -m mcpeers.mock.probe $(URL)

gateway: ## IOL Gateway por HTTP en http://127.0.0.1:8766/mcp (PUBLICO=<dominio del túnel> para exponerlo)
	$(PY) -m mcpeers.gateway.server --port 8766 $(if $(PUBLICO),--public-host $(PUBLICO))

probar-gateway: ## Verifica el Gateway: reglas, simulaciones y bloqueos (URL=http://127.0.0.1:8766/mcp para probarlo por HTTP)
	$(PY) -m mcpeers.gateway.cli probar $(URL)

reloj: ## Fija el reloj del demo (HORA=2026-12-14T11:05:00); sin HORA vuelve a la hora real
	$(PY) -m mcpeers.gateway.cli reloj $(HORA)

reglas: ## Muestra los parámetros y las reglas Cedar
	$(PY) -m mcpeers.gateway.cli reglas

audit: ## Verifica la cadena del audit log y muestra las últimas entradas
	$(PY) -m mcpeers.gateway.cli audit

pendientes: ## Lista los pedidos que esperan aprobación
	$(PY) -m mcpeers.gateway.cli pendientes
