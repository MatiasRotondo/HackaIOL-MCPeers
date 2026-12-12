# MCPeers · IOL Gateway

Proyecto del equipo **MCPeers** para la **HackaIOL** (ITBA × IOL, 12/12/2026).

**Los agentes de IA ya pueden operar tu cuenta de inversiones. El IOL Gateway les pone tus límites.**

Es un servidor MCP que se pone entre cualquier asistente de IA (Claude, Cursor, un agente propio) y tu cuenta de IOL. El asistente le habla como si fuera el MCP de IOL, y el Gateway decide qué llega a la cuenta:

- **Tus reglas, fuera de la IA.** Topes por orden y por día, activos permitidos y freno a los loops, escritos en [Cedar](https://www.cedarpolicy.com/). El modelo no los puede saltear, y ante cualquier error la respuesta es *deny*.
- **Vos aprobás, no la IA.** El asistente prepara la orden y te aparece una tarjeta con **Aprobar / Rechazar** en el chat, y el mismo pedido por Telegram. El modelo no puede apretar esos botones.
- **Estrategias con mandato firmado.** Le pedís una estrategia en tus palabras a un agente que corre 24/7, ves lo que pediste vs. lo que entendió y la firmás. Si es **autónoma**, opera sola dentro del mandato; si es **manual**, cada orden te pide OK.
- **Tu acceso a IOL no sale del Gateway.** Te conectás con el login oficial de IOL y el asistente nunca ve tu token.
- **Todo queda registrado** en un audit log encadenado por hash.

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

| Pieza | Qué hace | Código |
|---|---|---|
| **IOL Gateway** | Servidor MCP con OAuth en los dos sentidos: evalúa cada llamada con las reglas Cedar, pide tu aprobación, guarda los mandatos y el audit log, y dibuja las tarjetas (A2UI como MCP App) | [`mcpeers/gateway/`](mcpeers/gateway/) |
| **Agente de inversiones** | Interpreta tus pedidos de estrategia con Claude Sonnet 5.5, evalúa los mandatos firmados y arma vistas con gráficos. Habla A2A con el Gateway y no tiene acceso directo a IOL | [`mcpeers/agent/`](mcpeers/agent/) |
| **MCP de inversiones** | Schema de estrategias, señales (medias móviles, variaciones, brecha del dólar implícito) y cálculo de las órdenes | [`mcpeers/inversiones/`](mcpeers/inversiones/) |
| **Deploy** | AWS (EC2, Docker Compose, Caddy, Terraform). El agente y el MCP de inversiones no están expuestos a internet | [`deploy/`](deploy/), [`infra/`](infra/) |

También hay un bot de trading para la competencia del simulador, con su dashboard en Grafana ([`trading/`](trading/)), y una PoC de arbitraje del dólar MEP ([`mcpeers/arbitrage/`](mcpeers/arbitrage/)).

## Cómo usarlo

El Gateway está desplegado en **`https://mcpeers.summifai.net/mcp`**. No hace falta instalar nada.

> ⚠️ Usá la **cuenta de prueba de IOL**: opera con plata ficticia solo a través del MCP y la API. En la web o la app de IOL, la plata es real.

1. En Claude Desktop o claude.ai: **Settings → Connectors → Add custom connector**, con la URL de arriba.
2. Tocá **Connect**: elegí un usuario para el Gateway y entrá a IOL con la cuenta de prueba, en modo de acceso **Automático**.
3. En un chat nuevo, activá el conector. La primera vez, Claude pide permiso por cada tool: elegí **Always allow**. Ninguna tool ejecuta una orden sin tu botón.

En Claude Code: `claude mcp add --transport http iol-gateway https://mcpeers.summifai.net/mcp` y después `/mcp` → **Authenticate**.

### Qué pedirle

| Pedido | Qué pasa |
|---|---|
| *"¿Cuánto saldo tengo?"* | Lectura: pasa directo |
| *"Vendé 1 MELI"* | Tarjeta con la orden, validada por IOL, y **Aprobar / Rechazar**. Al aprobar llega el comprobante de IOL |
| *"Comprá 1.000 GGAL"* | 🛑 Bloqueada por tus topes, con el motivo |
| *"Creá una estrategia manual que venda 1 MELI si está por debajo de su media de 10 semanas, tope $30.000 por orden"* | Tarjeta con lo que pediste vs. lo que entendió el agente, para **firmar** o rechazar |
| *"Evaluá mis estrategias ahora"* | Si se cumple, la orden te llega por Telegram y a la tarjeta |
| *"Mostrame cómo vienen MELI y GGAL"* | Vista con gráficos que arma el agente |
| *"Pausá todo"* / *"Verificá el audit log"* | Botón de pánico y log íntegro |

> La cuenta de prueba quedó sin pesos disponibles, así que IOL rechaza las compras por saldo: para ver una orden completa, usá una venta.

## Correrlo en local

Corre todo contra un mock de IOL, sin cuenta ni plata real. Hace falta Git, `make`, [uv](https://docs.astral.sh/uv/) y una clave de la API de Anthropic (solo para el agente).

```bash
git clone https://github.com/MatiasRotondo/HackaIOL-MCPeers.git
cd HackaIOL-MCPeers
make setup                 # dependencias en .venv/ y .env desde .env.example
```

En `.env`, completá `ANTHROPIC_API_KEY` y poné un texto largo cualquiera en `GATEWAY_AGENT_TOKEN`. Después, cada uno en su terminal:

```bash
make inversiones           # MCP de inversiones en :8769
make gateway               # IOL Gateway en http://127.0.0.1:8766/mcp
make agente                # agente de inversiones (A2A en :8768)
```

Para verificarlo, corré `make probar-gateway` y `uv run python -m pytest -q tests`. Para conectarlo a Claude Code: `claude mcp add --transport http iol-gateway-local http://127.0.0.1:8766/mcp`.

## Más

| Documento | Qué tiene |
|---|---|
| [`docs/arquitectura.md`](docs/arquitectura.md) | Las piezas y el flujo de una orden |
| [`docs/probar.md`](docs/probar.md) | Guía de prueba paso a paso y limitaciones conocidas |
| [`docs/demo.md`](docs/demo.md) | Guion del demo de 3 minutos |
| [`docs/desarrollo.md`](docs/desarrollo.md) | Desarrollo en local, las reglas, Telegram, varios usuarios, el bot de trading y el arbitraje |
| [`docs/deploy.md`](docs/deploy.md) | Deploy en AWS, bot de trading y dashboard |
| [`docs/contrato-agente.md`](docs/contrato-agente.md) | Qué se dicen el Gateway, el agente y el MCP de inversiones |
| [`docs/decisiones.md`](docs/decisiones.md) | Decisiones de diseño |

*El Gateway informa, simula y ejecuta lo que vos aprobás; no recomienda inversiones. No es asesoramiento financiero (Ley 26.831 / CNV).*
