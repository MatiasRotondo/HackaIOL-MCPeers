# Desarrollo

Cómo correr el proyecto en local, para el equipo. Para usarlo contra el deploy, alcanza con el [README](../README.md). El deploy en AWS está en [`deploy.md`](deploy.md).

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

## Correrlo en local (con el mock)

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

## Correrlo en local contra la cuenta de prueba de IOL (OAuth)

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
    G-->>P: pide elegir un usuario (/oauth/usuario)
    P->>G: su username
    G-->>P: redirige al login de IOL
    P->>I: usuario, contraseña y modo de acceso
    I-->>G: /oauth/callback con el código
    G->>I: cambia el código por el token de IOL (lo guarda cifrado en usuarios/<username>/)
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
| `make horario RESPETAR=si\|no` | Respeta o ignora el horario de mercado en las reglas |
| `make audit` | Verifica el audit log y muestra las últimas decisiones |
| `make pendientes` | Lista los pedidos que esperan aprobación |

## Qué hay en el repo

| Carpeta o archivo | Qué es |
|---|---|
| `mcpeers/gateway/` | El IOL Gateway: reglas Cedar (`reglas.cedar`, `policy.py`), contexto de cada orden, aprobaciones con código de un uso, audit log, OAuth con IOL (`iol_link.py`) y para Claude Desktop (`auth.py`), conexión con IOL (`upstream.py`) y el servidor MCP (`server.py`) |
| `mcpeers/mock/` | Mock de IOL: el MCP (tools core) y la API REST (`/api`) sobre la misma cuenta sintética, para desarrollar sin plata real ni mercado |
| `mcpeers/iol/` | Conexión a IOL: cliente MCP (`client.py`, OAuth para el real) y cliente de la API REST (`api.py`), con el guard aplicado a las operaciones |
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
| Una orden queda bloqueada por `horario` | Fijá el reloj del demo (`make reloj HORA=2026-12-14T11:05:00`) o desactivá la regla: `make horario RESPETAR=no` (en un deploy, `GATEWAY_RESPETAR_HORARIO=0`) |
| Claude Desktop no conecta al Gateway | Revisá que `make gateway` tenga `PUBLICO=` con el dominio del túnel y que la URL termine en `/mcp` |
| El login de IOL vuelve con error o "venció" | El login tiene 10 minutos: volvé a tocar **Conectar** en Claude Desktop |
| Las órdenes dicen `[cuenta_real] … IOL_LIVE=1` | Falta `IOL_LIVE=1` en el `.env` (o en el deploy) |
| Claude no ve las tools de IOL | Elegiste *Solo lectura* en el login de IOL, o no está conectado: desconectá y volvé a conectar el conector |

## Varias personas en un mismo Gateway

Cada persona tiene su **usuario** (`username`): al conectar el conector en Claude Desktop, el Gateway le pide que elija uno (de 3 a 32 caracteres: minúsculas, números, guion y guion bajo) y después la manda al login de IOL. Su conexión con IOL queda separada de la de las demás, y sus estrategias, mandatos, aprobaciones y audit llevan su usuario: cada persona solo ve y opera lo suyo.

```bash
make usuarios                        # lista los usuarios y si tienen IOL conectado
make desconectar USUARIO=ana         # libera un usuario para que vuelva a conectarse
```

Un usuario ya conectado no se puede volver a tomar: si alguien necesita reconectarse con el mismo nombre, hay que desconectarlo primero. El agente sirve a todos los usuarios y lee los datos de cada mandato con la cuenta de su dueño.

## Avisos con gráficos (Telegram y Claude Desktop)

Cuando una estrategia se cumple, el aviso (o la aprobación de la orden) llega a Telegram como **imagen**: línea de precio de las últimas 26 semanas, con la media móvil de la estrategia, tu precio de compra y el precio de hoy, y arriba el precio, la variación semanal y la ganancia desde tu compra. El texto va como pie de la imagen y los botones Aprobar y Rechazar quedan debajo. Los números los calcula el MCP de inversiones; el Gateway solo los dibuja. La imagen usa la paleta y la tipografía de IOL (Barlow, con licencia SIL OFL incluida en [`mcpeers/gateway/web/fonts/`](../mcpeers/gateway/web/fonts/)) y su logo.

