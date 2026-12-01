.PHONY: check test up down reproduce

check:
	python -m compileall -q src tests
	pytest -q

test:
	pytest -q

up:
	docker compose -f deploy/docker-compose.yml up -d --build

down:
	docker compose -f deploy/docker-compose.yml down

reproduce:
	python -m encstore.bench.ring_sim
	python -m encstore.bench.runner --mode replication --scenario S0 --files 50
	python -m encstore.bench.runner --mode erasure --scenario S0 --files 50
