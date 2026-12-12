# MCPeers · IOL Gateway

Proyecto del equipo **MCPeers** para la **HackaIOL** (ITBA × IOL, 12/12/2026).

## Qué es

El **IOL Gateway** es un servidor MCP que se pone **entre cualquier asistente de IA y tu cuenta de IOL**. El asistente (Claude, Cursor, un agente propio) le habla al Gateway como si fuera el MCP de IOL, y el Gateway decide qué llega a la cuenta:

- **Reglas fuera de la IA.** Cada llamada pasa por tus reglas, escritas en [Cedar](https://www.cedarpolicy.com/): topes por orden y por día, activos permitidos, horario de mercado y freno a los loops. El modelo no las puede saltear.
- **Vos aprobás, no la IA.** Cuando una regla lo pide, la orden espera tu aprobación en un formulario que te muestra el cliente y que el modelo no puede responder por vos.
- **El token de IOL no sale del Gateway.** Te conectás con el login oficial de IOL. El Gateway guarda el token cifrado y le da al asistente un token propio, así que el asistente nunca ve tu acceso a IOL.
- **Todo queda registrado** en un audit log encadenado por hash, que se puede verificar.

```mermaid
flowchart LR
    U["Vos"] --> C["Tu cliente MCP<br/>Claude Desktop · Claude Code · Cursor"]
    C -- "MCP + OAuth" --> G["IOL Gateway<br/>reglas Cedar · aprobaciones · audit log"]
    G -- "MCP + OAuth<br/>(token de IOL)" --> I["MCP de IOL<br/>cuenta de prueba"]
```

## Cómo usarlo

El Gateway está desplegado en:

```
https://mcpeers.summifai.net/mcp
```

No hace falta instalar nada: se agrega como **servidor MCP remoto** en tu cliente. La primera vez, el cliente te manda al **login oficial de IOL**.

> ⚠️ **Usá la cuenta de prueba de IOL.** La cuenta de prueba opera con plata ficticia **solo a través del MCP y la API**. Si operás desde la web o la app de IOL, **la plata es real**.

### En el login de IOL

La pantalla es la de IOL (`mcp.invertironline.com`, "Autorizar acceso"):

1. Entrá con el **usuario y la contraseña de la cuenta de prueba**.
2. En **Modo de acceso**, elegí **Automático**: las aprobaciones las da el Gateway. *Solo lectura* no deja operar, y *Confirmar operaciones* manda links de confirmación.
3. Aceptá los términos y tocá **Autorizar acceso**. Volvés a tu cliente, ya conectado.

### Claude Desktop (o claude.ai)

1. **Settings → Connectors → Add custom connector**.
2. Nombre: `IOL Gateway`. URL: `https://mcpeers.summifai.net/mcp`.
3. Tocá **Connect** y hacé el login de IOL.
4. En un chat nuevo, activá el conector **IOL Gateway** desde el menú de herramientas.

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

## Qué probar

| Pedile al asistente | Qué pasa |
|---|---|
| *"¿Cuánto saldo tengo?"* | Lectura: pasa directo y responde con los datos de la cuenta de prueba |
| *"¿Cuáles son mis reglas?"* | Muestra los topes, los activos permitidos y las reglas en Cedar (`consultar_reglas`) |
| *"¿Pasaría una compra de 100 GGAL?"* | Simula la orden contra las reglas sin ejecutarla (`simular_orden`) |
| *"Comprá 1 GGAL"* | Te aparece un **formulario de aprobación**: con la cuenta de IOL, toda operación lo pide. Aprobás y se ejecuta |
| *"Comprá 1.000 GGAL"* | 🛑 **Bloqueada** por el tope por orden, con el motivo |
| *"Aceptá la declaración jurada"* | 🛑 Bloqueada siempre: `accept_ddjj` tiene efecto legal |
| *"Verificá el audit log"* | Muestra que la cadena está íntegra y las últimas decisiones (`verificar_audit`) |

## PoC de arbitraje de dólar implícito (MEP)

Vive en [`mcpeers/arbitrage/`](mcpeers/arbitrage/) y opera sobre la API REST de IOL (`IOLApi`). Escanea de forma concurrente las puntas (`depth`, con fallback a `quote`) de pares ARS/USD (`AL30/AL30D`, `GD30/GD30D`, `SPY/SPYD`, `IBIT/IBITD`), valida costos exactos con `estimate_order` y arma dos modos de ejecución:

- **`cycle_4leg` (4 patas, cash-neutral en ARS):** compra barato en ARS, vende la especie D en USD, compra la especie D del activo caro y cierra vendiendo en ARS. Requiere fungibilidad entre especies (`X` ↔ `XD`).
- **`inventory_2leg` (2 patas, sin fungibilidad):** aprovecha tenencias existentes en ARS/USD para capturar el descalce con la mitad de comisiones.

Por defecto corre en **dry-run** (solo simula y muestra las patas). Para ejecutar contra un target permitido (`mock`, `mock-http` o `sandbox`) se pasa `--execute`; contra la cuenta real el guard lo bloquea igual.

**Verificar que anda (autocontenido contra mock in-process)**

```bash
make arbitraje-demo
```

Tiene que mostrar la tabla de dólar implícito por par, detectar el descalce `[ILUSTRATIVO]` entre `AL30/AL30D` e `IBIT/IBITD`, ejecutar las 4 patas limit y terminar con un aumento neto en la caja ARS y sin exposición residual.

**Correr contra el simulador o `make mock`**

```bash
make arbitraje TARGET=mock-http ARGS="--once"
make arbitraje TARGET=sandbox ARGS="--mode auto --min-spread-bps 20 --max-notional 250000"
make arbitraje TARGET=sandbox ARGS="--execute --interval 1.0"
```

Tests unitarios y end-to-end:

```bash
uv run python -m unittest discover -s tests -v
```

## Las reglas

Viven en [`mcpeers/gateway/reglas.cedar`](mcpeers/gateway/reglas.cedar). Cada una tiene un `@id` y un `@reason`, que es lo que te explica el asistente. Si algo falla al evaluarlas, la respuesta es *deny*.

| Regla | Qué hace | Resultado |
|---|---|---|
| `lecturas` | Consultas: saldo, cartera, cotizaciones, validaciones | ✅ allow |
| `activos_permitidos` | Solo se operan los activos que permitiste | 🛑 deny |
| `tope_por_orden` / `tope_diario` | Hasta $500.000 por orden y $1.000.000 por día `[ILUSTRATIVO]` | 🛑 deny |
| `horario` | Solo de lunes a viernes de 11 a 17. Se puede desactivar con el parámetro `respetar_horario` (en el deploy del demo está desactivada: hoy es sábado) | 🛑 deny |
| `cooldown` | 10 minutos entre órdenes: frena los loops de un agente | 🛑 deny |
| `aprobacion_humana` | Órdenes de más de $100.000; con la cuenta de IOL, todas | ✋ ask |
| `aprobar_otras_operaciones` | Cancelar órdenes, cauciones, FCI y stop loss | ✋ ask |
| `ddjj` | `accept_ddjj`: nunca | 🛑 deny |

## Cómo se conecta, paso a paso

```mermaid
sequenceDiagram
    actor P as Vos
    participant C as Tu cliente MCP
    participant G as IOL Gateway
    participant I as IOL (login + MCP)
    C->>G: /mcp sin token → 401
    C->>G: se registra y pide autorización
    G-->>P: te manda al login de IOL
    P->>I: usuario, contraseña y modo de acceso
    I-->>G: vuelve con el código
    G->>I: lo cambia por el token de IOL (queda cifrado en el Gateway)
    G-->>C: le da su propio token
    C->>G: tools, con el token del Gateway
    G->>I: tools, con el token de IOL, después de pasar por las reglas
```

## Más

| Documento | Qué tiene |
|---|---|
| [`docs/arquitectura.md`](docs/arquitectura.md) | Las piezas y el flujo de una orden |
| [`docs/decisiones.md`](docs/decisiones.md) | Las decisiones de diseño y por qué |
| [`docs/deploy.md`](docs/deploy.md) | El deploy en AWS (EC2, Caddy, Terraform) |
| [`docs/desarrollo.md`](docs/desarrollo.md) | Cómo correrlo en local, con el mock o la cuenta de prueba |

*El Gateway informa, simula y ejecuta lo que vos aprobás; no recomienda inversiones. No es asesoramiento financiero (Ley 26.831 / CNV).*
