# PROJECT BLUEPRINT: EncStore

**Replication vs. Erasure Coding for Encrypted Cloud Storage under Failure Injection**

This document is the single source of truth for an AI coding agent (e.g. Claude Code) building the project end to end. Read it fully before writing any code. Work phase by phase. Do not start a phase until the previous phase's acceptance criteria pass.

---

## 0. How the agent must work

1. **Phase discipline.** Complete phases in order (Section 13). After each phase: run the tests, commit, and write a 5-line summary in `docs/PROGRESS.md` (what was built, what was verified, known gaps).
2. **Tests first for anything with a clear contract** (crypto, hash ring, erasure coding, placement). Never mark a phase done with failing or skipped tests.
3. **Never touch AWS without approval.** Phases 0-8 run entirely locally (Docker Compose). Before any `terraform apply`, any boto3 call that creates/stops/terminates resources, or anything that costs money, stop and ask the human for explicit confirmation. Always end AWS sessions with `terraform destroy` unless told otherwise.
4. **Security hygiene.** Never log or commit passwords, derived keys, tokens, or `.env` files. Add secrets paths to `.gitignore`. The coordinator and nodes must never receive the password, any derived key (other than the auth key), plaintext, plaintext file names, or raw keywords.
5. **Reproducibility.** Every experiment takes a YAML config and a random seed, and writes raw results plus the config and git commit hash into `results/raw/<run_id>/`. No hand-edited numbers.
6. **Ask when ambiguous.** If something in Section 15 (open questions) blocks you, ask the human; otherwise use the stated default and record the assumption in `docs/DECISIONS.md`.
7. **Keep scope tight.** Anything not in this document that doesn't serve the research question (Section 1) is out of scope. Stretch items are marked **[STRETCH]**; do them only after all core phases pass.

---

## 1. Research framing

**Research question.** For client-side-encrypted cloud storage, how do 3x replication and erasure coding compare in availability, repair cost, latency, storage overhead, and monetary cost under node, zone, and network failures?

**Hypotheses (falsifiable).**
- **H1 (overhead):** Erasure coding (k=3, m=2) cuts storage overhead from 3.0x to ~1.67x.
- **H2 (availability):** With matched fault tolerance (both survive 2 node losses for reads and 1 for writes), the two schemes show equivalent availability in failure scenarios up to the tolerated limit, and both degrade beyond it.
- **H3 (repair cost):** Erasure coding needs more network traffic and time to repair a lost node (reads k shards to rebuild one) than replication (copies one replica).
- **H4 (latency):** Erasure-coded reads have higher median and tail latency than replicated reads, especially under a slow node.
- **H5 (elasticity):** Consistent hashing with virtual nodes moves ~1/(N+1) of data when adding a node, versus ~N/(N+1) for modulo placement.
- **H6 (encryption cost):** Client-side encryption plus tokenized search adds small, measurable overhead to upload time and index size, and search latency stays close to a plaintext-index baseline.

A negative or mixed result is valid. Report whatever is measured.

**Contributions to claim in the final report.** (1) Open-source platform for encrypted storage with pluggable redundancy strategies. (2) Reproducible failure-injection harness. (3) Empirical comparison with a cost model. (4) Design guidance.

---

## 2. System overview

```
 +-----------+  ciphertext + opaque tokens   +-------------------+   shards/replicas   +-----------+
 |  Client   | ----------------------------> |   Coordinator     | ------------------> | Node A    |
 | (CLI/lib) | <---------------------------- | (FastAPI, state-  | <------------------ | Node B    |
 | encrypt / |   ciphertext, enc. metadata   |  less + Postgres) |                     | Node C    |
 | tokenize  |                               |  ring, strategies,|                     | Node D    |
 +-----------+                               |  repair, health   |                     | Node E    |
                                             +-------------------+                     +-----------+
                                                      |                                  (zones 1-3)
                                                      v
                                              Postgres: files, index, placement, nodes
```

