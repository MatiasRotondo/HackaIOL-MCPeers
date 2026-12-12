# MCPeers · IOL Gateway

Proyecto del equipo **MCPeers** para la **HackaIOL** (ITBA × IOL, 12/12/2026).

## Qué es

El **IOL Gateway** es un servidor MCP que se pone **entre cualquier asistente de IA y tu cuenta de IOL**. El asistente (Claude, Cursor, un agente propio) le habla al Gateway como si fuera el MCP de IOL, y el Gateway decide qué llega a la cuenta:

- **Reglas fuera de la IA.** Cada llamada pasa por tus reglas, escritas en [Cedar](https://www.cedarpolicy.com/): topes por orden y por día, activos permitidos, horario de mercado y freno a los loops. El modelo no las puede saltear.
- **Vos aprobás, no la IA.** El asistente no opera por vos: prepara la orden y te aparece una tarjeta con los botones **Aprobar / Rechazar** (y el mismo pedido por Telegram). El modelo no puede apretar esos botones, y un pedido sin respuesta vence a los 10 minutos.
- **El token de IOL no sale del Gateway.** Te conectás con el login oficial de IOL. El Gateway guarda el token cifrado y le da al asistente un token propio, así que el asistente nunca ve tu acceso a IOL.
- **Tarjetas en el chat (A2UI como MCP App).** Las estrategias para firmar, las órdenes para aprobar y las vistas que pedís ("mostrame…") aparecen como tarjetas dentro de Claude Desktop, con botones que solo puede usar la persona.
- **Estrategias con mandato firmado.** Le pedís una estrategia al agente de inversiones, la firmás (o la rechazás) y él la vigila 24/7. Si la firmaste como **autónoma**, opera sola dentro de ese mandato; si es **manual**, cada orden te llega por **Telegram** para aprobarla.
- **Todo queda registrado** en un audit log encadenado por hash, que se puede verificar.

```mermaid
flowchart LR
    U["Vos"] --> C["Tu cliente MCP<br/>Claude Desktop · Claude Code · Cursor"]
    C -- "MCP + OAuth" --> G["IOL Gateway<br/>reglas Cedar · mandatos · aprobaciones · audit log"]
    G -- "MCP + OAuth<br/>(token de IOL)" --> I["MCP de IOL<br/>cuenta de prueba"]
    G <-- "A2A / MCP<br/>(red interna)" --> A["Agente de inversiones<br/>24/7 · Sonnet 5.5"]
    A -- "MCP" --> S["MCP de inversiones<br/>estrategias · señales"]
    G -- "aprobaciones de<br/>estrategias manuales" --> T["Telegram"]
    U -. "Aprobar / Rechazar" .-> T
```

El agente y el MCP de inversiones no están expuestos a internet: todo lo que hacen con IOL pasa por el Gateway.

## Cómo usarlo

El Gateway está desplegado en:

```
https://mcpeers.summifai.net/mcp
```

No hace falta instalar nada: se agrega como **servidor MCP remoto** en tu cliente. La primera vez, el Gateway te pide que elijas un **usuario** y después te manda al **login oficial de IOL**. Hay una guía corta en <https://mcpeers.summifai.net/docs>. Para correrlo en tu máquina, ver [Cómo levantarlo en local](#cómo-levantarlo-en-local).

> ⚠️ **Usá la cuenta de prueba de IOL.** La cuenta de prueba opera con plata ficticia **solo a través del MCP y la API**. Si operás desde la web o la app de IOL, **la plata es real**.

### En el login de IOL

La pantalla es la de IOL (`mcp.invertironline.com`, "Autorizar acceso"):

1. Antes, el Gateway te pide tu **usuario del Gateway** (de 3 a 32 caracteres: minúsculas, números, guion y guion bajo). Después, en IOL, entrá con el **usuario y la contraseña de la cuenta de prueba**.
2. En **Modo de acceso**, elegí **Automático**: las aprobaciones las da el Gateway. *Solo lectura* no deja operar, y *Confirmar operaciones* manda links de confirmación.
3. Aceptá los términos y tocá **Autorizar acceso**. Volvés a tu cliente, ya conectado.

### Claude Desktop (o claude.ai)

1. **Settings → Connectors → Add custom connector**.
2. Nombre: `IOL Gateway`. URL: `https://mcpeers.summifai.net/mcp`.
3. Tocá **Connect** y hacé el login de IOL.
4. En un chat nuevo, activá el conector **IOL Gateway** desde el menú de herramientas.
5. La primera vez, Claude pide permiso por cada tool: elegí **Always allow** (o configuralo en *Settings → Connectors → IOL Gateway*). Ninguna tool ejecuta una orden sola: siempre hace falta tu botón.

### Claude Code

```bash
claude mcp add --transport http iol-gateway https://mcpeers.summifai.net/mcp
```

Después, dentro de Claude Code, corré `/mcp`, elegí `iol-gateway` y **Authenticate**: se abre el login de IOL.

### Cursor, VS Code y otros clientes

Cualquier cliente que soporte **servidores MCP remotos (Streamable HTTP) con OAuth** sirve. Se agrega con la URL y el cliente hace el login solo:

| Cliente | Dónde | Qué poner |
|---|---|---|
| Cursor | `~/.cursor/mcp.json` | `{"mcpServers": {"iol-gateway": {"url": "https://mcpeers.summifai.net/mcp"}}}` |
| VS Code | `.vscode/mcp.json` | `{"servers": {"iol-gateway": {"type": "http", "url": "https://mcpeers.summifai.net/mcp"}}}` |

## Cómo levantarlo en local

Corre todo contra un **mock de IOL** con datos sintéticos: no hace falta cuenta ni plata real.

**Requisitos:** Git, `make` y [uv](https://docs.astral.sh/uv/) 0.8 o más (instala Python 3.11 y las dependencias). Para el agente, una clave de la API de Anthropic.

```bash
git clone https://github.com/MatiasRotondo/HackaIOL-MCPeers.git
cd HackaIOL-MCPeers
make setup                 # instala las dependencias en .venv/ y crea .env desde .env.example
```

En `.env`, completá `ANTHROPIC_API_KEY` y poné cualquier texto largo en `GATEWAY_AGENT_TOKEN`. El resto ya viene listo (`IOL_TARGET=mock`). Después, cada uno en su terminal:

```bash
make inversiones           # MCP de inversiones en :8769
make gateway               # IOL Gateway en http://127.0.0.1:8766/mcp (con el mock de IOL adentro)
make agente                # agente de inversiones, A2A en :8768
```

**Verificar que anda y conectarlo:**

```bash
make probar-gateway                                                            # reglas, simulaciones y bloqueos
uv run python -m pytest -q tests                                               # tests
claude mcp add --transport http iol-gateway-local http://127.0.0.1:8766/mcp    # usarlo desde Claude Code
```

Opcional: `make telegram` vincula tu chat para las aprobaciones (con `TELEGRAM_BOT_TOKEN` de @BotFather en `.env`). El paso a paso completo, con la cuenta de prueba de IOL y Claude Desktop, está en [`docs/desarrollo.md`](docs/desarrollo.md); el deploy en AWS, en [`docs/deploy.md`](docs/deploy.md).

## Qué probar

> La cuenta de prueba del deploy quedó sin pesos disponibles (está toda invertida), así que hoy IOL rechaza las compras por saldo insuficiente. Para ver una orden completa, usá una **venta** de algo que la cuenta tiene, como MELI.

| Pedile al asistente | Qué pasa |
|---|---|
| *"¿Cuánto saldo tengo?"* | Lectura: pasa directo y responde con los datos de la cuenta de prueba |
| *"¿Cuáles son mis reglas?"* | Muestra los topes, los activos permitidos y las reglas en Cedar (`consultar_reglas`) |
| *"¿Pasaría una compra de 100 GGAL?"* | Simula la orden contra las reglas sin ejecutarla (`simular_orden`) |
| *"Vendé 1 MELI"* | El asistente prepara la orden (`preparar_orden`), IOL la valida y te aparece una **tarjeta** con **Aprobar / Rechazar** (también por Telegram). Aprobás y llega el comprobante con el número de orden de IOL |
| *"Comprá 1.000 GGAL"* | 🛑 **Bloqueada** por el tope por orden, con el motivo |
| *"Aceptá la declaración jurada"* | 🛑 Bloqueada siempre: `accept_ddjj` tiene efecto legal |
| *"Creá una estrategia manual que venda 1 MELI si MELI está por debajo de su media de 10 semanas, tope $30.000 por orden, hasta marzo"* | El agente la interpreta (A2A) y aparece una **tarjeta** con lo que pediste vs. lo que entendió: la **firmás** o la rechazás con los botones. Si falta un dato, el agente te lo pregunta |
| *"Mostrame mis estrategias"* / *"Pausá todo"* | Tarjeta con los mandatos firmados (con botón para pausar) y el botón de pánico |
| *"Mostrame cómo vienen GGAL y SPY"* | El agente arma una **vista A2UI** con precios, gráfico y tus estrategias; el Gateway la valida contra su catálogo antes de mostrarla |
| *"¿Tengo algo pendiente?"* | Tarjeta con lo que espera tu firma o tu aprobación (`revisar_pendientes`) |
| *"Evaluá mis estrategias ahora"* | El agente las evalúa ya: si es autónoma ejecuta, si es manual te llega por Telegram |
| *"Mostrame la evolución de mi patrimonio"* | El gráfico de IOL (`show_aum_evolution`), que pasa por el Gateway |
| *"Verificá el audit log"* | Muestra que la cadena está íntegra y las últimas decisiones (`verificar_audit`) |

## PoC de arbitraje de dólar implícito (MEP) y valor relativo

Vive en [`mcpeers/arbitrage/`](mcpeers/arbitrage/) y opera sobre la API REST de IOL (`IOLApi`) en dos capas priorizadas:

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

Aparte del Gateway, [`trading/`](trading/) tiene el bot que operó en la competencia del simulador. Usa la API REST (`IOLApi`), y sus datos y logs quedan en `state/trading/`, fuera de git.

- **Estrategia** ([`trading/aggressive.py`](trading/aggressive.py)): cada activo tiene un precio habitual, que es un promedio exponencial de los últimos minutos con vida media de 15 min. Cuando el precio de venta cae 0,7 % por debajo, el bot compra en lotes de 1 M ARS o 800 USD, con hasta 10 posiciones en pesos y 6 en dólares. Enseguida deja una venta pasiva 1,35 % arriba, que cubre el 1 % de comisiones de ida y vuelta. A las 16:56 vende las posiciones en dólares y a las 16:58 cancela las órdenes pendientes.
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

**En AWS**, el bot, el exportador y Grafana se deployan con el resto del sistema, con el perfil `trading` de `deploy/docker-compose.yml` (ver [`docs/deploy.md`](docs/deploy.md#bot-de-trading-y-dashboard-opcional)). El dashboard del deploy está en <https://mcpeers.summifai.net/dashboard/>, en solo lectura, y ahí el bot corre en simulación.

El JSON del dashboard se regenera con `.venv/bin/python -m trading.dashboard.build_dashboard`. Para comprobar que anda, `curl -s localhost:3000/api/datasources/uid/trading/health` tiene que responder `"status":"OK"`.

## El agente de inversiones

Vive en [`mcpeers/agent/`](mcpeers/agent/). Corre 24/7 detrás del Gateway: cada `AGENT_EVERY` segundos pide los mandatos firmados, los evalúa con el MCP de inversiones ([`mcpeers/inversiones/`](mcpeers/inversiones/), a lo sumo una vez por día) y, si se cumplen, le pide la orden al Gateway. Si el mandato es autónomo, el Gateway la ejecuta; si es manual, queda pendiente y te llega por Telegram. Además expone A2A en `:8768` para interpretar pedidos con Claude Sonnet 5.5. No tiene acceso a IOL. El contrato completo está en [`docs/contrato-agente.md`](docs/contrato-agente.md).

**Requisitos:** `make setup`, y en `.env`: `ANTHROPIC_API_KEY`, `GATEWAY_AGENT_TOKEN` (cualquier texto largo, el mismo que use el Gateway), `GATEWAY_URL` e `INVERSIONES_URL` (ya vienen con los valores locales).

**Correr todo en local** (cada uno en su terminal, con el mismo `GATEWAY_AGENT_TOKEN` en `.env`):

```bash
make inversiones           # MCP de inversiones en :8769
make gateway               # IOL Gateway en :8766 (contra el mock salvo IOL_TARGET=real)
make agente                # agente con A2A en :8768
make telegram              # una vez: vincula tu chat (TELEGRAM_BOT_TOKEN de @BotFather en .env)
```

**Correrlo solo, con stubs del Gateway y del MCP de inversiones:**

```bash
make agente-stubs          # terminal 1: Gateway e inversiones de mentira en :8766 y :8769
make agente CADA=5         # terminal 2: agente con ciclo cada 5 segundos
```

**Verificar que anda:**

```bash
curl -s localhost:8768/.well-known/agent-card.json                       # la Agent Card, sin token
curl -s -XPOST localhost:8768/ -H "Authorization: Bearer $GATEWAY_AGENT_TOKEN" \
  -d '{"jsonrpc":"2.0","id":1,"method":"SendMessage","params":{"message":{"parts":[{"data":{}}],"metadata":{"skill":"evaluar_ahora"}}}}'
uv run python -m pytest tests/test_agent.py                              # tests
```

La primera llamada devuelve la tarjeta con los skills; la segunda, una `Task` en `TASK_STATE_COMPLETED` con lo que evaluó; sin el header `Authorization`, un error JSON-RPC. En la terminal del agente aparece una línea por cada estrategia evaluada. `interpretar_estrategia` necesita `ANTHROPIC_API_KEY`.

## Varias personas en un mismo Gateway

Cada persona tiene su **usuario** (`username`): al conectar el conector en Claude Desktop, el Gateway le pide que elija uno (de 3 a 32 caracteres: minúsculas, números, guion y guion bajo) y después la manda al login de IOL. Su conexión con IOL queda separada de la de las demás, y sus estrategias, mandatos, aprobaciones y audit llevan su usuario: cada persona solo ve y opera lo suyo.

```bash
make usuarios                        # lista los usuarios y si tienen IOL conectado
make desconectar USUARIO=ana         # libera un usuario para que vuelva a conectarse
```

Un usuario ya conectado no se puede volver a tomar: si alguien necesita reconectarse con el mismo nombre, hay que desconectarlo primero. El agente sirve a todos los usuarios y lee los datos de cada mandato con la cuenta de su dueño.

## Avisos con gráficos (Telegram y Claude Desktop)

Cuando una estrategia se cumple, el aviso (o la aprobación de la orden) llega a Telegram como **imagen**: línea de precio de las últimas 26 semanas, con la media móvil de la estrategia, tu precio de compra y el precio de hoy, y arriba el precio, la variación semanal y la ganancia desde tu compra. El texto va como pie de la imagen y los botones Aprobar y Rechazar quedan debajo. Los números los calcula el MCP de inversiones; el Gateway solo los dibuja. La imagen usa la paleta y la tipografía de IOL (Barlow, con licencia SIL OFL incluida en [`mcpeers/gateway/web/fonts/`](mcpeers/gateway/web/fonts/)) y su logo.

El mismo aviso se ve en **Claude Desktop** al pedir `revisar_pendientes`: una tarjeta por estrategia, con las razones, tres números (precio, variación semanal y ganancia) y el gráfico de línea con sus referencias. Las aprobaciones de órdenes pendientes también llevan el gráfico. El aviso se muestra una sola vez.

Para verlo sin esperar al mercado: `uv run python -m pytest tests/test_graficos.py` verifica el dibujo, el envío (con Telegram simulado) y la tarjeta. Con `TELEGRAM_BOT_TOKEN` y `TELEGRAM_CHAT_ID` en el `.env` (`make telegram` los vincula), una estrategia que se cumple manda la imagen al chat. Sin datos suficientes, o si falla el dibujo, el aviso llega igual, como texto.

**Simular un aviso para la demo:**

```bash
make demo-aviso                      # un aviso de ejemplo con gráfico para alejo_villores
make demo-aviso USUARIO=ana          # o para otra persona
```

Con Telegram configurado llega al chat como imagen. En Claude Desktop, pedile al asistente *"¿tengo algo pendiente?"* (`revisar_pendientes`) y aparece la tarjeta con el gráfico; se muestra una sola vez, así que hay que volver a correr el comando para repetirla. Los datos son **ILUSTRATIVOS** (una serie de SPY inventada) y el aviso lo ve solo el usuario indicado.

## Las reglas

Viven en [`mcpeers/gateway/reglas.cedar`](mcpeers/gateway/reglas.cedar). Cada una tiene un `@id` y un `@reason`, que es lo que te explica el asistente. Si algo falla al evaluarlas, la respuesta es *deny*.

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

## Cómo se conecta, paso a paso

```mermaid
sequenceDiagram
    actor P as Vos
    participant C as Tu cliente MCP
    participant G as IOL Gateway
    participant I as IOL (login + MCP)
    C->>G: /mcp sin token → 401
    C->>G: se registra y pide autorización
    G-->>P: te pide elegir tu usuario
    P->>G: elige su username
    G-->>P: te manda al login de IOL
    P->>I: usuario, contraseña y modo de acceso
    I-->>G: vuelve con el código
    G->>I: lo cambia por el token de IOL (queda cifrado en el Gateway, en la carpeta de tu usuario)
    G-->>C: le da su propio token
    C->>G: tools, con el token del Gateway
    G->>I: tools, con el token de IOL, después de pasar por las reglas
```

## Más

| Documento | Qué tiene |
|---|---|
| [`docs/arquitectura.md`](docs/arquitectura.md) | Las piezas y el flujo de una orden |
| [`docs/contrato-agente.md`](docs/contrato-agente.md) | Qué se dicen el Gateway, el agente y el MCP de inversiones |
| [`docs/probar.md`](docs/probar.md) | Cómo probarlo paso a paso con la cuenta de prueba, y las limitaciones conocidas |
| [`docs/demo.md`](docs/demo.md) | El guion del demo de 3 minutos |
| [`docs/decisiones.md`](docs/decisiones.md) | Las decisiones de diseño y por qué |
| [`docs/deploy.md`](docs/deploy.md) | El deploy en AWS (EC2, Caddy, Terraform) |
| [`docs/desarrollo.md`](docs/desarrollo.md) | Cómo correrlo en local, con el mock o la cuenta de prueba |

*El Gateway informa, simula y ejecuta lo que vos aprobás; no recomienda inversiones. No es asesoramiento financiero (Ley 26.831 / CNV).*
