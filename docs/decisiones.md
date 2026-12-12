# Decisiones

| # | Decisión | Por qué |
|---|---|---|
| 1 | **Python 3.11 + uv**, SDK oficial de MCP (`mcp` 2.3) y SDK de Anthropic | Es lo que el equipo maneja y el SDK de MCP trae MCP Apps y elicitation |
| 2 | **Todo se desarrolla y se demuestra contra un mock** de IOL con las tools core | El sábado no hay mercado y las cuentas son de plata real |
| 3 | **Guard en Claude Code** que bloquea las tools operativas contra la cuenta real (salvo `IOL_LIVE=1` + confirmación humana) y `accept_ddjj` siempre | Que ningún agente del equipo opere por error mientras desarrollamos |
| 4 | **El Gateway es la única puerta** a IOL y a la persona; el agente queda detrás | Las reglas viven fuera del LLM y no se pueden saltear |
| 5 | **Policies en Cedar**, fail-closed | Deterministas, legibles y con el motivo de cada decisión |
| 6 | **El agente usa Claude Sonnet 5.5** | Buen balance entre costo y capacidad para interpretar pedidos y usar tools |
| 7 | **Worker de eventos en `mcpeers/worker/`**, sin framework: un hilo escucha una URL SSE y guarda en SQLite (tabla `events`); otro hilo toma los `pending` y los pasa a un handler | Desacopla la recepción del procesamiento: un evento guardado no se pierde si el handler falla o el proceso se reinicia. Monorepo: el resto de los componentes viven en este mismo repo y se conectan desde el handler (MCP o A2A, a definir) |
