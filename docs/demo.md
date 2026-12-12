# Guion del demo (3 minutos)

> ⚠️ **La cuenta de prueba no tiene pesos disponibles** (está toda invertida: quedan unos $950). IOL rechaza cualquier compra por saldo insuficiente, así que el demo se hace con **ventas** de algo que la cuenta ya tiene (MELI). Verificado el 12/12 a las 16:35: IOL valida la venta de 1 MELI, y MELI está por debajo de su media de 10 semanas.

**Antes de subir:** chat nuevo en Claude Desktop con el conector del Gateway conectado, Telegram abierto con @hackaiol_bot en el celular y *"Pausá todo"* para arrancar limpio.

| Tiempo | Qué se dice | Qué se hace |
|---|---|---|
| 0:00–0:20 | "Los agentes de IA ya pueden operar tu cuenta de IOL. El problema: ¿quién les pone los límites? Nosotros construimos el **IOL Gateway**: un MCP que se pone delante de IOL con tus reglas, fuera de la IA." | Diagrama de arquitectura del README |
| 0:20–0:50 | "Le pido una estrategia en mis palabras." | *"Creá una estrategia manual que venda 1 MELI si MELI está por debajo de su media de 10 semanas, tope $30.000 por orden, hasta marzo"* → aparece la **tarjeta**: lo que pedí vs. lo que entendió el agente, y el mandato |
| 0:50–1:10 | "Si el agente entendió otra cosa, lo veo antes de firmar. El botón solo lo puedo apretar yo: Claude no puede firmar por mí." | **Firmar** en la tarjeta → "Estrategia firmada, mandato m-…" |
| 1:10–1:40 | "El agente vigila 24/7. Cuando se cumple, pide la orden… y como es manual, me llega al celular aunque no tenga Claude abierto." | *"Evaluá mis estrategias ahora"* → llega a **Telegram** → **Aprobar** desde el celular → ✅ ejecutada en la cuenta de prueba |
| 1:40–2:05 | "Si la firmo como autónoma, opera sola, pero nunca fuera de lo que firmé." | *"Comprá 1.000 GGAL"* → 🛑 bloqueada por el tope, con el motivo de la regla Cedar |
| 2:05–2:30 | "Y le puedo pedir cómo viene todo." | *"Mostrame cómo vienen GGAL y SPY"* → tarjeta con gráficos armada por el agente y validada por el Gateway |
| 2:30–2:50 | "Todo queda registrado en un log encadenado por hash. Y si algo me asusta, botón de pánico." | *"Verificá el audit log"* y *"Pausá todo"* |
| 2:50–3:00 | "El token de IOL nunca sale del Gateway, las reglas no las puede saltear el modelo y vos aprobás. Eso es lo que necesita IOL para dejar operar a los agentes." | Cierre |

**Si algo falla en vivo:** el video de respaldo está en el drive del equipo. Las preguntas típicas del jurado y sus respuestas: ver `docs/arquitectura.md` y `docs/decisiones.md`.

*No es asesoramiento financiero (Ley 26.831 / CNV).*
