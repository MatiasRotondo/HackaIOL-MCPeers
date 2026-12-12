# Contrato: agente ↔ IOL Gateway ↔ MCP de inversiones

Qué expone cada pieza y cómo se hablan. Es la fuente de verdad para trabajar en paralelo: si algo cambia, se cambia acá primero.

```mermaid
flowchart LR
    C["Claude Desktop"] -- "MCP + OAuth" --> G["IOL Gateway :8766"]
    G -- "A2A (JSON-RPC)" --> A["Agente :8768<br/>(red interna)"]
    A -- "MCP + token de agente" --> G
    A -- "MCP" --> S["MCP de inversiones :8769<br/>(red interna)"]
    A -- "HTTPS" --> L["API de Anthropic<br/>Sonnet 5.5"]
    G -- "MCP + OAuth" --> I["MCP de IOL"]
```

| Pieza | Dueño | Carpeta | Puerto | Expuesto a internet |
|---|---|---|---|---|
| IOL Gateway | Matías | `mcpeers/gateway/` | 8766 | Sí, detrás de Caddy |
| Agente de inversiones | Alejo | `mcpeers/agent/` | 8768 | **No** |
| MCP de inversiones | Matías | `mcpeers/inversiones/` | 8769 | **No** |

Reglas que valen para todos:
- **El agente nunca habla con IOL**, ni por MCP ni por la API REST: todo dato de mercado y toda orden pasan por el Gateway.
- **La autonomía la define la persona al firmar** cada estrategia. Si la firma como autónoma, el Gateway ejecuta las órdenes de esa estrategia que entren en su mandato sin pedir aprobación. Si es manual, el agente igual pide la orden: el Gateway la deja pendiente y se la manda a la persona por **Telegram** para aprobarla o rechazarla.
- **Los números los calcula el código**; Sonnet solo interpreta pedidos y redacta explicaciones.

## 1. El agente expone A2A (lo llama el Gateway)

A2A 1.0 sobre JSON-RPC, en `http://<host>:8768/`.

- `GET /.well-known/agent-card.json`: Agent Card con `name`, `description`, `version`, `supportedInterfaces` (`protocolBinding: "JSONRPC"`, `protocolVersion: "1.0"`), `capabilities`, `defaultInputModes`, `defaultOutputModes` y `skills`.
- `POST /` con `SendMessage` y `GetTask`. El mensaje trae `metadata.skill` y una parte `data`. La respuesta es una `Task` con `status.state` (`TASK_STATE_COMPLETED` o `TASK_STATE_FAILED`, con el motivo en `status.message`) y los resultados en `artifacts[].parts[].data`.
- Autenticación: header `Authorization: Bearer <GATEWAY_AGENT_TOKEN>` (el mismo token en las dos direcciones). Sin token válido, error JSON-RPC.

| Skill | `data` de entrada | Artifact de salida |
|---|---|---|
| `interpretar_estrategia` | `{"usuario": str, "pedido": str, "hoy": "AAAA-MM-DD", "anterior": estrategia \| null, "correccion": str \| null}` | `estrategia`: la primera estrategia válida según el schema del punto 3; `estrategias`: todas (una por activo); `firmas`: `[{firma_id, descripcion}]`, una por estrategia. Si falta un dato (por ejemplo cuándo operar), la `Task` queda en `TASK_STATE_INPUT_REQUIRED` con la pregunta para la persona en `status.message`, y no se pide ninguna firma |
| `evaluar_ahora` | `{"hoy": "AAAA-MM-DD", "usuario": str \| null}` (con `usuario` evalúa solo los mandatos de esa persona) | `evaluacion`: `{"lineas": [str]}`, qué evaluó y qué pidió |
| `generar_vista` (etapa 2) | `{"pedido": str}` | `a2ui`: lista de mensajes A2UI con el catálogo que define el Gateway |

## 2. El Gateway expone al agente (MCP)

URL interna `http://gateway:8766/mcp` (en local `http://127.0.0.1:8766/mcp`), header `Authorization: Bearer <GATEWAY_AGENT_TOKEN>`. El token solo vale desde la red interna. El agente ve las tools de lectura de IOL (con sus schemas reales: `get_asset_quote(symbol, market, term)`, `get_price_history(symbol, market, from_date, to_date)`, `get_balance`, `get_portfolio`, etc.) y estas propias:

| Tool | Entrada | Salida |
|---|---|---|
| `pedir_firma` | `{"pedido": str, "estrategia": estrategia, "usuario": str}` (el `usuario` que vino en `interpretar_estrategia`) | `{"firma_id": str}`. La persona ve la tarjeta en Claude y firma o rechaza |
| `mandatos_vigentes` | `{}` | `{"mandatos": [{"mandato_id", "usuario", "estrategia", "huella", "autonoma", "vence", "firmado"}]}`. Solo los firmados y no vencidos |
| `orden_de_estrategia` | `{"mandato_id": str, "orden": {"asset", "market", "side", "type", "settlement_term", "quantity" o "amount", "limit_price"}, "razones": [str]}` | `{"resultado": "ejecutada" \| "pendiente" \| "bloqueada", "detalle": str, "pedido": str \| null}` |
| `avisar` | `{"mandato_id": str, "razones": [str], "grafico": objeto \| null}` | `{"ok": true}` |

**Usuarios.** Cada persona tiene un `username` (lo elige al conectar el conector) y su propia conexión con IOL. Los mandatos, firmas, pedidos y avisos guardan el `usuario`. Para leer datos de IOL en nombre de un mandato, el agente manda el header `X-Usuario: <username del mandato>` junto con su Bearer; `orden_de_estrategia` y `avisar` usan el dueño del mandato, sin header. Sin `X-Usuario`, el Gateway no sabe a qué cuenta de IOL ir y responde que no está conectada.

