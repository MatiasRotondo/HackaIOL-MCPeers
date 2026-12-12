PROFILE ?= iam-projects
REGION ?= us-east-1
AWS = aws --profile $(PROFILE) --region $(REGION)
ACCOUNT = $(shell aws --profile $(PROFILE) sts get-caller-identity --query Account --output text)
BUCKET = mcpeers-tfstate-$(ACCOUNT)
REPO = $(shell terraform output -raw ecr_repository 2>/dev/null)
INSTANCE = $(shell terraform output -raw instance_id 2>/dev/null)

.PHONY: help bootstrap init secrets plan apply deploy url logs reporte verificar destroy limpiar

help: ## Lista los comandos de infra
	@grep -E '^[a-z-]+:.*## ' Makefile | awk -F ':.*## ' '{printf "  %-10s %s\n", $$1, $$2}'

bootstrap: ## Crea el bucket del estado de Terraform (una sola vez)
	@$(AWS) s3api head-bucket --bucket $(BUCKET) 2>/dev/null || $(AWS) s3api create-bucket --bucket $(BUCKET) >/dev/null
	$(AWS) s3api put-bucket-versioning --bucket $(BUCKET) --versioning-configuration Status=Enabled
	$(AWS) s3api put-public-access-block --bucket $(BUCKET) --public-access-block-configuration BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
	$(AWS) s3api put-bucket-encryption --bucket $(BUCKET) --server-side-encryption-configuration '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}'
	$(AWS) s3api put-bucket-tagging --bucket $(BUCKET) --tagging 'TagSet=[{Key=project,Value=mcpeers},{Key=event,Value=hackaiol-2026}]'
	@echo "Bucket del estado: $(BUCKET)"

init: ## Inicializa Terraform con el estado en S3
	terraform init -input=false -reconfigure -backend-config="bucket=$(BUCKET)" -backend-config="profile=$(PROFILE)"

secrets: ## Carga ANTHROPIC_API_KEY (de ../.env) y genera MCP_TOKEN en SSM Parameter Store
	@set -a; . ../.env; set +a; test -n "$$ANTHROPIC_API_KEY" || { echo "Falta ANTHROPIC_API_KEY en ../.env"; exit 1; }; \
	$(AWS) ssm put-parameter --name /mcpeers/ANTHROPIC_API_KEY --type SecureString --overwrite --value "$$ANTHROPIC_API_KEY" >/dev/null
	@$(AWS) ssm get-parameter --name /mcpeers/MCP_TOKEN >/dev/null 2>&1 || $(AWS) ssm put-parameter --name /mcpeers/MCP_TOKEN --type SecureString --value "$$(openssl rand -hex 16)" >/dev/null
	@for p in ANTHROPIC_API_KEY MCP_TOKEN; do $(AWS) ssm add-tags-to-resource --resource-type Parameter --resource-id /mcpeers/$$p --tags Key=project,Value=mcpeers Key=event,Value=hackaiol-2026; done
	@echo "Secretos cargados en /mcpeers/*"

plan: ## Muestra qué va a crear o cambiar Terraform
	terraform plan -input=false

apply: ## Crea o actualiza la infraestructura
	terraform apply -input=false

deploy: ## Buildea la imagen arm64, la sube a ECR y reinicia los contenedores en la EC2
	$(AWS) ecr get-login-password | docker login --username AWS --password-stdin $(ACCOUNT).dkr.ecr.$(REGION).amazonaws.com
	docker buildx build --platform linux/arm64 -f ../deploy/Dockerfile -t $(REPO):latest --push ..
	$(AWS) ssm send-command --instance-ids $(INSTANCE) --document-name AWS-RunShellScript --comment "mcpeers deploy" --parameters commands="/opt/mcpeers/refresh.sh" --query Command.CommandId --output text
	@echo "Deploy enviado. Seguilo con: make logs"

url: ## Muestra la URL para el conector de Claude Desktop
	@echo "$$(terraform output -raw url)/$$($(AWS) ssm get-parameter --name /mcpeers/MCP_TOKEN --with-decryption --query Parameter.Value --output text)/mcp"

logs: ## Estado y últimas líneas de los logs de los contenedores
	@id=$$($(AWS) ssm send-command --instance-ids $(INSTANCE) --document-name AWS-RunShellScript --parameters commands="cd /opt/mcpeers && docker compose ps && docker compose logs --tail 40" --query Command.CommandId --output text); \
	sleep 5; $(AWS) ssm get-command-invocation --command-id $$id --instance-id $(INSTANCE) --query StandardOutputContent --output text

reporte: ## Reporte de gastos y de recursos vivos (guarda una copia en reportes/)
	python3 reporte_gastos.py --profile $(PROFILE) --region $(REGION)

verificar: ## Lista los recursos que todavía tienen el tag project=mcpeers
	$(AWS) resourcegroupstaggingapi get-resources --tag-filters Key=project,Values=mcpeers --query "ResourceTagMappingList[].ResourceARN" --output text | tr "\t" "\n"

destroy: ## Borra toda la infraestructura del proyecto (no toca nada de otros proyectos)
	terraform destroy -input=false

limpiar: ## Después de destroy: borra los secretos y el bucket del estado
	-$(AWS) ssm delete-parameters --names /mcpeers/ANTHROPIC_API_KEY /mcpeers/MCP_TOKEN
	$(AWS) s3api delete-objects --bucket $(BUCKET) --delete "$$($(AWS) s3api list-object-versions --bucket $(BUCKET) --query '{Objects: [Versions, DeleteMarkers][][].{Key: Key, VersionId: VersionId}}' --output json)" >/dev/null || true
	$(AWS) s3api delete-bucket --bucket $(BUCKET)
	@echo "Listo: no queda nada del proyecto en AWS. Verificalo con: make verificar"
