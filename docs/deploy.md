# Deploy en AWS

El Gateway queda publicado en **https://mcpeers.summifai.net** para conectarlo a Claude Desktop.

## Cómo está armado

```mermaid
flowchart LR
    C["Claude Desktop"] -- "HTTPS" --> CA
    subgraph EC2["EC2 t4g.small · VPC propia · sin SSH"]
        CA["Caddy<br/>Let's Encrypt · ruta secreta"] --> G["IOL Gateway<br/>(mock en proceso)"]
        V[("estado en /data")]
    end
    G --- V
    EC2 -. "imagen" .- ECR["ECR mcpeers-gateway"]
    EC2 -. "secretos" .- SSM["SSM /mcpeers/*"]
    DNS["mcpeers.summifai.net"] --> EC2
```

| Recurso | Para qué | USD/hora |
|---|---|---|
| EC2 t4g.small (ARM, 2 GiB) | Corre Caddy y el Gateway con Docker Compose | 0,0168 |
| IP elástica | IP fija para el DNS | 0,0050 |
| Disco gp3 de 16 GB | Sistema y estado | ~0,0018 |
| VPC, subred, security group, rol IAM | Red y permisos propios, aislados de otros proyectos | 0 |
| ECR, registro DNS, parámetros SSM, bucket del estado | Imagen, dominio, secretos y estado de Terraform | centavos |

**Total: unos USD 0,57 por día.** Todo lleva el tag `project=mcpeers` y vive en la cuenta `iam-projects` (us-east-1), sin usar ni modificar recursos de otros proyectos. La única excepción es el registro `mcpeers` dentro de la zona `summifai.net`.

## Requisitos

- AWS CLI con el perfil `iam-projects`, Terraform 1.10 o más y Docker con buildx.
- `ANTHROPIC_API_KEY` en el `.env` de la raíz del repo.

## Pasos (la primera vez)

```bash
cd infra
make bootstrap   # bucket del estado de Terraform
make init
make secrets     # ANTHROPIC_API_KEY y un MCP_TOKEN aleatorio en SSM
make plan        # revisar qué se va a crear
make apply       # crea VPC, EC2, IP, ECR, DNS (unos 3 minutos)
make deploy      # build arm64, push a ECR y arranque de los contenedores
make url         # la URL para Claude Desktop
```

Los certificados de Let's Encrypt salen solos la primera vez que entra un pedido; puede tardar un minuto.

## Conectar Claude Desktop

**Settings → Connectors → Add custom connector**, con la URL que imprime `make url`: `https://mcpeers.summifai.net/<token>/mcp`.

El token hace de clave: sin él, Caddy responde 404. No lo compartas.

## Después de cada cambio de código

```bash
cd infra && make deploy && make logs
```

## Apagar

Ver [`apagar-aws.md`](apagar-aws.md).
