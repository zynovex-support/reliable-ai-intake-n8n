.PHONY: test up down clean eval eval-mock obs demo real-sheets-check real-hubspot-smoke real-up real-down real-smoke workflows logs

test:            ## full acceptance run from a clean stack, writes reports/acceptance.md
	./scripts/test.sh

up:              ## start n8n + mocks (test profile)
	docker compose -p raiin --profile test up -d --wait

down:            ## stop all containers (keeps volumes)
	docker compose -p raiin --profile test --profile real --profile obs down

clean:           ## stop all containers and delete the n8n volumes (they are rebuilt from the repo on start)
	docker compose -p raiin --profile test --profile real --profile obs down -v

real-up:         ## start n8n against the endpoints in .env
	docker compose -p raiin --profile real up -d --wait

real-down:
	docker compose -p raiin --profile real down

real-smoke:      ## submit 3 synthetic leads through the real model, writes reports/real-smoke.md
	python3 scripts/real_smoke.py

eval:            ## evaluate both real models from .env on the golden set; fails below eval/thresholds.json
	python3 scripts/evaluate.py --mode real --gate

eval-mock:       ## same pipeline against the deterministic mock model (needs `make up`); used in CI
	python3 scripts/evaluate.py --mode mock --gate

obs:             ## test stack + OpenTelemetry collector + Jaeger (http://localhost:16686)
	N8N_OTEL_ENABLED=true OTEL_LEAD_SPAN_ENDPOINT=http://otel-collector:4318/v1/traces \
	  docker compose -p raiin --profile test --profile obs up -d --wait

demo:            ## seed the walkthrough scenario (normal, duplicate, injection, fallback, approval, DLQ, replay)
	python3 scripts/demo.py

real-sheets-check: ## key scenarios against the real Google Sheet in .env (needs GOOGLE_SA_KEY_FILE)
	@test -n "$(GOOGLE_SA_KEY_FILE)" || (echo "set GOOGLE_SA_KEY_FILE=/path/to/service-account.json"; exit 2)
	GOOGLE_SA_KEY_FILE="$(GOOGLE_SA_KEY_FILE)" python3 scripts/real_integrations.py --crm sheets

real-hubspot-smoke: ## same scenarios against real HubSpot; HUBSPOT_ENV_FILE holds HUBSPOT_TOKEN=<private app token>
	@test -n "$(HUBSPOT_ENV_FILE)" || (echo "set HUBSPOT_ENV_FILE=/path/to/file with HUBSPOT_TOKEN=..."; exit 2)
	@set -a; . "$(HUBSPOT_ENV_FILE)"; set +a; \
	  export HUBSPOT_ACCESS_TOKEN="$$HUBSPOT_TOKEN" HUBSPOT_BASE_URL="$${HUBSPOT_BASE_URL:-https://api.hubapi.com}" CRM_TARGET=hubspot; \
	  export HUBSPOT_PROPERTY_MODE="$${HUBSPOT_PROPERTY_MODE:-$$(python3 scripts/real_integrations.py --crm hubspot --probe-hubspot-mode)}"; \
	  echo "HubSpot property mode: $$HUBSPOT_PROPERTY_MODE"; \
	  docker compose -p raiin --profile real up -d --wait --wait-timeout 300 --force-recreate n8n-real >/dev/null && \
	  python3 scripts/real_integrations.py --crm hubspot; rc=$$?; \
	  unset HUBSPOT_ACCESS_TOKEN HUBSPOT_BASE_URL CRM_TARGET HUBSPOT_PROPERTY_MODE; \
	  docker compose -p raiin --profile real up -d --wait --wait-timeout 300 --force-recreate n8n-real >/dev/null; \
	  exit $$rc

workflows:       ## regenerate n8n/workflows/*.json from tools/build_workflows.py
	python3 tools/build_workflows.py

logs:
	docker compose -p raiin --profile test --profile real logs -f
