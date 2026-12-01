# Progress

- Core platform built: client crypto + keyword tokens, hash ring with
  zone-aware placement, storage nodes, coordinator (auth, files, search,
  admin, repair), replication and erasure strategies behind one interface.
- Bench harness: workload generator, runner with raw-result logging, metrics,
  ring simulation, cost model, Docker fault driver, scenarios S0–S9.
- Deployment: Docker Compose (Postgres + coordinator + 5 nodes) and Terraform
  for AWS with a step-by-step guide (`docs/AWS_DEPLOYMENT.md`).
- Verified: unit + integration tests pass locally (crypto, ring, erasure
  reconstruction from any k shards, strategy quorums, encrypted
  upload/search/download round trip in both modes, repair after node loss).
- Known gaps: AWS runs not yet executed (approval- and budget-gated);
  coordinator HA and leakage module are stretch items; multipart upload and
  zfec swap are documented in `docs/DECISIONS.md`.
- Next: run S0–S9 locally (10 reps), analyse H1–H6, then AWS key scenarios.
