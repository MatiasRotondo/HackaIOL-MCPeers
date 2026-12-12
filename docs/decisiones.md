# Decisiones

| # | Decisión | Por qué |
|---|---|---|
| 1 | **Python 3.11 + uv**, SDK oficial de MCP (`mcp` 2.3) y SDK de Anthropic | Es lo que el equipo maneja y el SDK de MCP trae MCP Apps y elicitation |
| 2 | **Todo se desarrolla y se demuestra contra un mock** de IOL con las tools core | El sábado no hay mercado y las cuentas son de plata real |
| 3 | **Guard en Claude Code** que bloquea las tools operativas contra la cuenta real (salvo `IOL_LIVE=1` + confirmación humana) y `accept_ddjj` siempre | Que ningún agente del equipo opere por error mientras desarrollamos |
| 4 | **El Gateway es la única puerta** a IOL y a la persona; el agente queda detrás | Las reglas viven fuera del LLM y no se pueden saltear |
| 5 | **Policies en Cedar**, fail-closed | Deterministas, legibles y con el motivo de cada decisión |
| 6 | **El agente usa Claude Sonnet 5.5** | Buen balance entre costo y capacidad para interpretar pedidos y usar tools |
| 7 | **El "ask" se modela en Cedar** con reglas `forbid` marcadas `@nivel("ask")` que dejan de aplicar cuando `context.aprobada` es verdadero | Cedar solo decide allow o deny; así las tres respuestas salen de un solo archivo de reglas |
| 8 | **La aprobación es por elicitation**, con *input required* (MCP 2026-07-28) y respaldo clásico | Es un formulario que muestra el cliente y responde la persona: el modelo no lo puede contestar |
| 9 | **Worker de eventos en `mcpeers/worker/`**, sin framework: un hilo escucha una URL SSE y guarda en SQLite (tabla `events`); otro hilo toma los `pending` y los pasa a un handler | Desacopla la recepción del procesamiento: un evento guardado no se pierde si el handler falla o el proceso se reinicia. Monorepo: el resto de los componentes viven en este mismo repo y se conectan desde el handler (MCP o A2A, a definir) |
| 10 | **El Gateway usa el MCP de IOL y también la API REST**, con un mock propio de la API en `/api` | IOL no publica sandbox para la API nueva (`api-sandbox.invertironline.com` ya no resuelve DNS) y el sábado no hay mercado. Las respuestas del mock son [SUPUESTO]: la colección de Postman no trae ejemplos |
| 11 | **Target `sandbox` para el simulador de la competencia**, y el tipo de entorno lo decide el host de la URL y no la etiqueta | En el sandbox se opera sin aprobación porque es plata ficticia [SUPUESTO: confirmarlo con la organización]. Con la etiqueta sola, `mock-http` apuntando a la API real dejaba pasar órdenes reales |
| 12 | **OAuth en dos tramos:** el Gateway es servidor OAuth para Claude Desktop y cliente OAuth de IOL. Al conectar el conector, Desktop pasa por el login de IOL; el Gateway guarda el token de IOL cifrado (`GATEWAY_SECRET_KEY`) y le da a Desktop un token propio | Es el flujo estándar de MCP, Claude nunca ve el token de IOL (la spec prohíbe el *token passthrough*) y reemplaza el token en la ruta. Verificado con IOL: registro dinámico con redirect público, PKCE S256 y refresh token |
| 13 | **Con la cuenta de IOL, toda operación pide aprobación** (además de las reglas Cedar) y operar exige `IOL_LIVE=1`. El Gateway nunca manda a operar en la web o la app de IOL | La cuenta de prueba opera con plata ficticia solo por el MCP y la API; en la web de IOL la plata es real |
