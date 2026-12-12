# MCPeers · IOL Gateway

Proyecto del equipo **MCPeers** para la **HackaIOL** (ITBA × IOL, 12/12/2026).

**Los agentes de IA ya pueden operar tu cuenta de inversiones. El IOL Gateway les pone tus límites.**

Es un servidor MCP que se pone entre cualquier asistente de IA y tu cuenta de IOL. Cada llamada pasa por tus reglas, escritas en Cedar, antes de llegar a IOL. Las órdenes las aprobás vos con un botón en el chat o por Telegram: el modelo no puede hacerlo por vos. Un agente propio corre 24/7 y ejecuta las estrategias que le firmaste. Todo queda en un audit log encadenado por hash.

## Arquitectura

```mermaid
flowchart LR
    U["Vos"] --> C["Claude Desktop<br/>(o cualquier cliente MCP)"]
    C -- "MCP + OAuth" --> G["IOL Gateway<br/>reglas Cedar · mandatos<br/>aprobaciones · audit log"]
    G -- "MCP + OAuth<br/>(token de IOL)" --> I["MCP de IOL"]
    G <-- "A2A / MCP<br/>red interna" --> A["Agente de inversiones<br/>24/7 · Claude Sonnet 5.5"]
    A -- "MCP" --> S["MCP de inversiones<br/>estrategias · señales"]
    G -- "aprobaciones" --> T["Telegram"]
    U -. "Aprobar / Rechazar" .-> T
```

## Cómo usarlo

El Gateway está desplegado en:

```
https://mcpeers.summifai.net/mcp
```

> ⚠️ Usá la **cuenta de prueba de IOL**: opera con plata ficticia solo a través del MCP y la API. En la web o la app de IOL, la plata es real.

### Claude Desktop o claude.ai

1. **Settings → Connectors → Add custom connector**, con la URL de arriba.
2. Tocá **Connect**: elegí un usuario para el Gateway y entrá a IOL con la cuenta de prueba, en modo de acceso **Automático**.
3. En un chat nuevo, activá el conector. La primera vez, Claude pide permiso por cada tool: elegí **Always allow**. Ninguna tool ejecuta una orden sin tu botón.

### Otros clientes

Cualquier cliente con servidores MCP remotos (Streamable HTTP) y OAuth. Se agrega la URL y el cliente abre el login solo.

| Cliente | Cómo |
|---|---|
| Claude Code | `claude mcp add --transport http iol-gateway https://mcpeers.summifai.net/mcp`, y después `/mcp` → **Authenticate** |
| Cursor | En `~/.cursor/mcp.json`: `{"mcpServers": {"iol-gateway": {"url": "https://mcpeers.summifai.net/mcp"}}}` |
| VS Code | En `.vscode/mcp.json`: `{"servers": {"iol-gateway": {"type": "http", "url": "https://mcpeers.summifai.net/mcp"}}}` |

### Qué pedirle

| Pedido | Qué pasa |
|---|---|
| *"¿Cuánto saldo tengo?"* | Lectura: pasa directo |
| *"Vendé 1 MELI"* | Tarjeta con la orden, validada por IOL, y **Aprobar / Rechazar**. Al aprobar llega el comprobante de IOL |
| *"Comprá 1.000 GGAL"* | 🛑 Bloqueada por tus topes, con el motivo |
| *"Creá una estrategia manual que venda 1 MELI si está por debajo de su media de 10 semanas, tope $30.000 por orden"* | Tarjeta con lo que pediste vs. lo que entendió el agente, para **firmar** o rechazar |
| *"Evaluá mis estrategias ahora"* | Si se cumple, la orden te llega por Telegram y a la tarjeta |
| *"Mostrame cómo vienen MELI y GGAL"* | Vista con gráficos que arma el agente |
| *"Borrá la estrategia de MELI"* | La borra (`borrar_estrategia`, o el botón **Borrar** de la tarjeta): el agente ya no puede operar con ese mandato |
| *"Pausá todo"* / *"Verificá el audit log"* | Botón de pánico y log íntegro |

> La cuenta de prueba quedó sin pesos disponibles, así que IOL rechaza las compras por saldo: para ver una orden completa, usá una venta.

Más detalle en [`docs/`](docs/).

*El Gateway informa, simula y ejecuta lo que vos aprobás; no recomienda inversiones. No es asesoramiento financiero (Ley 26.831 / CNV).*
