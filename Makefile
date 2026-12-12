PY := uv run --quiet python

.PHONY: help setup mock probar gateway probar-gateway reloj horario telegram reglas audit pendientes mise mcp-inspector conexion arbitraje arbitraje-demo arbitraje-probe agente agente-stubs usuarios desconectar demo-aviso inversiones

help: ## Lista los comandos
	@grep -E '^[a-z-]+:.*## ' Makefile | awk -F ':.*## ' '{printf "  %-12s %s\n", $$1, $$2}'

setup: ## Instala las dependencias y crea .env si falta
	uv sync
	@test -f .env || cp .env.example .env

mock: ## Mock de IOL: MCP en http://127.0.0.1:8765/mcp y API REST en http://127.0.0.1:8765/api
	$(PY) -m mcpeers.mock.server --port 8765

mise: ## Prepara el entorno con mise: instala Python y uv, crea el .venv y sincroniza dependencias
	@command -v mise >/dev/null || (echo "Falta mise: brew install mise (o https://mise.jdx.dev/getting-started.html)" && exit 1)
	mise trust --quiet
	mise install
	mise exec -- uv sync
	@echo "\n✅ mise listo. Siguiente: make setup"


mcp-inspector: ## Abre el inspector del MCP
	npx @modelcontextprotocol/inspector
probar: ## Verifica que el mock responde (URL=http://127.0.0.1:8765/mcp para probarlo por HTTP)
	$(PY) -m mcpeers.mock.probe $(URL)

inversiones: ## MCP de inversiones (estrategias y señales del agente) en http://127.0.0.1:8769/mcp
	$(PY) -m mcpeers.inversiones.server --port 8769

gateway: ## IOL Gateway por HTTP en http://127.0.0.1:8766/mcp (PUBLICO=<dominio del túnel> para exponerlo)
	$(PY) -m mcpeers.gateway.server --port 8766 $(if $(PUBLICO),--public-host $(PUBLICO))

probar-gateway: ## Verifica el Gateway: reglas, simulaciones y bloqueos (URL=http://127.0.0.1:8766/mcp para probarlo por HTTP)
	$(PY) -m mcpeers.gateway.cli probar $(URL)

reloj: ## Fija el reloj del demo (HORA=2026-12-14T11:05:00); sin HORA vuelve a la hora real
	$(PY) -m mcpeers.gateway.cli reloj $(HORA)

horario: ## Respeta o ignora el horario de mercado en las reglas (RESPETAR=si|no)
	$(PY) -m mcpeers.gateway.cli horario $(or $(RESPETAR),si)

telegram: ## Vincula tu chat de Telegram para las aprobaciones (necesita TELEGRAM_BOT_TOKEN en .env)
	set -a; [ -f .env ] && . ./.env; set +a; $(PY) -m mcpeers.gateway.cli telegram

demo-aviso: ## Crea un aviso de demo con gráfico (USUARIO=alejo_villores por defecto): llega a Telegram y a revisar_pendientes
	$(PY) -m mcpeers.gateway.cli demo-aviso $(or $(USUARIO),alejo_villores)

usuarios: ## Lista los usuarios del Gateway y si tienen su cuenta de IOL conectada
	$(PY) -m mcpeers.gateway.cli usuarios

desconectar: ## Desconecta a un usuario de IOL (USUARIO=<username>) para que pueda volver a conectar
	$(PY) -m mcpeers.gateway.cli desconectar $(USUARIO)

reglas: ## Muestra los parámetros y las reglas Cedar
	$(PY) -m mcpeers.gateway.cli reglas

audit: ## Verifica la cadena del audit log y muestra las últimas entradas
	$(PY) -m mcpeers.gateway.cli audit

pendientes: ## Lista los pedidos que esperan aprobación
	$(PY) -m mcpeers.gateway.cli pendientes

conexion: ## Prueba la conexión a IOL por MCP y por API (TARGET=mock|mock-http|sandbox|real; sandbox y real solo leen)
	$(PY) -m mcpeers.iol.probe $(TARGET)

arbitraje: ## Escanea oportunidades de arbitraje MEP (TARGET=mock-http|sandbox, ARGS="--execute --once" para operar)
	$(PY) -m mcpeers.arbitrage --target $(or $(TARGET),mock-http) $(ARGS)

arbitraje-demo: ## Corre el PoC de arbitraje MEP contra un mock in-process con descalce ilustrativo
	$(PY) -m mcpeers.arbitrage --demo

arbitraje-probe: ## Diagnóstico de solo lectura del simulador (saldos, comisiones, depth y T0/T1)
	$(PY) -m mcpeers.arbitrage --target $(or $(TARGET),mock) --probe

agente: ## Agente de inversiones: A2A en :8768 y ciclo cada CADA segundos (requiere GATEWAY_AGENT_TOKEN en .env)
	set -a; [ -f .env ] && . ./.env; set +a; $(PY) -m mcpeers.agent --every $(or $(CADA),60)

agente-stubs: ## Gateway y MCP de inversiones de mentira en :8766 y :8769, para probar el agente solo
	$(PY) -m mcpeers.agent.stubs
