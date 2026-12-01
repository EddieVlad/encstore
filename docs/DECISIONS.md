# Decisions

Defaults follow the blueprint (Python/FastAPI, Postgres, 5 nodes / 3 zones,
R=3 W=2, k=3 m=2 write quorum 4, 2s timeouts, 128 vnodes, 64 MB max file,
exact single-keyword search, no TLS locally).

Deviations in this codebase, recorded honestly:

1. **Erasure codec:** pure-Python systematic Reed-Solomon over GF(256)
   (`coordinator/strategies/erasure_codec.py`) instead of zfec, so the repo
   runs without native dependencies. Correct for the project's small
   parameters and exhaustively tested (any k of n shards). Swap in zfec behind
   the same strategy interface for larger parameters.
2. **File upload API:** JSON with base64 blob instead of multipart. Simpler
   client/bench; the redundancy comparison is unaffected. Multipart is a
   drop-in change at the coordinator route.
3. **Metadata DB:** SQLAlchemy Core, Postgres in Docker/AWS via
   `DATABASE_URL`, SQLite by default for local tests.
4. **AWS app deployment:** Terraform provisions infrastructure; a deploy
   script clones the repo and starts containers. Avoids a container registry
   for a student project; ECR is the production-grade alternative.
5. **Health checking:** on-demand probing during `POST /admin/repair/run`
   (each recorded unit is fetched and checksum-verified) instead of a
   background 2s poller. Simpler and deterministic for experiments; a
   production system would poll `/health` in the background and probe with
   HEAD. Time-to-detect measurements should use the repair-run timestamp.
