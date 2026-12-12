# Deploy en AWS

El Gateway queda publicado en **https://mcpeers.summifai.net** para conectarlo a Claude Desktop. Vive en la cuenta `iam-projects` (us-east-1), aislado: VPC, red, permisos, repositorios y logs propios, todo con el tag `project=mcpeers`. Lo único que se agrega a algo existente son dos registros (`A` y `CAA`) en la zona `summifai.net`.

## Arquitectura

```mermaid
flowchart LR
    C["Claude Desktop"] -- "HTTPS 443" --> CA
    subgraph VPC["VPC propia · entrada solo 443 · salida solo 443 · sin SSH"]
        subgraph EC2["EC2 t4g.small ARM · disco cifrado · IMDSv2"]
            CA["Caddy<br/>TLS Let's Encrypt · rate limit<br/>headers de seguridad"] --> G["IOL Gateway"]
            G <-- "A2A con token<br/>(red interna)" --> A["Agente de inversiones<br/>sin puertos"]
            A --> I["MCP de inversiones<br/>sin puertos"]
            W["Worker (opcional)<br/>sin puertos"]
            V[("/data<br/>estado y tokens")]
        end
    end
    G --- V
    G -- "HTTPS + OAuth" --> IOL["IOL (cuenta de prueba)"]
    G -- "aprobaciones (polling)" --> T["Telegram"]
    A -- "HTTPS" --> AN["Claude API"]
    EC2 -. "imágenes escaneadas" .- ECR["ECR mcpeers-app / mcpeers-caddy"]
    EC2 -. "secretos cifrados" .- SSM["SSM /mcpeers/*"]
    EC2 -. "logs 7 días" .- CW["CloudWatch /mcpeers/app"]
```

## Seguridad

| Capa | Qué hay |
|---|---|
| **Red** | Entrada: solo 443. Salida: solo 443. Sin SSH: se entra con `make shell` (SSM Session Manager). El security group por defecto de la VPC queda sin reglas. Flow logs de lo rechazado |
| **TLS** | Let's Encrypt por TLS-ALPN (el puerto 80 queda cerrado), HSTS y registro CAA que solo autoriza a Let's Encrypt |
| **Borde** | Caddy: 300 pedidos por minuto por IP, cuerpo de hasta 2 MB, headers de seguridad y logs **sin URIs ni credenciales** |
| **Acceso al MCP** | Modo `token` (por defecto): el MCP solo responde en `/<token>/mcp`. Modo `oauth`: Caddy pasa todo y el Gateway exige OAuth |
| **Contenedores** | Sin root (uid 10001), sistema de archivos de solo lectura, sin capabilities, `no-new-privileges`, límites de memoria y procesos |
| **Instancia** | IMDSv2 con hop limit 1: los contenedores **no** pueden leer las credenciales del rol. Parches de seguridad al arrancar. Recuperación automática si falla el hardware |
| **Permisos** | El rol solo puede bajar sus dos imágenes, leer `/mcpeers/*` y escribir en su grupo de logs |
| **Secretos** | SSM Parameter Store cifrado; nunca en el repo, en la imagen ni en el estado de Terraform. `make secreto` los pide por teclado. Cada contenedor recibe solo los suyos: la clave de Anthropic solo el agente, la de Telegram y la de cifrado solo el Gateway |
| **Agente** | Sin puertos públicos. Su token solo vale en la red interna: el Gateway lo rechaza si el pedido trae `X-Forwarded-For`, y Caddy siempre lo agrega |
| **Imágenes** | Build en dos etapas y escaneo de vulnerabilidades en cada push a ECR |
| **Estado de Terraform** | Bucket privado, cifrado, versionado y que solo acepta TLS |

## Costos

| Recurso | USD/hora |
|---|---|
| EC2 t4g.small | 0,0168 |
| IP elástica | 0,0050 |
| Disco gp3 16 GB | ~0,0018 |
| Alarma, logs, ECR, DNS, SSM, S3 | centavos por día |

