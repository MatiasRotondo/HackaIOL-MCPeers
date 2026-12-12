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

Queda escuchando en `http://127.0.0.1:8765/mcp` (MCP) y en `http://127.0.0.1:8765/api` (API REST). Los dos usan la misma cuenta simulada, con datos sintéticos, porque el sábado no hay mercado y las cuentas reales son de plata real.

**4. Verificar que anda**

En otra terminal:

```bash
make probar URL=http://127.0.0.1:8765/mcp
```

Tiene que mostrar las 8 tools, el saldo de la cuenta simulada, una cotización y una orden validada, cada línea con ✅. Sin `URL`, `make probar` levanta el mock en el mismo proceso y no hace falta el paso 3.

**5. Levantar el IOL Gateway**

```bash
make reloj HORA=2026-12-14T11:05:00   # el demo transcurre un lunes a las 11:05 (el sábado no hay mercado)
make gateway                          # http://127.0.0.1:8766/mcp
```

El Gateway se conecta solo al mock (en el mismo proceso) y expone las tools de IOL más las suyas. Cada llamada pasa por las reglas antes de llegar a IOL.

**6. Verificar el Gateway**

En otra terminal:

```bash
make probar-gateway URL=http://127.0.0.1:8766/mcp
```

Tiene que mostrar, con ✅: que las lecturas pasan, que 1 SPY se permite, que 2 SPY piden aprobación, que 20 SPY se bloquean por los topes y que `accept_ddjj` está bloqueada.

**7. Conectarlo a Claude Desktop**

Claude Desktop necesita una URL HTTPS. Con un túnel (por ejemplo, [cloudflared](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/)):

```bash
cloudflared tunnel --url http://127.0.0.1:8766      # anotá el dominio que te da
make gateway PUBLICO=<dominio-del-túnel>            # el Gateway acepta ese dominio
```

En Claude Desktop: **Settings → Connectors → Add custom connector** con `https://<dominio-del-túnel>/mcp`. Probá pedirle *"Comprá 2 SPY"*: el Gateway te muestra un formulario para aprobarla, que Claude no puede responder por vos.

## Conectar el Gateway con la cuenta de prueba de IOL (OAuth)

El demo opera contra la **cuenta de prueba de IOL**, que usa plata ficticia **solo a través del MCP y la API**.
⚠️ **Si se opera desde la web o la app de IOL, la plata es real.** El Gateway nunca manda a nadie ahí.

Cómo funciona: al agregar el conector en Claude Desktop aparece **Conectar**. Te lleva al login oficial de IOL (en `mcp.invertironline.com`), elegís el modo de acceso y volvés a Claude conectado. El Gateway guarda el token de IOL cifrado y le da a Claude un token propio: **Claude nunca ve el token de IOL**.

```mermaid
sequenceDiagram
    actor P as Persona
    participant C as Claude Desktop
    participant G as IOL Gateway
    participant I as IOL (login + MCP)
    C->>G: /mcp sin token → 401
    C->>G: /register y /authorize
    G-->>P: redirige al login de IOL
    P->>I: usuario, contraseña y modo de acceso
    I-->>G: /oauth/callback con el código
    G->>I: cambia el código por el token de IOL (lo guarda cifrado)
    G-->>C: código del Gateway → token del Gateway
    C->>G: tools con el token del Gateway
    G->>I: tools con el token de IOL (pasando por las reglas)
```

**1. Configurar el `.env`**

```bash
IOL_TARGET=real                               # el MCP de IOL (mcp.invertironline.com)
IOL_LIVE=1                                    # permite operar; sin esto, las órdenes se bloquean
GATEWAY_PUBLIC_URL=https://<dominio-público>  # donde vuelve el login de IOL (en local: http://127.0.0.1:8766)
GATEWAY_PUBLIC_HOST=<dominio-público>         # el mismo dominio, sin https://
GATEWAY_SECRET_KEY=<64 caracteres hex>        # cifra el token de IOL: python3 -c "import secrets;print(secrets.token_hex(32))"
```

**2. Levantar el Gateway**

```bash
make gateway
```

Tiene que imprimir `OAuth activo` y la URL del callback.

**3. Conectarlo desde Claude Desktop**

**Settings → Connectors → Add custom connector** con `https://<dominio-público>/mcp` y tocá **Conectar**. En la pantalla de IOL:

- entrá con el usuario de la **cuenta de prueba**;
- elegí el modo **Automático**: las aprobaciones las da el Gateway. *Confirmar operaciones* manda links de confirmación y *Solo lectura* no deja operar;
- aceptá los términos y tocá **Autorizar acceso**.

**4. Probar**

