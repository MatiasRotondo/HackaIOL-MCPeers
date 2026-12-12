SHELL := /bin/bash
PROFILE ?= iam-projects
REGION ?= us-east-1
AWS = aws --profile $(PROFILE) --region $(REGION)
ACCOUNT = $(shell aws --profile $(PROFILE) sts get-caller-identity --query Account --output text)
BUCKET = mcpeers-tfstate-$(ACCOUNT)
REGISTRY = $(ACCOUNT).dkr.ecr.$(REGION).amazonaws.com
APP_REPO = $(shell terraform output -raw app_repository 2>/dev/null)
CADDY_REPO = $(shell terraform output -raw caddy_repository 2>/dev/null)
INSTANCE = $(shell terraform output -raw instance_id 2>/dev/null)
TAG = $(shell git rev-parse --short HEAD)
TAGS = Key=project,Value=mcpeers Key=event,Value=hackaiol-2026

.PHONY: help bootstrap init secrets config secreto rotar-token plan apply deploy url dashboard logs shell reporte verificar destroy limpiar

help: ## Lista los comandos de infra
	@grep -E '^[a-z-]+:.*## ' Makefile | awk -F ':.*## ' '{printf "  %-12s %s\n", $$1, $$2}'

bootstrap: ## Crea el bucket del estado de Terraform (privado, cifrado, versionado y solo TLS)
	@$(AWS) s3api head-bucket --bucket $(BUCKET) 2>/dev/null || $(AWS) s3api create-bucket --bucket $(BUCKET) >/dev/null
	$(AWS) s3api put-bucket-versioning --bucket $(BUCKET) --versioning-configuration Status=Enabled
	$(AWS) s3api put-public-access-block --bucket $(BUCKET) --public-access-block-configuration BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
	$(AWS) s3api put-bucket-encryption --bucket $(BUCKET) --server-side-encryption-configuration '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"},"BucketKeyEnabled":true}]}'
	$(AWS) s3api put-bucket-ownership-controls --bucket $(BUCKET) --ownership-controls 'Rules=[{ObjectOwnership=BucketOwnerEnforced}]'
	$(AWS) s3api put-bucket-policy --bucket $(BUCKET) --policy '{"Version":"2012-10-17","Statement":[{"Sid":"SoloTLS","Effect":"Deny","Principal":"*","Action":"s3:*","Resource":["arn:aws:s3:::$(BUCKET)","arn:aws:s3:::$(BUCKET)/*"],"Condition":{"Bool":{"aws:SecureTransport":"false"}}}]}'
	$(AWS) s3api put-bucket-tagging --bucket $(BUCKET) --tagging 'TagSet=[{Key=project,Value=mcpeers},{Key=event,Value=hackaiol-2026}]'
	@echo "Bucket del estado: $(BUCKET)"

init: ## Inicializa Terraform con el estado en S3
	terraform init -input=false -reconfigure -backend-config="bucket=$(BUCKET)" -backend-config="profile=$(PROFILE)"

secrets: ## Genera MCP_TOKEN, GATEWAY_SECRET_KEY y GATEWAY_AGENT_TOKEN si no existen, y carga ANTHROPIC_API_KEY si está en ../.env
	@for p in MCP_TOKEN GATEWAY_SECRET_KEY GATEWAY_AGENT_TOKEN; do \
		$(AWS) ssm get-parameter --name /mcpeers/$$p >/dev/null 2>&1 || \
		$(AWS) ssm put-parameter --name /mcpeers/$$p --type SecureString --value "$$(openssl rand -hex 32)" >/dev/null; \
		$(AWS) ssm add-tags-to-resource --resource-type Parameter --resource-id /mcpeers/$$p --tags $(TAGS); \
	done
	@key=$$( [ -f ../.env ] && sed -n 's/^ANTHROPIC_API_KEY=//p' ../.env ); \
	if [ -n "$$key" ]; then \
		$(AWS) ssm put-parameter --name /mcpeers/ANTHROPIC_API_KEY --type SecureString --overwrite --value "$$key" >/dev/null; \
		$(AWS) ssm add-tags-to-resource --resource-type Parameter --resource-id /mcpeers/ANTHROPIC_API_KEY --tags $(TAGS); \
	else echo "Sin ANTHROPIC_API_KEY en ../.env: el Gateway no la necesita; cargala con make secreto KEY=ANTHROPIC_API_KEY cuando sume el agente"; fi
	@echo "Secretos cargados en /mcpeers/*"

config: ## Guarda un valor de configuración no secreto (KEY=IOL_TARGET VALUE=sandbox)
	@test -n "$(KEY)" -a -n "$(VALUE)" || { echo "Uso: make config KEY=IOL_TARGET VALUE=sandbox"; exit 1; }
	@[[ "$(KEY)" =~ ^[A-Z][A-Z0-9_]*$$ ]] || { echo "KEY es el nombre del parámetro en mayúsculas (por ejemplo IOL_USERNAME); el valor se escribe después"; exit 1; }
	$(AWS) ssm put-parameter --name /mcpeers/$(KEY) --type String --overwrite --value "$(VALUE)" >/dev/null
	@$(AWS) ssm add-tags-to-resource --resource-type Parameter --resource-id /mcpeers/$(KEY) --tags $(TAGS)
	@echo "/mcpeers/$(KEY) guardado. Aplicalo con: make deploy"