**Total: unos USD 0,57 por día.** Con `alert_email` en Terraform se crea un presupuesto de USD 20 con aviso por mail.

## Primera vez

Requisitos: AWS CLI con el perfil `iam-projects`, Terraform 1.10 o más, Docker con buildx y `ANTHROPIC_API_KEY` en el `.env` de la raíz.

```bash
cd infra
make bootstrap    # bucket del estado
make init
make secrets      # MCP_TOKEN, GATEWAY_SECRET_KEY, GATEWAY_AGENT_TOKEN y ANTHROPIC_API_KEY en SSM
make plan         # revisar
make apply        # crea la infra (~3 min)
make deploy       # build arm64, push a ECR y arranque
make url          # URL para Claude Desktop
```

## Configuración

Cada valor es un parámetro en `/mcpeers/*`. Cada contenedor recibe solo las variables que lista en `deploy/docker-compose.yml`: una variable nueva hay que sumarla ahí. Después de cambiar algo, `make deploy`.

```bash
make config KEY=IOL_TARGET VALUE=real          # mock | sandbox | real
make config KEY=IOL_MCP_URL VALUE=https://...
make secreto KEY=IOL_PASSWORD                  # lo pide por teclado
make config KEY=ACCESS VALUE=oauth             # cuando el Gateway exija OAuth
make config KEY=WORKER_EVENTS_URL VALUE=https://...   # activa el worker
```

**Variables que reciben siempre los contenedores:** `GATEWAY_PUBLIC_URL=https://mcpeers.summifai.net`, `GATEWAY_PUBLIC_HOST`, `GATEWAY_STATE=/data` y `GATEWAY_SECRET_KEY` (para cifrar los tokens guardados). El código solo puede escribir en `/data` y `/tmp`.

## Telegram (aprobaciones)

El Gateway manda las órdenes y firmas pendientes al chat de la persona y lee los botones por polling: no hace falta webhook ni ruta nueva.

1. Crear el bot con @BotFather y poner `TELEGRAM_BOT_TOKEN` en el `.env` de la raíz.
2. `make telegram` (en la raíz) vincula tu chat con un código y devuelve el `TELEGRAM_CHAT_ID`.
3. Cargarlos y deployar:

```bash
make secreto KEY=TELEGRAM_BOT_TOKEN
make config KEY=TELEGRAM_CHAT_ID VALUE=<id>
make deploy
```

Un bot admite un solo lector: con el Gateway deployado, no corras el Gateway local con el mismo token.

## Bot de trading y dashboard (opcional)

Son tres contenedores con el perfil `trading`, así que no arrancan si no se activa ese perfil:

- **`trading`:** el bot (`trading.aggressive`).
- **`trading-exporter`:** pasa los datos a SQLite.
- **`grafana`:** el dashboard.

El bot y el exportador usan la misma imagen que el Gateway y comparten el volumen `trading`. Grafana lo monta en solo lectura. Grafana no publica puertos: Caddy lo sirve en `https://mcpeers.summifai.net/<DASHBOARD_TOKEN>/dashboard/`, con acceso anónimo de solo lectura.

**En el deploy, el bot arranca en simulación** (`TRADING_DRY_RUN=1` por defecto):

- lee precios, calcula señales y registra en el dashboard lo que haría ("🧪 Simulación: compraría…");
- **no manda ni cancela órdenes**, aunque estén `IOL_LIVE=1` y `TRADING_AUTONOMOUS=1`.

Para que opere de verdad: `make config KEY=TRADING_DRY_RUN VALUE=0` y `make deploy`.