Pedile a Claude *"¿Cuánto saldo tengo?"* y después *"Comprá 1 GGAL"*. Con la cuenta de IOL, **toda operación pide tu aprobación** en un formulario que Claude no puede responder.

**Verificar sin Claude** (sin loguearse):

```bash
curl -s https://<dominio-público>/.well-known/oauth-authorization-server   # metadatos OAuth del Gateway
curl -s -o /dev/null -w "%{http_code}\n" -X POST https://<dominio-público>/mcp   # 401: pide login
```

Si el token de IOL vence, el Gateway lo renueva solo. Si se revoca desde IOL, Claude pide volver a conectar.

## Conexión a IOL por MCP y por API

`mcpeers/iol/` tiene los dos clientes: `IOLClient` (MCP de IOL) y `IOLApi` (API REST, con token que se renueva solo). `IOL_TARGET` elige contra qué se conectan:

| `IOL_TARGET` | Contra qué | Órdenes |
|---|---|---|
| `mock` | Mock en el mismo proceso | Permitidas (simuladas) |
| `mock-http` | Mock de `make mock` | Permitidas (simuladas) |
| `sandbox` | Simulador de la competencia | Permitidas (plata ficticia) [SUPUESTO] |
| `real` | Cuenta real | Bloqueadas salvo `IOL_LIVE=1` y aprobación humana |

El tipo efectivo lo decide **el host de la URL**, no la etiqueta: localhost es mock, un host anotado en `IOL_SANDBOX_HOSTS` es sandbox y cualquier otro host es real.

**Probarlo contra el mock**

```bash
make conexion
```

Tiene que mostrar, con ✅, una cotización, saldo, una orden estimada, una ejecutada, una pendiente que se cancela y que el MCP ve la orden que entró por la API.

**Conectarse al simulador de la competencia**

Completá en `.env`:

```bash
IOL_TARGET=sandbox
IOL_API_URL=https://<url-de-la-api-del-simulador>
IOL_MCP_URL=https://<url-del-mcp-del-simulador>   # si dan MCP
IOL_SANDBOX_HOSTS=<host-del-simulador>
IOL_USERNAME=<usuario>
IOL_PASSWORD=<contraseña>
```

y corré `TARGET=sandbox make conexion`. Solo lee: muestra cotización, saldo y posiciones tal como las devuelve el simulador, para compararlas con el mock (sus respuestas son [SUPUESTO]). El MCP se autoriza por OAuth en el navegador; el callback usa el puerto 8767 (`IOL_OAUTH_PORT`).

## El worker de eventos

Escucha una URL de eventos (SSE), los guarda en SQLite y los pasa a un handler en otro hilo. Vive en [`mcpeers/worker/`](mcpeers/worker/) y por ahora el handler solo los loguea: ahí se conectan los otros módulos (MCP o A2A).

| Variable (en `.env`) | Qué es | Por defecto |
|---|---|---|
| `WORKER_EVENTS_URL` | URL SSE a escuchar (obligatoria) | — |
| `WORKER_EVENTS_TOKEN` | Token para el header `Authorization: Bearer` (opcional) | — |
| `WORKER_DB` | Archivo SQLite (se guarda como ruta absoluta) | `events.db` |

```bash
make worker      # lee WORKER_EVENTS_URL del .env
```

Para verificar que anda, con el worker corriendo, mirá la tabla `events`. Cada evento pasa de `pending` a `done`:

```bash
sqlite3 events.db "select id, type, status, attempts from events order by id desc limit 5"
```

Si la conexión se corta, el worker reconecta solo con espera exponencial (hasta 30 s) y retoma desde el último `id` recibido. Si el handler falla, reintenta el evento hasta 3 veces y después lo deja en `failed`. El schema está en [`schema.sql`](mcpeers/worker/schema.sql).

## Las reglas

Viven en [`mcpeers/gateway/reglas.cedar`](mcpeers/gateway/reglas.cedar), escritas en Cedar. Cada una lleva un `@id` y un `@reason`, que es lo que se le explica a la persona. Se evalúan **fuera del modelo de IA** y, si algo falla, la respuesta es *deny*.

| Regla | Qué hace | Resultado |
|---|---|---|
| `lecturas` | Consultas (saldo, cartera, cotizaciones, validaciones) | allow |
| `activos_permitidos` | Solo se operan los activos que la persona permitió | deny |
| `tope_por_orden` / `tope_diario` | Topes de monto por orden ($500.000) y por día ($1.000.000) | deny |
| `horario` | Solo de lunes a viernes de 11 a 17 | deny |
| `cooldown` | 10 minutos entre órdenes: frena los loops de un agente | deny |
| `aprobacion_humana` | Las órdenes de más de $100.000 piden la aprobación de la persona | ask |
| `aprobar_otras_operaciones` | Cancelar órdenes, cauciones, FCI y stop loss piden aprobación | ask |
| `ddjj` | `accept_ddjj` tiene efecto legal: nunca | deny |

