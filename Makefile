.PHONY: test up down clean eval eval-mock obs demo real-up real-down real-smoke workflows logs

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

workflows:       ## regenerate n8n/workflows/*.json from tools/build_workflows.py
	python3 tools/build_workflows.py

logs:
	docker compose -p raiin --profile test --profile real logs -f