El mismo aviso se ve en **Claude Desktop** al pedir `revisar_pendientes`: una tarjeta por estrategia, con las razones, tres números (precio, variación semanal y ganancia) y el gráfico de línea con sus referencias. Las aprobaciones de órdenes pendientes también llevan el gráfico. El aviso se muestra una sola vez.

Para verlo sin esperar al mercado: `uv run python -m pytest tests/test_graficos.py` verifica el dibujo, el envío (con Telegram simulado) y la tarjeta. Con `TELEGRAM_BOT_TOKEN` y `TELEGRAM_CHAT_ID` en el `.env` (`make telegram` los vincula), una estrategia que se cumple manda la imagen al chat. Sin datos suficientes, o si falla el dibujo, el aviso llega igual, como texto.

## Las reglas

Viven en [`mcpeers/gateway/reglas.cedar`](../mcpeers/gateway/reglas.cedar). Cada una tiene un `@id` y un `@reason`, que es lo que te explica el asistente. Si algo falla al evaluarlas, la respuesta es *deny*.

| Regla | Qué hace | Resultado |
|---|---|---|
| `lecturas` | Consultas: saldo, cartera, cotizaciones, validaciones | ✅ allow |
| `activos_permitidos` | Solo se operan los activos que permitiste | 🛑 deny |
| `tope_por_orden` / `tope_diario` | Hasta $500.000 por orden y $1.000.000 por día `[ILUSTRATIVO]` | 🛑 deny |
| `horario` | Solo de lunes a viernes de 11 a 17. Se puede desactivar con el parámetro `respetar_horario` (en el deploy del demo se desactiva con `GATEWAY_RESPETAR_HORARIO=0`, porque hoy es sábado) | 🛑 deny |
| `cooldown` | 10 minutos entre órdenes de la misma estrategia (o tuyas): frena los loops de un agente | 🛑 deny |
| `aprobacion_humana` | Órdenes de más de $100.000; con la cuenta de IOL, todas. No aplica a estrategias autónomas dentro de su mandato | ✋ ask |
| `mandato_*` | Las órdenes del agente tienen que entrar en el mandato que firmaste: firmado y vigente, activos, topes por orden y por día, solo límite | 🛑 deny |
| `estrategia_no_autonoma` | Cada orden de una estrategia manual espera tu OK (por Telegram o en la tarjeta) | ✋ ask |
| `cuenta_real` (fija, en código) | Con una cuenta de IOL, toda operación espera tu OK, salvo las de una estrategia autónoma dentro de su mandato | ✋ ask |
| `aprobar_otras_operaciones` | Cancelar órdenes, cauciones, FCI y stop loss | ✋ ask |
| `ddjj` | `accept_ddjj`: nunca | 🛑 deny |

Un pedido de aprobación que nadie responde **vence a los 10 minutos** (`GATEWAY_PEDIDO_VENCE_SEGUNDOS`).

**Modo demo (siempre activo contra el mock y el sandbox).** El Gateway no aplica los límites por defecto, para **todos los usuarios**: sin topes por orden ni diario, sin lista de activos permitidos, sin cooldown, sin horario de mercado y sin aprobación por monto. Contra la cuenta real **no se aplica** y rigen las reglas normales. No se tocan `accept_ddjj`, el cambio de modo de acceso ni los mandatos firmados: una estrategia sigue necesitando su firma y respetando sus propios topes, y una manual sigue pidiendo tu OK. `consultar_reglas` muestra `"modo": "demo"` y el Gateway lo avisa al arrancar.

## PoC de arbitraje de dólar implícito (MEP) y valor relativo

Vive en [`mcpeers/arbitrage/`](../mcpeers/arbitrage/) y opera sobre la API REST de IOL (`IOLApi`) en dos capas priorizadas:

- **Capa 1 — Arbitraje puro MEP (prioridad 1):**
  - `cycle_4leg` / `cycle_4leg_usd` (4 patas, cash-neutral arrancando desde ARS o desde USD, con barrido de USD residual). Requiere fungibilidad entre especies (`X` ↔ `XD`).
  - `inventory_2leg` (2 patas, sin fungibilidad): usa tenencias existentes en ARS/USD para capturar el descalce con la mitad de comisiones.