Los montos son `[ILUSTRATIVO]` y se cambian en `state/parametros.json`. Cada decisión queda en un **audit log encadenado por hash** (`make audit` lo verifica).

## Comandos

| Comando | Qué hace |
|---|---|
| `make help` | Lista los comandos |
| `make setup` | Instala todo y crea `.env` |
| `make mock` | Levanta el mock de IOL (MCP y API REST) en el puerto 8765 |
| `make probar [URL=…]` | Verifica que el mock responde |
| `make conexion [TARGET=…]` | Prueba la conexión a IOL por MCP y por API (`sandbox` y `real` solo leen) |
| `make gateway [PUBLICO=…]` | Levanta el IOL Gateway en el puerto 8766 |
| `make probar-gateway [URL=…]` | Verifica las reglas del Gateway |
| `make reloj [HORA=…]` | Fija el reloj del demo (sin `HORA`, vuelve a la hora real) |
| `make reglas` | Muestra los parámetros y las reglas |
| `make audit` | Verifica el audit log y muestra las últimas decisiones |
| `make pendientes` | Lista los pedidos que esperan aprobación |
| `make worker` | Levanta el worker de eventos (`WORKER_EVENTS_URL` en `.env`) |

## Qué hay en el repo

| Carpeta o archivo | Qué es |
|---|---|
| `mcpeers/gateway/` | El IOL Gateway: reglas Cedar (`reglas.cedar`, `policy.py`), contexto de cada orden, aprobaciones con código de un uso, audit log, OAuth con IOL (`iol_link.py`) y para Claude Desktop (`auth.py`), conexión con IOL (`upstream.py`) y el servidor MCP (`server.py`) |
| `mcpeers/mock/` | Mock de IOL: el MCP (tools core) y la API REST (`/api`) sobre la misma cuenta sintética, para desarrollar sin plata real ni mercado |
| `mcpeers/iol/` | Conexión a IOL: cliente MCP (`client.py`, OAuth para el real) y cliente de la API REST (`api.py`), con el guard aplicado a las operaciones |
| `mcpeers/worker/` | Worker de eventos: escucha una URL SSE, guarda en SQLite (`schema.sql`) y despacha a un handler en otro hilo |
| `mcpeers/guard/` | Guard para Claude Code: bloquea las órdenes contra la cuenta real mientras desarrollamos |
| `docs/` | Arquitectura y decisiones |
| `.mcp.json` | Servidores MCP para Claude Code: el Gateway (`iol-gateway`), el mock (`iol-mock`) y el real (`iol`, en *Solo lectura*) |
| `state/` | Estado local del Gateway: audit log, pedidos, reloj del demo y parámetros (no se commitea) |
| `AGENTS.md` / `CLAUDE.md` | Contexto y reglas para los agentes de código del equipo |

## Problemas comunes

| Problema | Solución |
|---|---|
| `uv: command not found` | Instalá uv con el comando de arriba y abrí una terminal nueva |
| `address already in use` al correr `make mock` | Ya hay algo en el puerto 8765: cerralo o corré `uv run python -m mcpeers.mock.server --port 8770` |
| `make probar` falla con `URL=…` | Revisá que `make mock` siga corriendo en otra terminal |
| `TargetError: … no está en IOL_SANDBOX_HOSTS` | Agregá el host del simulador a `IOL_SANDBOX_HOSTS` en `.env` |
| `OperationBlocked` en el simulador | El host no está anotado como sandbox y se trata como real: revisá `IOL_SANDBOX_HOSTS` |
| Una orden queda bloqueada por `horario` | Fijá el reloj del demo: `make reloj HORA=2026-12-14T11:05:00` |
| Claude Desktop no conecta al Gateway | Revisá que `make gateway` tenga `PUBLICO=` con el dominio del túnel y que la URL termine en `/mcp` |
| El login de IOL vuelve con error o "venció" | El login tiene 10 minutos: volvé a tocar **Conectar** en Claude Desktop |
| Las órdenes dicen `[cuenta_real] … IOL_LIVE=1` | Falta `IOL_LIVE=1` en el `.env` (o en el deploy) |
| Claude no ve las tools de IOL | Elegiste *Solo lectura* en el login de IOL, o no está conectado: desconectá y volvé a conectar el conector |

## Seguridad

- En el demo, **toda operación va contra el mock**.
- Nunca se commitean tokens, `.env`, montos ni tenencias reales.
- El producto informa, simula y explica; no recomienda. *No es asesoramiento financiero (Ley 26.831 / CNV).*
