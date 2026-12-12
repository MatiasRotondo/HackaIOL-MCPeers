# Apagar todo al final de la hackatón

Son 4 pasos y unos 10 minutos. Borra **solo** lo del proyecto: Terraform conoce únicamente sus recursos, así que no puede tocar nada de ViTa ni de SummifAI.

## 1. Reporte de gastos (antes de borrar)

```bash
cd infra
make reporte
```

Muestra las horas que estuvo prendida la instancia, el gasto estimado, el gasto real según Cost Explorer (si ya hay datos) y los recursos que siguen vivos. Guarda una copia en `infra/reportes/`.

## 2. Borrar la infraestructura

```bash
make destroy
```

Confirmá con `yes`. Borra la EC2 y su disco, la IP elástica, los registros `A` y `CAA` de `mcpeers.summifai.net`, los dos repositorios de ECR con sus imágenes, los grupos de logs, la alarma, el presupuesto (si se creó), los roles de IAM, el security group, los flow logs, la subred y la VPC.

## 3. Borrar los secretos y el estado

```bash
make limpiar
```

Borra **todos** los parámetros `/mcpeers/*` de SSM (secretos y configuración) y el bucket del estado de Terraform, con todas sus versiones.

## 4. Verificar que no quedó nada

```bash
make verificar
aws --profile iam-projects route53 list-resource-record-sets --hosted-zone-id "$(aws --profile iam-projects route53 list-hosted-zones-by-name --dns-name summifai.net --query 'HostedZones[0].Id' --output text)" --query "ResourceRecordSets[?Name=='mcpeers.summifai.net.']"
```

`make verificar` no tiene que listar nada. Puede mostrar recursos recién borrados durante unos minutos. La consulta de Route53 tiene que devolver `[]`.

## Gasto real, al otro día

Cost Explorer tarda hasta 24 horas en mostrar los datos. Al día siguiente, desde `infra/`:

```bash
make reporte
```

Esta vez la sección "Gasto real" muestra lo que cobró AWS por servicio. Si sigue vacía, activá el tag `project` en **Billing → Cost allocation tags** y esperá otro día. El script intenta activarlo solo. Cada consulta a Cost Explorer cuesta USD 0,01.

**Referencia:** si queda prendido todo el sábado, son unos USD 0,57. Un mes entero, unos USD 17.
