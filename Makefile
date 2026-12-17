.PHONY: test up down clean real-up real-down real-smoke workflows logs

test:            ## full acceptance run from a clean stack, writes reports/acceptance.md
	./scripts/test.sh

up:              ## start n8n + mocks (test profile)
	docker compose -p raiin --profile test up -d --wait

down:            ## stop all containers (keeps volumes)
	docker compose -p raiin --profile test --profile real down

clean:           ## stop all containers and delete the n8n volumes (they are rebuilt from the repo on start)
	docker compose -p raiin --profile test --profile real down -v

real-up:         ## start n8n against the endpoints in .env
	docker compose -p raiin --profile real up -d --wait

real-down:
	docker compose -p raiin --profile real down

real-smoke:      ## submit 3 synthetic leads through the real model, writes reports/real-smoke.md
	python3 scripts/real_smoke.py

workflows:       ## regenerate n8n/workflows/*.json from tools/build_workflows.py
	python3 tools/build_workflows.py

logs:
	docker compose -p raiin --profile test --profile real logs -f