- **Client** does all cryptography. Server sees only ciphertext, encrypted names, opaque tokens.
- **Coordinator** is a stateless FastAPI service. It holds metadata and the encrypted search index in Postgres, runs the redundancy strategy (replication or erasure coding) over ciphertext, tracks node health, and runs repair.
- **Storage nodes** are dumb blob stores with a disk directory and an HTTP API. Each has a `zone` label.
- **Known limitation (document it):** the coordinator and its database are a single point of failure. Fault tolerance in this project applies to the storage tier. **[STRETCH]** Phase 10 adds a second coordinator.

---

## 3. Technology choices (defaults)

| Concern | Choice |
|---|---|
| Language | Python 3.11+ |
| Web framework | FastAPI + uvicorn |
| HTTP client | httpx (async) |
| Database | PostgreSQL 16 (SQLite allowed for unit tests) via SQLAlchemy 2.x |
| Crypto | `cryptography` library only (PBKDF2HMAC, HKDF, AESGCM, hmac). No hand-rolled primitives. |
| Erasure coding | `zfec` (fast, systematic Reed-Solomon). Fallback: `reedsolo`. |
| CLI | typer |
| Config | pydantic-settings + YAML |
| Tests | pytest, pytest-asyncio, hypothesis (for property tests) |
| Analysis | pandas, numpy, scipy, matplotlib |
| Containers | Docker, Docker Compose |
| IaC | Terraform (AWS provider) |
| AWS SDK | boto3 |
| Lint/format | ruff, black, mypy (strict on `common/` and `client/crypto.py`) |

---

## 4. Repository layout

```
encstore/
  README.md
  pyproject.toml
  .gitignore
  docs/
    PROGRESS.md  DECISIONS.md  architecture.md  threat-model.md
    api.md  experiments.md  report/   (report outline + figures)
  src/encstore/
    common/    config.py  models.py  hashring.py  ids.py  logging.py  checksums.py
    client/    crypto.py  keywords.py  api.py  cli.py
    coordinator/
      main.py  db.py  schemas.py  auth.py
      routes_files.py  routes_search.py  routes_admin.py
      placement.py  membership.py  health.py  repair.py  gateway.py
      strategies/  base.py  replication.py  erasure.py
    node/      main.py  store.py
    bench/
      workload.py  runner.py  metrics.py  analyze.py  plots.py
      cost_model.py  ring_sim.py  baselines.py
      faults/  base.py  docker_driver.py  aws_driver.py
      scenarios/  *.yaml
  tests/       unit/  integration/  property/
  deploy/
    docker-compose.yml  Dockerfile.coordinator  Dockerfile.node
    terraform/  (main.tf, variables.tf, outputs.tf, modules/)
    scripts/    (bootstrap_node.sh, collect_results.sh)
  results/     raw/  processed/  figures/
```

---

## 5. Cryptographic design (client)

**Key derivation.**
- `master = PBKDF2-HMAC-SHA256(password, user_salt, iterations=600_000, dklen=32)`. `user_salt` is random 16 bytes, stored on the coordinator (public), fetched at login. Make iterations configurable (tests use a low value).
- Derive independent 32-byte keys via HKDF-SHA256 from `master`, each with a distinct `info` string:
  - `k_enc` = `"encstore/enc/v1"` (file contents)
  - `k_name` = `"encstore/name/v1"` (file names and metadata)
  - `k_search` = `"encstore/search/v1"` (keyword tokens)
  - `k_auth` = `"encstore/auth/v1"` (login credential sent to server)
- The server stores only a hash of `k_auth` (SHA-256 of `k_auth` with a per-user server salt). The password and the other three keys never leave the client.

**Encryption.**
- AES-256-GCM, random 96-bit nonce per encryption, never reused.
- Blob format: `version(1B) | nonce(12B) | ciphertext | tag(16B)`.
- Associated data (AAD) = `file_id` bytes, binding the ciphertext to its identity so the server cannot swap blobs between files.
- File names and small metadata are encrypted the same way with `k_name`.
- Files are encrypted in one shot up to a configurable max (default 64 MB). **[STRETCH]** chunked streaming encryption.