```bash
make secrets                                   # genera DASHBOARD_TOKEN si falta
make config KEY=IOL_API_URL VALUE=https://api.iolinversiones.com
make secreto KEY=IOL_USERNAME
make secreto KEY=IOL_PASSWORD
make config KEY=IOL_LIVE VALUE=1               # SOLO con el OK explícito del equipo
make config KEY=TRADING_AUTONOMOUS VALUE=1     # el bot opera sin aprobación por orden (decisión 24)
make config KEY=COMPOSE_PROFILES VALUE=trading
make deploy
make dashboard                                 # URL del dashboard
```

**Cuidados:**

- **Una sola instancia que opere.** Con `TRADING_DRY_RUN=0`, antes de deployar hay que apagar el bot local: al arrancar, el bot cancela todas las órdenes pendientes de la cuenta, y dos bots en paralelo duplican las compras. En simulación puede convivir con el bot local.
- **Límite de pedidos:** los dos bots usan la misma cuenta, así que comparten el límite de pedidos de la API. Si el bot local empieza a recibir 429, conviene espaciar el ciclo del deployado, por ejemplo con `make config KEY=TRADING_CYCLE_S VALUE=20`.
- **Horario:** el bot corre con hora de Buenos Aires. Termina a las 16:58 y no se reinicia (`restart: on-failure`).
- **Sin las variables:** sin `IOL_LIVE=1` y `TRADING_AUTONOMOUS=1`, el bot igual arranca y cancela las órdenes pendientes, pero falla en la primera orden que intenta mandar. El exportador y el dashboard solo leen.
- **Con el worker:** `refresh.sh` agrega `COMPOSE_PROFILES=worker` al final del `.env` cuando hay `WORKER_EVENTS_URL`, y esa línea pisa a `trading`. Para usar los dos hay que cambiar esa línea en `infra/user_data.sh.tftpl` por `worker,trading`.
- **Comprobar que anda:** `make logs` muestra el estado de los contenedores. Además, `make dashboard` tiene que abrir el dashboard con datos.

## Pasar a la cuenta de prueba de IOL (OAuth)

El Gateway es servidor OAuth para Claude Desktop y cliente OAuth de IOL (diseño B). Con `IOL_TARGET=mock` el OAuth queda apagado y se usa el modo `token`.

```bash
make config KEY=IOL_TARGET VALUE=real
make config KEY=ACCESS VALUE=oauth       # Caddy reenvía todas las rutas al Gateway
make config KEY=IOL_LIVE VALUE=1         # SOLO con el OK explícito del equipo: habilita órdenes en la cuenta de prueba
make config KEY=GATEWAY_RESPETAR_HORARIO VALUE=0   # el sábado del demo no hay mercado: sin esto, la regla horario bloquea toda orden
make deploy
```

Caddy reenvía sin reescribir: `/.well-known/oauth-authorization-server`, `/.well-known/oauth-protected-resource/mcp`, `/authorize`, `/token`, `/register`, `/revoke`, `/oauth/callback` y `/mcp`. El callback que el Gateway registra en IOL es `https://mcpeers.summifai.net/oauth/callback`, por registro dinámico.

Verificado en local con el contenedor endurecido y Caddy en modo `oauth`: el issuer sale como `https://mcpeers.summifai.net`, `/mcp` sin token responde `401` con `resource_metadata`, el registro dinámico funciona y el estado se escribe solo en `/data`.

Para volver al mock: `make config KEY=IOL_TARGET VALUE=mock`, `make config KEY=ACCESS VALUE=token` y `make deploy`.

## Conectar Claude Desktop

**Settings → Connectors → Add custom connector** con la URL de `make url`:
- modo `token`: `https://mcpeers.summifai.net/<token>/mcp`;
- modo `oauth`: `https://mcpeers.summifai.net/mcp`. Claude Desktop abre el login del Gateway, que encadena el login de IOL.

## Día a día

```bash
make deploy && make logs   # después de cada cambio
make shell                 # terminal en la instancia
make rotar-token           # si se filtró la URL
```

## Apagar

Ver [`apagar-aws.md`](apagar-aws.md).
