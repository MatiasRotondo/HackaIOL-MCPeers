# MCPeers · IOL Gateway

Proyecto del equipo MCPeers para la **HackaIOL** (ITBA × IOL, 12/12/2026): construir algo con IA sobre el **MCP de IOL**.

**La idea:** el **IOL Gateway**, un servidor MCP que se pone delante de IOL y de nuestro **agente de inversiones** (corre 24/7 y ejecuta estrategias). Ninguna orden llega a la cuenta sin pasar por las **policies** de la persona (escritas en Cedar) y, cuando hace falta, sin su **aprobación**, que el modelo no puede dar por ella. El cliente del demo es **Claude Desktop**, que habla solo con el Gateway.

## Arquitectura

```mermaid
flowchart LR
    U["Persona"] --> C["Claude Desktop<br/>(cliente MCP)"]
    C -- "MCP" --> G["IOL Gateway<br/>policies Cedar · aprobaciones · audit log"]
    G -- "A2A" --> A["Agente de inversiones<br/>24/7"]
    A -- "MCP: datos y órdenes" --> G
    A -- "MCP" --> S["MCP de inversiones<br/>estrategias · análisis"]
    G -- "MCP + OAuth" --> IOL["MCP de IOL<br/>(o el mock)"]
```

- **Claude Desktop** habla únicamente con el Gateway.
- **El Gateway** es la única puerta a IOL: evalúa cada llamada (*allow*, *ask* o *deny*) y guarda el token.
- **El agente** está detrás del Gateway: no tiene acceso directo a IOL.

Detalle en [`docs/arquitectura.md`](docs/arquitectura.md).

## Cómo arrancar

```bash
uv sync                 # instala todo
cp .env.example .env    # y completá ANTHROPIC_API_KEY
make mock               # el mock del MCP de IOL en http://127.0.0.1:8765/mcp
```

## Qué hay en el repo

| Carpeta | Qué es |
|---|---|
| `mcpeers/mock/` | Mock de IOL: el MCP (tools core) y la API REST (`/api`) sobre la misma cuenta sintética, para desarrollar sin plata real ni mercado |
| `mcpeers/iol/` | Conexión a IOL: cliente MCP (`client.py`, OAuth para el real) y cliente de la API REST (`api.py`), con el guard aplicado a las operaciones |
| `mcpeers/guard/` | Guard de Claude Code: bloquea las tools operativas contra la cuenta real |
| `docs/` | Arquitectura y decisiones |
| `AGENTS.md` / `CLAUDE.md` | Contexto y reglas para los agentes de código del equipo |

## Reglas

- En el demo, **toda operación va contra el mock**. El sábado no hay mercado.
- Nunca se commitean tokens, `.env`, montos o tenencias reales.
- El producto informa, simula y explica; no recomienda. *No es asesoramiento financiero (Ley 26.831 / CNV).*