**Keyword tokens.**
- Extraction: lowercase, split on non-alphanumerics, drop stopwords and tokens shorter than 3 chars, dedupe per file. Plain-text formats only (`.txt`, `.md`, `.csv`, `.log`); others index file-name words only.
- Token = `HMAC-SHA256(k_search, keyword).hex()`.
- Search: client tokenizes the query word the same way and sends the token.
- Document the leakage honestly in `docs/threat-model.md`: deterministic tokens leak search pattern (same query repeats), access pattern (which files match), and keyword frequency distribution. Do not claim stronger security than this.

**Client-side integrity.** Verify the GCM tag on every download. Authentication failure is a hard error and must be reported to the user and logged by the bench as `integrity_failure`.

---

## 6. Data model (Postgres)

```
users(user_id PK, kdf_salt, kdf_iters, auth_hash, server_salt, created_at)

files(file_id PK, owner_id FK, enc_name BYTEA, enc_meta BYTEA, size_cipher BIGINT,
      checksum_cipher TEXT, mode TEXT CHECK(mode IN ('replication','erasure')),
      params JSONB,           -- e.g. {"r":3,"w":2} or {"k":3,"m":2}
      state TEXT,             -- 'complete' | 'degraded' | 'repairing' | 'lost'
      created_at)

index_entries(owner_id, token TEXT, file_id FK, PRIMARY KEY(owner_id, token, file_id))
  -- index on (owner_id, token)

placements(file_id FK, unit_idx INT,      -- replica number or shard index
           node_id FK, status TEXT,       -- 'ok' | 'missing' | 'suspect'
           checksum TEXT, PRIMARY KEY(file_id, unit_idx))

nodes(node_id PK, url, zone TEXT, status TEXT, -- 'up' | 'down' | 'draining' | 'removed'
      last_seen, vnodes INT)

repair_events(id PK, started_at, finished_at, trigger TEXT, units_repaired INT,
              bytes_read BIGINT, bytes_written BIGINT, mode TEXT)
```

The `placements` table is the source of truth for what should exist where. The ring decides where *new* data goes; `placements` records where data *is*.

---

## 7. APIs

**Coordinator** (all `/v1/*` except register/params/login require `Authorization: Bearer <session_token>`).

| Method & path | Purpose |
|---|---|
| `POST /v1/auth/register` | `{user_id, kdf_salt, kdf_iters, auth_key}` |
| `GET /v1/auth/params/{user_id}` | returns `kdf_salt`, `kdf_iters` |
| `POST /v1/auth/login` | `{user_id, auth_key}` returns session token |
| `POST /v1/files` | multipart: JSON `{file_id, enc_name, enc_meta, tokens[]}` + blob. Returns `{file_id, mode, acks, state}` |
| `GET /v1/files/{file_id}` | returns blob; metadata in headers/JSON part |
| `GET /v1/files` | list own files (enc_name, enc_meta, size) |
| `DELETE /v1/files/{file_id}` | delete file, index entries, and units |
| `POST /v1/search` | `{token}` returns `[{file_id, enc_name, enc_meta}]` |
| `GET /admin/nodes` | node list and health |
| `POST /admin/nodes` | add node `{node_id, url, zone}` (triggers rebalance) |
| `DELETE /admin/nodes/{id}?drain=true` | remove node (drain first if flagged) |
| `GET /admin/ring` | ring layout summary |
| `POST /admin/repair/run` | trigger repair; `GET /admin/repair/status` |
| `GET /admin/health` | coordinator health |

Optional request header `X-Storage-Mode: replication|erasure` (admin/bench only) overrides the default mode, so both strategies can be run against the same cluster.

**Storage node.**

| Method & path | Purpose |
|---|---|
| `PUT /blobs/{key}` | store bytes; header `X-Checksum` (sha256); idempotent |
| `GET /blobs/{key}` | return bytes |
| `HEAD /blobs/{key}` | exists + size + checksum |
| `DELETE /blobs/{key}` | delete |
| `GET /blobs` | list `{key, size, checksum}` (paginated) |
| `GET /health` | `{status, zone, used_bytes, node_id}` |

Blob keys: replication → `"{file_id}.r{idx}"`; erasure → `"{file_id}.s{idx}"`. Each shard stored with a small header: `{file_id, idx, k, m, orig_len, checksum}`.