secreto: ## Guarda un secreto sin que quede en el historial (KEY=IOL_PASSWORD; lo pide por teclado)
	@test -n "$(KEY)" || { echo "Uso: make secreto KEY=IOL_PASSWORD"; exit 1; }
	@[[ "$(KEY)" =~ ^[A-Z][A-Z0-9_]*$$ ]] || { echo "KEY es el nombre del parámetro en mayúsculas (por ejemplo IOL_USERNAME); el valor se escribe después"; exit 1; }
	@read -rsp "Valor de $(KEY): " value; echo; \
	test -n "$$value" || { echo "Valor vacío: no se guardó nada"; exit 1; }; \
	$(AWS) ssm put-parameter --name /mcpeers/$(KEY) --type SecureString --overwrite --value "$$value" >/dev/null
	@$(AWS) ssm add-tags-to-resource --resource-type Parameter --resource-id /mcpeers/$(KEY) --tags $(TAGS)
	@echo "/mcpeers/$(KEY) guardado. Aplicalo con: make deploy"

rotar-token: ## Cambia el token de la URL (hay que reconectar el conector de Claude Desktop)
	$(AWS) ssm put-parameter --name /mcpeers/MCP_TOKEN --type SecureString --overwrite --value "$$(openssl rand -hex 32)" >/dev/null
	@echo "Token nuevo. Aplicalo con: make deploy && make url"

plan: ## Muestra qué va a crear o cambiar Terraform
	terraform plan -input=false

apply: ## Crea o actualiza la infraestructura
	terraform apply -input=false

deploy: ## Buildea las imágenes arm64, las sube a ECR (escaneadas) y reinicia los contenedores
	$(AWS) ecr get-login-password | docker login --username AWS --password-stdin $(REGISTRY)
	docker buildx build --platform linux/arm64 -f ../deploy/Dockerfile -t $(APP_REPO):latest -t $(APP_REPO):$(TAG) --push ..
	docker buildx build --platform linux/arm64 -f ../deploy/caddy.Dockerfile -t $(CADDY_REPO):latest -t $(CADDY_REPO):$(TAG) --push ..
	$(AWS) ssm send-command --instance-ids $(INSTANCE) --document-name AWS-RunShellScript --comment "mcpeers deploy $(TAG)" --parameters commands="flock /run/mcpeers-deploy.lock /opt/mcpeers/refresh.sh" --query Command.CommandId --output text
	@echo "Deploy $(TAG) enviado. Seguilo con: make logs"

url: ## Muestra la URL para el conector de Claude Desktop
	@access=$$($(AWS) ssm get-parameter --name /mcpeers/ACCESS --query Parameter.Value --output text 2>/dev/null || echo token); \
	if [ "$$access" = "oauth" ]; then echo "$$(terraform output -raw url)/mcp"; \
	else echo "$$(terraform output -raw url)/$$($(AWS) ssm get-parameter --name /mcpeers/MCP_TOKEN --with-decryption --query Parameter.Value --output text)/mcp"; fi

dashboard: ## Muestra la URL del dashboard de trading (requiere COMPOSE_PROFILES=trading)
	@echo "$$(terraform output -raw url)/dashboard/"

logs: ## Estado de los contenedores y últimas líneas de logs (también en CloudWatch /mcpeers/app)
	@id=$$($(AWS) ssm send-command --instance-ids $(INSTANCE) --document-name AWS-RunShellScript --parameters '{"commands":["cd /opt/mcpeers && docker compose --env-file .env ps -a && docker compose --env-file .env logs --no-log-prefix --tail 25 gateway 2>&1"]}' --query Command.CommandId --output text); \
	sleep 5; $(AWS) ssm get-command-invocation --command-id $$id --instance-id $(INSTANCE) --query StandardOutputContent --output text

shell: ## Abre una terminal en la instancia por SSM (sin SSH)
	$(AWS) ssm start-session --target $(INSTANCE)

reporte: ## Reporte de gastos y de recursos vivos (guarda una copia en reportes/)
	python3 reporte_gastos.py --profile $(PROFILE) --region $(REGION)

verificar: ## Lista los recursos que todavía tienen el tag project=mcpeers
	$(AWS) resourcegroupstaggingapi get-resources --tag-filters Key=project,Values=mcpeers --query "ResourceTagMappingList[].ResourceARN" --output text | tr "\t" "\n"

destroy: ## Borra toda la infraestructura del proyecto (no toca nada de otros proyectos)
	terraform destroy -input=false

limpiar: ## Después de destroy: borra los parámetros /mcpeers/* y el bucket del estado
	@names=$$($(AWS) ssm get-parameters-by-path --path /mcpeers --query "Parameters[].Name" --output text); \
	if [ -n "$$names" ]; then $(AWS) ssm delete-parameters --names $$names >/dev/null; fi
	$(AWS) s3api delete-objects --bucket $(BUCKET) --delete "$$($(AWS) s3api list-object-versions --bucket $(BUCKET) --query '{Objects: [Versions, DeleteMarkers][][].{Key: Key, VersionId: VersionId}}' --output json)" >/dev/null || true
	$(AWS) s3api delete-bucket --bucket $(BUCKET)
	@echo "Listo: no queda nada del proyecto en AWS. Verificalo con: make verificar"
