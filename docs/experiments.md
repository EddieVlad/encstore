# Experiments

Research question: for client-side-encrypted cloud storage, how do 3x
replication and erasure coding compare in availability, repair cost, latency,
storage overhead, and monetary cost under node, zone, and network failures?

Hypotheses H1–H6 (overhead 3.0x vs ~1.67x; matched availability; erasure
repair traffic higher; erasure read latency higher; ring moves ~1/(N+1);
encryption overhead small) are tested by scenarios S0–S9 in
`src/encstore/bench/scenarios/`.

## Running a scenario

```bash
docker compose -f deploy/docker-compose.yml up -d --build
# register nodes (see README), then:
python -m encstore.bench.runner --mode replication --scenario S0 --files 50
python -m encstore.bench.runner --mode erasure    --scenario S0 --files 50
```

For fault scenarios, inject the fault mid-run with the Docker driver
(`encstore.bench.faults.docker_driver`: `docker stop`, `tc netem` latency,
wipe) and log the fault timestamp. Repetitions: 10 per scenario per mode
locally, 5 on AWS. Randomize which node is hit (seeded) except for zone loss.

## Automated local runs

`scripts/run_experiments.py` automates the local process: clean Docker reset,
node registration, benchmark start, timed fault injection, repair, node
restoration, and a JSONL manifest at `results/automated_manifest.jsonl` with
fault timestamps, per-operation success counts, latency summaries, and repair
statistics. It supports S0–S8; S9 elasticity is covered by the ring
simulation.

```bash
python scripts/run_experiments.py --dry-run
python scripts/run_experiments.py --scenarios S0,S1,S2,S3,S4 --modes replication,erasure --reps 10 --files 200
```

The default reset deletes local EncStore Docker volumes between runs so
repair statistics are not contaminated by files from earlier runs. Use
`--no-reset` only for quick smoke tests.

## Analysing results

After the runs finish, generate report-ready tables and charts:

```bash
pip install -e ".[analysis]"
python scripts/analyze_results.py
```

Outputs are written to `results/analysis/`: per-run and aggregate CSVs,
replication-vs-erasure comparisons with Mann-Whitney U p-values, a Markdown
report summary, and PNG charts when matplotlib is available.

## Metrics

Availability per 5s window; p50/p95/p99 latency per operation and phase; time
to detect; time to repair (fault → all files `complete`); repair bytes read /
written; storage overhead; fraction of data moved on elasticity (vs 1/(N+1)
and modulo placement in `ring_sim.py`); encryption overhead vs plaintext
baselines. Report medians with 95% bootstrap confidence intervals and
Mann-Whitney U for strategy comparisons. A negative or mixed result is valid —
report whatever is measured.

## Reproducibility

Every run writes `results/raw/<run_id>/` with the config, seed, git commit
hash, and raw `events.jsonl`. No hand-edited numbers.