---

## 8. Core distributed-systems design

### 8.1 Consistent hash ring
- Ring position of a key = first 8 bytes of `SHA-256(file_id)` as an unsigned int.
- Each node owns `vnodes` points (default 128): position = hash of `"{node_id}#{i}"`.
- `walk(key)` yields distinct nodes clockwise from the key.
- **Zone-aware selection:** first pass picks nodes from distinct zones until the required count is met or zones are exhausted; second pass fills remaining slots with any unused node. For 5 nodes in 3 zones (2/2/1), 3 replicas land in 3 different zones.
- Only `up` nodes are eligible for *new* placements. Existing placements on `down` nodes stay recorded and get repaired.

### 8.2 Replication strategy (baseline)
- Parameters: `R=3`, `W=2`.
- **Write:** send the ciphertext to R nodes in parallel; return success once ≥W ack (with checksum match). Remaining writes continue in the background; any unit not acknowledged gets `status='missing'` and the file is `degraded` (queued for repair). If <W ack: fail with 503 and clean up partial writes.
- **Read:** shuffle the replica list, try sequentially with a per-node timeout (default 2 s), verify the checksum, return the first good copy. Skip `down` nodes immediately; failed attempts feed the health tracker.
- **Tolerance:** reads survive up to 2 node failures; writes survive 1 (with 5 nodes).

### 8.3 Erasure-coding strategy
- Parameters: `k=3`, `m=2` (5 shards total, systematic Reed-Solomon via zfec). Configurable.
- Encode the **ciphertext blob** (coordinator never sees plaintext). Pad to a multiple of k; store `orig_len` in the shard header.
- Place shard *i* on the *i*-th distinct node in the zone-aware ring walk (5 nodes → one shard per node).
- **Write quorum:** success when ≥ `k+1` (=4) shards are acknowledged. Fewer than that → 503 and cleanup.
- **Read:** request shards in parallel from all up nodes (or k+1 to trim tail latency; make this a config flag `read_fanout`), decode from the first k valid shards, verify the whole-blob checksum.
- **Tolerance:** reads survive 2 node failures; writes survive 1. This deliberately matches replication so the comparison is fair.

### 8.4 Strategy interface

```python
class RedundancyStrategy(Protocol):
    async def write(self, file_id: str, blob: bytes, nodes: NodePool) -> WriteResult
    async def read(self, file_id: str, placements: list[Placement], nodes: NodePool) -> bytes
    async def repair(self, file_id: str, placements: list[Placement], nodes: NodePool) -> RepairResult
    def overhead(self) -> float          # 3.0 or 1.667
    def min_units_for_read(self) -> int  # 1 or k
    def write_quorum(self) -> int        # W or k+1
```
`RepairResult` must report `bytes_read`, `bytes_written`, `units_repaired`, `duration_s`. These feed H3.

### 8.5 Health, membership, repair
- **Health checker:** every 2 s poll `GET /health` on each node; mark `down` after 3 consecutive failures (configurable), `up` after 2 consecutive successes. Log state transitions with timestamps (needed for time-to-detect).
- **Repair loop:** runs periodically (default 10 s) and on demand. For each file with missing or suspect units whose target node is `down` or whose unit doesn't exist: pick a new target node via the ring (zone-aware, excluding nodes already holding units of that file), then
  - replication: copy from a healthy replica;
  - erasure: fetch any k shards, reconstruct the missing shard(s), write to the new node.
  Throttle with a concurrency limit (config) so repair doesn't starve foreground traffic. Update `placements`, set file state back to `complete` when fully redundant.
- **Recovery of a returning node (data intact):** reconcile via `GET /blobs`; keep existing valid units, delete extras that exceed redundancy, and avoid unnecessary copying.
- **Add node:** add to ring, then migrate only files whose ideal placement changed. Record `objects_moved / objects_total` and bytes moved.
- **Remove node (drain):** mark `draining`, move its units elsewhere, then mark `removed`.
- **Scrubbing (optional):** periodically verify checksums of stored units to detect silent corruption.

---

## 9. Experiments

