# Arquitectura

## Piezas

| Pieza | Qué hace | Estado |
|---|---|---|
| **Claude Desktop** | El cliente del demo. Habla **solo** con el Gateway, cargado como conector remoto (URL HTTPS por túnel). Muestra las tarjetas del Gateway (MCP Apps) | Cliente existente |
| **IOL Gateway** | Servidor MCP. La única puerta a IOL y a la persona: evalúa cada llamada con policies Cedar (*allow*, *ask*, *deny*), pide aprobaciones que el modelo no puede responder, guarda el token de IOL y registra todo en un audit log | ✅ `mcpeers/gateway/` (falta: panel en Claude Desktop y conexión real con OAuth) |
| **Agente de inversiones** | Corre 24/7. Evalúa las estrategias firmadas y, cuando una se cumple, le pide la orden al Gateway. Usa Claude Sonnet 5.5 para interpretar pedidos. Atiende a todos los usuarios; lee los datos de cada mandato con la cuenta de su dueño | ✅ `mcpeers/agent/` (A2A en :8768) |
| **MCP de inversiones** | Propio del agente: estrategias y análisis. No tiene acceso a IOL | ✅ `mcpeers/inversiones/` |
| **Mock de IOL** | Las tools core del MCP y los endpoints principales de la API REST (`/api`) sobre la misma cuenta sintética, para desarrollar y demostrar sin mercado ni plata real | ✅ `mcpeers/mock/` |
| **Conexión a IOL** | Clientes que usa el Gateway: MCP (`IOLClient`, OAuth contra `mcp.invertironline.com`) y API REST (`IOLApi`, token con refresh contra `api.iolinversiones.com`). `IOL_TARGET` elige mock, sandbox o real, pero el tipo efectivo lo decide el host de la URL (cualquier host no local ni anotado como sandbox es real). Las operaciones contra la cuenta real pasan por la policy del guard | ✅ `mcpeers/iol/` |
| **Guard** | Hook de Claude Code que bloquea las tools operativas contra la cuenta real | ✅ `mcpeers/guard/` |

## Una orden, de punta a punta

```mermaid
sequenceDiagram
    actor U as Persona
    participant C as Claude Desktop
    participant G as IOL Gateway
    participant A as Agente
    participant I as MCP de IOL (mock)

    Note over A: lunes 11:05: una estrategia firmada se cumple
    A->>G: place_order 2 SPY (con su estrategia)
    G->>I: validate_order
    I-->>G: monto y costos
    G->>G: Cedar → ask (supera el tope sin aprobación)
    U->>C: "¿Tengo algo pendiente?"
    C->>G: revisar pendientes
    G-->>U: aprobación (el modelo no la puede responder)
    U->>G: Aprobar
    G->>I: place_order
    I-->>G: ejecutada (simulada)
    G->>G: audit log
    G-->>C: ✅ ejecutada
```

## Seguridad

- **Cada persona, su usuario:** el Gateway guarda un token de IOL por `username` y separa firmas, mandatos, pedidos y audit por usuario; nadie ve ni opera lo de otra persona.
- **El Gateway es la única puerta:** ni Claude ni el agente tienen el token de IOL.
- **Fail-closed:** si algo falla al evaluar una regla, la respuesta es *deny*.
- **El host manda:** los clientes de IOL tratan como real cualquier URL que no sea local ni esté en `IOL_SANDBOX_HOSTS`, aunque `IOL_TARGET` diga otra cosa.
- **La aprobación la da la persona:** con un mecanismo que el modelo no puede usar por ella (elicitation o botones de la tarjeta con un código de un uso).
- **En el demo, todas las órdenes van al mock.**