- **Capa 2 — Valor relativo en ARS (prioridad 2, activa por defecto):**
  - `relval_ars`: mide el desvío del dólar implícito de cada activo contra la mediana del panel. Entra en ARS en el activo más barato cuando supera `--relval-entry-bps` (descontando comisiones ida y vuelta) y cierra por reversión a la mediana, take-profit (`--relval-tp-bps`) o stop-loss (`--relval-sl-bps`). Funciona **100% en ARS**, sin fungibilidad ni saldo en USD.

Por defecto corre en **dry-run** (solo simula y muestra las patas). Para ejecutar contra un target permitido (`mock`, `mock-http` o `sandbox`) se pasa `--execute`; contra la cuenta real el guard lo bloquea igual.

**1. Diagnosticar el simulador apenas den acceso (solo lectura)**

```bash
make arbitraje-probe TARGET=sandbox
```

Muestra en segundos los saldos/tenencias iniciales, las comisiones reales por pata (y break-even de 2 y 4 patas), si `/depth` responde o cae a `/quote`, si `T0 ≠ T1` y los desvíos actuales de dólar implícito.

**2. Verificar punta a punta contra el mock in-process**

```bash
make arbitraje-demo
```

**3. Correr contra el simulador o `make mock`**

```bash
make arbitraje TARGET=mock-http ARGS="--once"
make arbitraje TARGET=sandbox ARGS="--mode auto --min-spread-bps 20 --max-notional 250000"
make arbitraje TARGET=sandbox ARGS="--execute --interval 1.0"
```

Tests unitarios y end-to-end (12 tests):

```bash
uv run python -m unittest discover -s tests -v
```

## Bot de trading del simulador y dashboard

Aparte del Gateway, [`trading/`](../trading/) tiene el bot que operó en la competencia del simulador. Usa la API REST (`IOLApi`), y sus datos y logs quedan en `state/trading/`, fuera de git.

- **Estrategia** ([`trading/aggressive.py`](../trading/aggressive.py)): cada activo tiene un precio habitual, que es un promedio exponencial de los últimos minutos con vida media de 15 min. Cuando el precio de venta cae 0,7 % por debajo, el bot compra en lotes de 1 M ARS o 800 USD, con hasta 10 posiciones en pesos y 6 en dólares. Enseguida deja una venta pasiva 1,35 % arriba, que cubre el 1 % de comisiones de ida y vuelta. A las 16:56 vende las posiciones en dólares y a las 16:58 cancela las órdenes pendientes.
- **Habilitación:** opera solo con `IOL_LIVE=1` y `TRADING_AUTONOMOUS=1` en `.env` (decisión 24). Sin esas dos variables, `Broker.order` falla.
- **Simulación:** con `TRADING_DRY_RUN=1` corre igual, pero no manda ni cancela órdenes: solo registra lo que haría. Es el modo por defecto en el deploy. `TRADING_CYCLE_S` cambia cada cuántos segundos lee precios (por defecto, 6).

```bash
.venv/bin/python -u -m trading.aggressive >> state/trading/aggressive.stdout 2>&1
```

**Dashboard (Grafana en Docker).** El exportador vuelca los ticks, las operaciones de la API y los eventos del bot a una SQLite. Cada 3 s publica una copia de esa base en `state/trading/dash/`, y Grafana la lee con el plugin `frser-sqlite-datasource`.

```bash
.venv/bin/python -u -m trading.dashboard.exporter &
cd trading/dashboard && docker compose up -d
```

Se abre en <http://localhost:3000>, sin login. Muestra:

- lo ganado en ventas (realizado);
- qué está haciendo el bot;
- las posiciones abiertas con su resultado por realizar;
- un radar con la distancia de cada precio a su precio habitual.

**En AWS**, el bot, el exportador y Grafana se deployan con el resto del sistema, con el perfil `trading` de `deploy/docker-compose.yml` (ver [`docs/deploy.md`](deploy.md#bot-de-trading-y-dashboard-opcional)). El dashboard del deploy está en <https://mcpeers.summifai.net/dashboard/>, en solo lectura, y ahí el bot corre en simulación.

El JSON del dashboard se regenera con `.venv/bin/python -m trading.dashboard.build_dashboard`. Para comprobar que anda, `curl -s localhost:3000/api/datasources/uid/trading/health` tiene que responder `"status":"OK"`.