### 9.1 Cluster configuration
- 5 storage nodes, zones: `z1: n1,n2 | z2: n3,n4 | z3: n5`.
- 1 coordinator, 1 Postgres (container locally; same host or small RDS on AWS).
- Both strategies run on the same cluster, selected via `X-Storage-Mode`, with separate datasets so they don't interfere.

### 9.2 Workload (`bench/workload.py`)
- Dataset: N=500 files (configurable). Size mix default: 50% 64 KB, 40% 1 MB, 10% 8 MB. Content: random text for searchable keywords drawn from a Zipf distribution over a fixed vocabulary (so search results are non-trivial). **[STRETCH]** also run on the 20 Newsgroups corpus.
- Request mix (open-loop, constant arrival rate, default 10 req/s): 70% download, 20% upload, 10% search.
- Phases per run: `warmup (60 s) → steady baseline (120 s) → fault injected → observation (180 s) → recovery/repair until full redundancy (up to 600 s)`. All durations configurable.
- Every request logs: timestamp, operation, mode, size, status, latency, error type, `integrity_failure` flag, nodes contacted.

### 9.3 Scenarios (`bench/scenarios/*.yaml`)

| ID | Fault | Expected outcome |
|---|---|---|
| S0 | None (baseline) | Reference latency and throughput |
| S1 | 1 node crash | Reads and writes continue; degraded state repaired |
| S2 | 2 nodes crash | Reads continue; writes fail for new objects (quorum lost) |
| S3 | 3 nodes crash | Reads fail for some objects (beyond tolerance) |
| S4 | Whole-zone loss (z1 or z2: 2 nodes) | Same as S2; shows zone-aware placement effect |
| S5 | One slow node (+100 ms, then +300 ms latency) | Tail-latency impact per strategy |
| S6 | Partition: coordinator cannot reach 1 node (then 2) | Behaves like crash from coordinator view; node later returns |
| S7 | Crashed node returns with data intact | Reconciliation cost |
| S8 | Node permanently lost, empty replacement added | Full repair traffic and time |
| S9 | Elasticity: add 6th node; then gracefully remove one | Fraction of data moved |
| S10 | Silent corruption of a stored unit **[STRETCH]** | Detection and healing |

Repetitions: 10 per scenario per mode locally; 5 on AWS (cost). Randomize which node is hit (seeded) except where a specific zone is required.

### 9.4 Fault drivers (`bench/faults/`)
Abstract `FaultDriver` with: `crash(node)`, `restore(node)`, `add_latency(node, ms)`, `clear_latency(node)`, `partition(node)`, `heal(node)`, `corrupt_unit(node, key)`, `wipe(node)`, `add_node(...)`.
- `docker_driver`: `docker stop/start/rm`, `tc qdisc ... netem delay` via `docker exec` (container needs `NET_ADMIN`), `iptables` for partitions.
- `aws_driver`: boto3 `stop_instances/start_instances`, SSH or SSM commands for `tc` and `iptables`. Requires explicit human approval and an `--i-understand-costs` flag.
- Every fault action is logged with a timestamp to `events.jsonl` so plots can overlay fault markers.

### 9.5 Metrics (`bench/metrics.py`, `analyze.py`)
- **Availability:** per 5 s window, successful requests / total; overall and during-fault values.
- **Latency:** p50, p95, p99 per operation and per phase.
- **Time to detect:** fault timestamp → node marked `down`.
- **Time to repair (MTTR):** fault timestamp → file state fully `complete` again (all files).
- **Repair traffic:** bytes read and written during repair, per scenario (from `repair_events`).
- **Storage overhead:** total bytes on nodes / total ciphertext bytes (expect ~3.0 vs ~1.67).
- **Data moved on elasticity (S9):** fraction of objects and bytes; compare against 1/(N+1) and against modulo placement from `ring_sim.py`.
- **Encryption overhead (H6):** upload time and index size for encrypted vs plaintext baseline; search latency for token lookup vs plaintext inverted index (`baselines.py`).
- **Statistics:** report medians with 95% bootstrap confidence intervals; use Mann-Whitney U for strategy comparisons; state sample sizes. Plots: latency CDFs, availability timelines with fault markers, repair traffic bars, overhead bars, elasticity bars.

