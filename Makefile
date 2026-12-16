-include config.local.mk

STAGE ?= dev
PROFILE ?=
TAG ?= latest
TF_DIR = infra/terraform
TF = terraform -chdir=$(TF_DIR)
AWS = aws $(if $(PROFILE),--profile $(PROFILE),)
SSM_PATH = /peaje/$(STAGE)
COMPOSE = docker compose -f deploy/local/docker-compose.yml --env-file deploy/local/.env

.PHONY: install test lint demo images local-up local-down local-logs tf-init plan apply destroy secrets outputs ticket exit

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