**Gráficos.** Cuando una estrategia se cumple, el agente pide `datos_grafico`, lee esos datos del Gateway, arma el `grafico` con `armar_grafico` y lo manda en `avisar` y en `orden_de_estrategia` (campo opcional). El Gateway lo dibuja como imagen y lo manda por Telegram; si falta o falla, el aviso sale igual, como texto.

`orden_de_estrategia` valida la orden contra **la copia firmada** del mandato (no contra lo que diga el agente) y contra las reglas Cedar.

## 3. El MCP de inversiones (lo usa el agente)

URL interna `http://inversiones:8769/mcp` (en local `http://127.0.0.1:8769/mcp`). No tiene acceso a IOL: los datos de mercado se los pasa el agente.

| Tool | Entrada | Salida |
|---|---|---|
| `schema_estrategia` | `{}` | El JSON Schema de una estrategia (para `output_config.format` de Sonnet) |
| `validar_estrategia` | `{"estrategia": dict}` | `{"valida": bool, "errores": [str], "descripcion": [str]}` |
| `datos_necesarios` | `{"estrategia": dict, "hoy": str}` | `{"llamadas": [{"tool": str, "args": dict}]}`: qué pedirle al Gateway para evaluarla |
| `datos_grafico` | `{"estrategia": dict, "hoy": str}` | `{"llamadas": [...]}`: cotización, historial del activo y cartera para dibujar el aviso |
| `armar_grafico` | `{"estrategia": dict, "datos": {...}, "hoy": str}` | `{"grafico": {titulo, subtitulo, serie: {nombre, moneda, puntos: [[AAAA-MM-DD, precio]]}, lineas: [{nombre, valor}], compra: número \| null, metricas: [{titulo, valor}]} \| null}`. Los números los calcula el código |
| `evaluar_estrategia` | `{"estrategia": dict, "datos": {"<tool>:<args en JSON>": respuesta}, "hoy": str}` (el MCP normaliza la clave: sirve la de `datos_necesarios` o cualquier JSON con las mismas claves) | `{"dispara": bool, "razones": [str], "orden": orden \| null, "nota": str}` |
| `listar_estrategias` / `guardar_borrador` | | Borradores del agente (lo firmado vive en el Gateway) |

**Schema de una estrategia (v1):**

```json
{
  "nombre": "SPY en baja",
  "activo": "SPY", "mercado": "BCBA", "lado": "buy",
  "dia_semana": 0,
  "dias_semana": [],
  "condiciones": [
    {"tipo": "variacion_semanal", "activo": "SPYD", "operador": "menor", "umbral_pct": 0},
    {"tipo": "media_movil", "activo": "SPY", "operador": "mayor", "semanas": 200}
  ],
  "monto": {"tipo": "pct_saldo", "valor": 10},
  "mandato": {"activos": ["SPY"], "tope_orden_ars": 150000, "tope_diario_ars": 300000,
              "solo_limite": true, "vence": "2027-03-31", "autonoma": true},
  "supuestos": ["Se usa SPYD para medir la semana en dólares"]
}
```

Tipos de condición: `variacion_semanal`, `media_movil`, `variacion_desde_compra`, `brecha_dolar_implicito` (arbitraje). Tipos de monto: `pct_saldo`, `cantidad`, `ars`. `dia_semana`: 0 = lunes … 6 = domingo, o `null`. `dias_semana`: lista de esos días para operar varios (opcional en estrategias viejas; vacía = sin restricción). Hace falta al menos una condición o un día en cualquiera de los dos campos. Una estrategia opera un solo activo: un pedido con varios activos se convierte en varias estrategias.

**Quién valida qué.** El MCP de inversiones es dueño de las reglas de una estrategia (`validar_estrategia`). El agente las usa para decidir si pide la firma o le hace una pregunta a la persona; no las relaja ni las inventa. El Gateway las vuelve a aplicar en `pedir_firma` (si no es válida, no hay firma) y valida cada orden contra la copia firmada: es la última barrera, no la que redacta las preguntas.

## 4. El ciclo del agente

```mermaid
sequenceDiagram
    participant A as Agente
    participant G as IOL Gateway
    participant S as MCP de inversiones
    loop cada CADA segundos
        A->>G: mandatos_vigentes
        loop por cada mandato
            A->>S: datos_necesarios(estrategia)
            A->>G: lecturas de IOL (cotizaciones, historial, saldo)
            A->>S: evaluar_estrategia(estrategia, datos)
            alt dispara
                A->>G: orden_de_estrategia
                Note over G: autónoma y dentro del mandato → se ejecuta<br/>manual → queda pendiente y llega por Telegram
            else no se puede armar la orden
                A->>G: avisar
            end
        end
    end
```

Cada estrategia se evalúa a lo sumo una vez por día (o cuando el Gateway pide `evaluar_ahora`). Si el Gateway responde que la cuenta de IOL no está conectada, el agente espera y reintenta: no falla.

## 5. Variables

| Variable | Quién | Para qué |
|---|---|---|
| `GATEWAY_AGENT_TOKEN` | Gateway y agente | Autenticación en las dos direcciones (SSM `/mcpeers/GATEWAY_AGENT_TOKEN`) |
| `GATEWAY_URL` | agente | `http://gateway:8766/mcp` |
| `AGENT_URL` | Gateway | `http://agent:8768/` |
| `INVERSIONES_URL` | agente | `http://inversiones:8769/mcp` |
| `ANTHROPIC_API_KEY` | agente | Sonnet 5.5 (SSM `/mcpeers/ANTHROPIC_API_KEY`) |
| `AGENT_EVERY` | agente | Segundos entre ciclos (por defecto 60) |
