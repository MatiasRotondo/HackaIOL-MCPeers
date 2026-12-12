# MCPeers · IOL Gateway

Proyecto del equipo **MCPeers** para la **HackaIOL** (ITBA × IOL, 12/12/2026): construir algo con IA sobre el **MCP de IOL**.

## Qué es

El **IOL Gateway** es un servidor MCP que se pone delante de IOL y de nuestro **agente de inversiones** (corre 24/7 y ejecuta estrategias):

- Ninguna orden llega a la cuenta sin pasar por las **policies** de la persona, escritas en Cedar.
- Cuando una regla lo pide, la orden espera la **aprobación de la persona**, que el modelo de IA no puede dar por ella.
- Cada decisión queda registrada en un **audit log**.

El cliente del demo es **Claude Desktop**, que habla solo con el Gateway.

```mermaid
flowchart LR
    U["Persona"] --> C["Claude Desktop<br/>(cliente MCP)"]
    C -- "MCP" --> G["IOL Gateway<br/>policies Cedar · aprobaciones · audit log"]
    G -- "A2A" --> A["Agente de inversiones<br/>24/7"]
    A -- "MCP: datos y órdenes" --> G
    A -- "MCP" --> S["MCP de inversiones<br/>estrategias · análisis"]
    G -- "MCP + OAuth" --> IOL["MCP de IOL<br/>(o el mock)"]
```

Más detalle en [`docs/arquitectura.md`](docs/arquitectura.md).

## Requisitos

| Qué | Versión | Para qué |
|---|---|---|
| [Git](https://git-scm.com/) | cualquiera | Clonar el repo |
| [uv](https://docs.astral.sh/uv/) | 0.8 o más | Instala Python 3.11 y las dependencias solo |
| `make` | cualquiera | Atajos de los comandos (en Windows, desde WSL) |
| Clave de la API de Anthropic | — | Solo para el agente de inversiones (usa Claude Sonnet 5.5) |

Si no tenés uv:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

## Cómo levantarlo

**1. Clonar e instalar**

```bash
git clone https://github.com/MatiasRotondo/HackaIOL-MCPeers.git
cd HackaIOL-MCPeers
make setup
```

`make setup` instala Python 3.11 y todas las dependencias en `.venv/`, y crea el archivo `.env` a partir de `.env.example`.

**2. Configurar el `.env`**

Abrí `.env` y completá `ANTHROPIC_API_KEY`. El resto ya viene listo para el demo: `IOL_TARGET=mock` hace que todo vaya contra el mock, sin plata real.

**3. Levantar el mock del MCP de IOL**

```bash
make mock
```

Queda escuchando en `http://127.0.0.1:8765/mcp`. Tiene las tools core de IOL con datos sintéticos, porque el sábado no hay mercado y las cuentas reales son de plata real.

**4. Verificar que anda**

En otra terminal:

```bash
make probar URL=http://127.0.0.1:8765/mcp
```

Tiene que mostrar las 8 tools, el saldo de la cuenta simulada, una cotización y una orden validada, cada línea con ✅. Sin `URL`, `make probar` levanta el mock en el mismo proceso y no hace falta el paso 3.

## Comandos

| Comando | Qué hace |
|---|---|
| `make help` | Lista los comandos |
| `make setup` | Instala todo y crea `.env` |
| `make mock` | Levanta el mock del MCP de IOL en el puerto 8765 |
| `make probar [URL=…]` | Verifica que el mock responde |

## Qué hay en el repo

| Carpeta o archivo | Qué es |
|---|---|
| `mcpeers/mock/` | Mock del MCP de IOL: saldo, cartera, cotización, historial, validar y colocar órdenes (simuladas) |
| `mcpeers/guard/` | Guard para Claude Code: bloquea las órdenes contra la cuenta real mientras desarrollamos |
| `docs/` | Arquitectura y decisiones |
| `.mcp.json` | Servidores MCP para Claude Code: el mock (`iol-mock`) y el real (`iol`, en *Solo lectura*) |
| `AGENTS.md` / `CLAUDE.md` | Contexto y reglas para los agentes de código del equipo |

## Problemas comunes

| Problema | Solución |
|---|---|
| `uv: command not found` | Instalá uv con el comando de arriba y abrí una terminal nueva |
| `address already in use` al correr `make mock` | Ya hay algo en el puerto 8765: cerralo o corré `uv run python -m mcpeers.mock.server --port 8770` |
| `make probar` falla con `URL=…` | Revisá que `make mock` siga corriendo en otra terminal |

## Seguridad

- En el demo, **toda operación va contra el mock**.
- Nunca se commitean tokens, `.env`, montos ni tenencias reales.
- El producto informa, simula y explica; no recomienda. *No es asesoramiento financiero (Ley 26.831 / CNV).*
