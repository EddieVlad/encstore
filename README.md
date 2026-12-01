# EncStore

**Replication vs. erasure coding for encrypted cloud storage under failure injection.**

Client-side-encrypted storage (the server only ever sees ciphertext and opaque
search tokens) with two pluggable redundancy strategies — 3x replication
(R=3, W=2) and erasure coding (k=3, m=2) — compared under node, zone, and
network failures. Both strategies tolerate 2 node losses for reads and 1 for
writes, so the comparison is fair.

## Quick start (local)

```bash
docker compose -f deploy/docker-compose.yml up -d --build
# register the 5 nodes with the coordinator (works on Windows/macOS/Linux)
python scripts/register_nodes.py

pip install -e .
encstore register alice 'choose-a-password'
echo "cloud storage failure test" > demo.txt
encstore upload alice 'choose-a-password' demo.txt --mode erasure
encstore search alice 'choose-a-password' cloud
```

## Tests

```bash
pip install -e '.[dev]'
pytest
```

## Experiments

```bash
python -m encstore.bench.runner --mode replication --scenario S0 --files 50
python -m encstore.bench.runner --mode erasure    --scenario S0 --files 50
python -m encstore.bench.ring_sim
```

Raw results land in `results/raw/<run_id>/` with config and git commit hash.
See `docs/experiments.md` for S0–S9 and `docs/AWS_DEPLOYMENT.md` for AWS.

## Layout

- `src/encstore/client/` — all cryptography (PBKDF2 + HKDF + AES-256-GCM, HMAC keyword tokens), API client, CLI
- `src/encstore/coordinator/` — FastAPI coordinator, Postgres/SQLite metadata, redundancy strategies, repair
- `src/encstore/node/` — dumb blob-store storage nodes
- `src/encstore/bench/` — workload, fault drivers, metrics, cost model, scenarios
- `deploy/` — Docker Compose and Terraform (AWS)

## Honest limitations

- The coordinator and its database are a single point of failure; fault
  tolerance applies to the storage tier.
- Deterministic search tokens leak search/access patterns. See
  `docs/threat-model.md` — do not claim stronger security than that.
- Single-shot encryption up to 64 MB; exact single-keyword search only.
