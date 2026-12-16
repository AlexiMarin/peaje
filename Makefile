-include config.local.mk
export CLOUDFLARE_API_TOKEN

STAGE ?= dev
PROFILE ?=
TAG ?= latest
TF_DIR = infra/terraform
REGION ?= mx-central-1
# Credentials come from the CLI: a profile that assumes a role cannot use the STS of an opt-in region.
CREDENTIALS = $(if $(PROFILE),eval "$$(aws configure export-credentials --profile $(PROFILE) --format env)" &&,)
TF = $(CREDENTIALS) terraform -chdir=$(TF_DIR)
AWS = $(CREDENTIALS) aws --region $(REGION)
SSM_PATH = /peaje/$(STAGE)
COMPOSE = docker compose -f deploy/local/docker-compose.yml --env-file deploy/local/.env

.PHONY: install test lint demo images local-up local-down local-logs tf-init plan apply destroy secrets outputs web ticket exit entrada salida pluma

install:
	uv sync

test:
	uv run pytest -q

lint:
	uv run ruff check backend
	$(TF) fmt -check -recursive
	$(TF) validate

# Static demo of the whole flow (no server code, no dependencies): http://127.0.0.1:8000
demo:
	python3 -m http.server --bind 127.0.0.1 --directory demo 8000

# --- Local network (production layout) ------------------------------------------------------

images:
	docker build --target core  -t peaje-core:$(TAG)  backend
	docker build --target pagos -t peaje-pagos:$(TAG) backend

local-up: images
	$(COMPOSE) up -d --wait

local-down:
	$(COMPOSE) down

local-logs:
	$(COMPOSE) logs -f

# --- AWS (hackathon demo) -------------------------------------------------------------------

tf-init:
	$(TF) init

plan:
	$(TF) plan -var stage=$(STAGE)

apply:
	$(TF) apply -var stage=$(STAGE)

destroy:
	$(TF) destroy -var stage=$(STAGE)

# Saves the pey API key and webhook secret in SSM (SecureString); they never touch the Terraform state.
secrets:
	@read -s -p "API key de pey (sk_live_...): " key && echo && \
	$(AWS) ssm put-parameter --type SecureString --overwrite --name $(SSM_PATH)/pey-api-key --value "$$key" > /dev/null
	@read -s -p "Webhook secret de pey (whsec_...): " secret && echo && \
	$(AWS) ssm put-parameter --type SecureString --overwrite --name $(SSM_PATH)/pey-webhook-secret --value "$$secret" > /dev/null
	@echo "Guardados en $(SSM_PATH). Se aplican en máximo 5 minutos (caché de la Lambda)."

outputs:
	$(TF) output

# Uploads the landing (demo/) and clears the CloudFront cache.
web:
	$(AWS) s3 sync demo "s3://$$($(TF) output -raw web_bucket)" --delete --exclude README.md --exclude '*.DS_Store' \
		--cache-control "public, max-age=300"
	$(AWS) cloudfront create-invalidation --paths '/*' \
		--distribution-id "$$($(TF) output -raw web_distribution_id)" --query Invalidation.Status --output text
	@$(TF) output -raw web_url; echo

# Entry station: issues a ticket and prints the URL for the QR.
ticket:
	@curl -sS -X POST "$$($(TF) output -raw core_url)/tickets" \
		-H "Authorization: Bearer $$($(TF) output -raw station_key)" \
		-d '{"stationId":"entrada-1"}'; echo

# Exit station: make exit QR=<url del boleto>
exit:
	@curl -sS -X POST "$$($(TF) output -raw core_url)/exit" \
		-H "Authorization: Bearer $$($(TF) output -raw station_key)" \
		-d '{"qr":"$(QR)","stationId":"salida-1"}'; echo

# --- Laptop station: prints the QR, reads it with the camera and moves the barrier (ESP32 over USB) ---

STATION = CORE_URL="$$($(TF) output -raw core_url)" STATION_KEY="$$($(TF) output -raw station_key)" \
	uv run --script estacion/estacion.py

# make entrada N=10 issues several tickets
entrada:
	@$(STATION) entrada -n $(or $(N),1)

# make salida ARGS=--sin-pluma reads tickets without a barrier; ARGS='--pluma-url URL' uses a networked controller
salida:
	@$(STATION) salida $(ARGS)

# Uploads the firmware: make pluma PUERTO=/dev/cu.usbserial-0001
pluma:
	arduino-cli compile --upload --fqbn esp32:esp32:esp32 --port $(PUERTO) esp32-poc/pluma