### 9.6 Baselines (`bench/baselines.py`, `bench/ring_sim.py`)
- **B1:** plaintext inverted-index search (no encryption) for search latency and index size.
- **B2:** modulo placement (`hash(key) % N`) simulation vs consistent hashing for data movement when N changes. Pure computation, many N values and key counts.
- **B3 (optional):** S3 as an alternative store for a latency reference.

### 9.7 Cost model (`bench/cost_model.py`)
- Inputs from `config/prices.yaml`: block-storage $/GB-month, instance $/hour, cross-AZ data transfer $/GB, repair events per month, data size (GB), growth.
- Output: monthly cost for replication vs erasure at several data sizes, split into storage, compute, and transfer (repair and foreground).
- **Important:** prices in the file are placeholders. Mark them `# VERIFY against current AWS pricing before using in the report` and have the human fill in verified numbers with the date retrieved. Never invent prices.
- Combine with measured repair traffic from S1/S8 to estimate transfer cost.

---

## 10. Deployment

### 10.1 Local (Phases 0-8)
`docker compose up` brings up: Postgres, coordinator, 5 nodes (zone label via env var), and a `bench` container or host-run bench. Nodes mount named volumes so "crash and return with data" (S7) and "wipe" (S8) are testable.

### 10.2 AWS (Phase 9, approval-gated)
Terraform creates, in one region:
- VPC with 3 subnets in 3 availability zones, internet gateway, restrictive security groups (node ports open only to the coordinator; SSH only from the human's IP).
- 5 × `t3.micro` storage-node instances across the 3 AZs (tags: `Project=encstore`, `Zone=...`), with user-data that installs Docker and runs the node container.
- 1 coordinator instance (`t3.small` or `t3.micro`) running the coordinator and Postgres containers. **[STRETCH]** second coordinator and RDS.
- 1 small instance for the bench runner (so measured latency is intra-VPC, not home internet).
- Outputs: IPs/URLs for the harness.
- Budget guardrails: AWS Budget alert created manually by the human before first apply; Terraform tags every resource; `deploy/scripts/` includes a `teardown.sh` that runs `terraform destroy`.
- No load balancer and no Kubernetes by default (cost).
- Always ask the human to confirm current free-plan limits and credits before applying.

---

## 11. Testing requirements

**Unit:**
- Crypto: encrypt/decrypt round trip; tamper detection (flip a bit → failure); wrong AAD → failure; nonce uniqueness over many encryptions; deterministic token for same keyword/key, different tokens for different keys; key separation (distinct derived keys).
- Hash ring: balance across nodes within tolerance; adding a node moves ≈1/(N+1) of keys (statistical test); zone-aware selection distinctness.
- Erasure: reconstruct from any k of n shards (exhaustive for k=3,m=2; hypothesis for random sizes/data); fail cleanly with <k shards.
- Strategies with fake in-memory nodes: quorum logic, failure handling, repair byte accounting.

**Integration (Docker Compose):**
- Upload → search → download → decrypt round trip, both modes.
- Kill 1 and 2 nodes: verify read/write behavior matches the tolerance table.
- Add node: verify only a minority of objects move.
- Repair restores full redundancy; second run is a no-op.
- Server never sees secrets: inspect DB dump and node disks for known plaintext/keywords/file names; assert absent.

**Quality gates:** `ruff`, `black --check`, `mypy` clean; coverage ≥ 80% on `client/`, `common/`, and `coordinator/strategies/`.

---

## 12. Documentation deliverables

- `docs/architecture.md` with the diagram (Mermaid) and component descriptions.
- `docs/threat-model.md`: adversaries (honest-but-curious coordinator, single compromised node, network observer), assets, what each learns (leakage profile), explicit non-goals (malicious coordinator integrity beyond GCM, traffic analysis, access-pattern hiding).
- `docs/api.md`, `docs/experiments.md` (how to run each scenario, expected outputs).
- `README.md`: quick start, how to reproduce all figures with one command (`make reproduce`).
- Report outline (`docs/report/outline.md`): Abstract; Introduction; Background and Related Work; Threat Model; System Design; Experimental Methodology; Results; Discussion and Limitations; Conclusion; Appendix (configs, reproduction). Related work to cover: Song et al. 2000; Curtmola et al. 2006; Dynamo; Reed-Solomon / erasure coding in cloud storage (e.g. HDFS-EC, Azure LRC); leakage-abuse attacks (Islam et al. 2012, Cash et al. 2015).

---

## 13. Phases and acceptance criteria

| # | Phase | Deliverables | Done when |
|---|---|---|---|
| 0 | Scaffold | Repo layout, pyproject, Makefile, CI-style `make check`, Docker Compose skeleton | `make check` runs lint and (empty) tests green |
| 1 | Crypto and client lib | `crypto.py`, `keywords.py`, unit tests | All crypto unit tests pass; no secrets in logs |
| 2 | Storage node | Node service and store, Dockerfile | Node API tests pass; restart preserves data |
| 3 | Ring and placement | `hashring.py`, `placement.py`, `ring_sim.py` | Balance, movement (~1/(N+1)), zone-aware tests pass |
| 4 | Coordinator and replication | Auth, DB, file and search routes, replication strategy, client API and CLI | End-to-end encrypted upload/search/download works with 5 nodes; kill-1/kill-2 behavior matches spec |
| 5 | Health, repair, membership | Health checker, repair loop, add/remove node | Repair restores redundancy; elasticity moves only a minority of data |
| 6 | Erasure strategy | zfec-based strategy, same interface | Tolerance table verified in integration; repair uses reconstruct path |
| 7 | Bench harness | Workload generator, metrics, docker fault driver, scenario YAMLs, baselines | S0-S9 runnable by one command each; raw results saved with config and commit hash |
| 8 | Local experiments and analysis | Full runs, analysis notebook/scripts, figures, stats | All figures regenerate from raw data; H1-H6 each have a result or documented inconclusive finding |
| 9 | AWS deployment and runs (**human approval required**) | Terraform, aws_driver, AWS runs of key scenarios (S1, S2, S4, S5, S8, S9) | Results saved; infrastructure destroyed; cost recorded |
| 10 | **[STRETCH]** Coordinator HA or leakage module | Second coordinator behind nginx, or leakage-view dump plus frequency-analysis demo on the token index | Documented, tested, and described in the report |
| 11 | Documentation and report | Docs, report draft, reproducibility package | Fresh clone + `make reproduce` regenerates figures |

---

## 14. Default decisions (record any change in `docs/DECISIONS.md`)

- Python/FastAPI; Postgres; zfec; 5 nodes, 3 zones; R=3, W=2; k=3, m=2 with write quorum 4.
- Replica/shard read timeout 2 s; health poll 2 s; down after 3 misses; vnodes 128.
- Max single-shot file size 64 MB.
- Exact single-keyword search only. Multi-keyword (AND/OR) is **[STRETCH]**.
- No TLS in local Docker; TLS or SSH tunnels on AWS (document it). Do not claim network-level confidentiality in local runs.
- Plaintext-extraction support limited to text formats.

---

## 15. Open questions for the human (ask before the relevant phase)

1. Supervisor's expectations: is implementing and measuring (no new algorithm) sufficient novelty? Should the leakage module (Phase 10) be included?
2. Is a fixed AWS region required (e.g. proximity or university agreement)?
3. Verified current AWS prices and free-plan limits for the cost model (and the date retrieved).
4. Final dataset choice (synthetic only, or also a public corpus).
5. Team split and which student owns which phase for review.
6. Whether the coordinator should run on a second instance and/or RDS in the AWS phase (cost trade-off).

---

## 16. Definition of done (whole project)

- All core phases (0-9, 11) complete; every acceptance criterion met.
- Every hypothesis H1-H6 has a measured result with confidence intervals, or an explicit "inconclusive" note with reasons.
- A fresh clone can reproduce every figure from the stored raw data.
- No secrets in the repo; AWS infrastructure destroyed; total AWS spend recorded in the report.
- Threat model states plainly what the system leaks and what it does not protect against.
