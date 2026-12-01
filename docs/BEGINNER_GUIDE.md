# EncStore — Beginner Guide

This guide explains, in plain language, what this project is, what every part
does, how to run it on your own computer, how to run the experiments, and how
to deploy it on AWS. Read it top to bottom once. After that, use it as a
checklist.

---

## 1. What are we doing, in plain English?

Imagine you store your files on computers owned by someone else (the cloud).
Two problems appear:

1. **Privacy:** you do not want the cloud company to read your files.
2. **Failures:** cloud computers crash. Your files must survive crashes.

EncStore solves the privacy problem by **locking (encrypting) every file on
your own computer before uploading it**. The cloud only ever receives locked
files it cannot open.

For the failure problem, there are two classic strategies, and this project
compares them fairly:

- **Replication (making copies):** store 3 full copies of every locked file
  on 3 different computers. Simple and fast, but uses 3x the storage space.
- **Erasure coding (splitting into pieces):** split every locked file into
  5 pieces, arranged so that **any 3 pieces can rebuild the whole file**.
  This uses only about 1.67x the storage space, but rebuilding is slower and
  uses more network traffic.

**The research question of the project is:**

> For encrypted cloud storage, how do replication and erasure coding compare
> in availability, repair cost, speed, storage overhead, and money cost when
> computers, whole zones, and networks fail?

That is a good masters question because it is not just "build an app". It
asks a measurable question, runs controlled experiments, and produces
evidence (graphs and numbers) that support a conclusion.

### A simple numbers example

Take a locked file of 300 KB.

| Strategy | What is stored | Total space | Survives |
|---|---|---|---|
| Replication | 3 copies × 300 KB | 900 KB (3.0x) | Losing 2 computers for downloads |
| Erasure coding | 5 pieces × 100 KB | 500 KB (1.67x) | Losing 2 computers for downloads |

Both survive the same number of failures. That is deliberate: it makes the
comparison fair. The difference is space, speed, and repair cost.

When a computer dies:

- Replication repair = copy 1 surviving copy to a new computer (cheap).
- Erasure repair = fetch 3 pieces, rebuild the missing piece, write it out
  (more network traffic, more time).

Your experiments measure exactly these trade-offs.

---

## 2. The hypotheses (what we expect to find)

A hypothesis is a prediction you test. Yours are:

- **H1:** Erasure coding uses ~1.67x space instead of 3.0x.
- **H2:** Both strategies stay equally available up to 2 computer failures,
  and both break beyond that.
- **H3:** Erasure coding needs more network traffic and time to repair.
- **H4:** Erasure-coded downloads are slower, especially the slowest ones.
- **H5:** When you add a computer, consistent hashing moves only about
  1/(N+1) of the data, while simple modulo placement moves almost everything.
- **H6:** Encrypting on the client and searching with tokens adds only a
  small overhead.

A result that disagrees with a hypothesis is still a valid result. In a
masters report you report what you measured, not what you hoped.

---

## 3. The parts of the system

Think of a library:

```text
  Your computer (Client)          Manager (Coordinator)         Shelves (Storage nodes)
  ----------------------          ---------------------         -----------------------
  Locks files with a key   ---->  Receives locked files  ---->  Node n1 (zone z1)
  Creates search tokens           Decides where copies          Node n2 (zone z1)
  Unlocks downloads               or pieces go                  Node n3 (zone z2)
                                  Keeps the catalogue           Node n4 (zone z2)
                                  (database)                    Node n5 (zone z3)
                                  Repairs damage
```

### 3.1 Client (runs on your computer)

The client is the only part that ever sees your real files or password.

- It turns your password into secret keys (this process is called key
  derivation: PBKDF2 + HKDF — you do not need the maths, only the idea:
  password in, several independent keys out).
- It locks file contents and file names with AES-256-GCM encryption. Every
  lock uses a fresh random number (a nonce), and each locked file is tied to
  its file ID so the server cannot swap files around.
- For search, it turns each keyword (for example `cloud`) into a scrambled
  token using HMAC. The server stores tokens, never keywords. Searching
  means sending the token for your search word and getting back matching
  files.

### 3.2 Coordinator (the manager)

The coordinator is a web service (built with FastAPI). It:

- checks who you are when you log in (it stores only a scrambled hash of
  your auth key, never your password),
- receives locked files and tokens,
- decides which storage nodes get copies or pieces,
- records everything in the database,
- answers searches by token,
- detects missing copies/pieces and repairs them when you run repair.

Important limitation to state in your report: **the coordinator and its
database are a single point of failure**. If the coordinator dies, the
system is down even though the files still exist on the nodes. Fault
tolerance in this project applies to the storage tier (the nodes). Saying
this honestly is a strength, not a weakness.

### 3.3 Storage nodes (the shelves)

There are 5 nodes, n1 to n5. Each node is a very simple program that stores
blobs (chunks of bytes) on disk and serves them back. Nodes know nothing
about files, users, or encryption. They only store locked bytes.

Nodes are grouped into 3 **zones** (z1: n1, n2 · z2: n3, n4 · z3: n5). A zone
is like a separate building: if one building loses power, the others keep
working. Copies and pieces are spread across zones so one zone failure does
not destroy a file.

### 3.4 Database (the catalogue)

Postgres (SQLite for quick local tests) stores: users, file records
(locked names, sizes, checksums, strategy used), the token search index,
**placements** (which node holds which copy/piece — this is the source of
truth), node health, and repair history.

### 3.5 Consistent hashing (deciding where things go)

When a file arrives, the coordinator must pick nodes for its copies/pieces.
It uses a **hash ring**: imagine a circle; each node owns 128 points on the
circle; a file lands at a point on the circle and walks clockwise to find
its nodes, preferring different zones. The benefit (H5): when a node joins
or leaves, only a small fraction of files need to move.

### 3.6 Bench (the tester)

The bench program generates test files, uploads/downloads/searches them,
records the time and success of every request, and saves raw results. Fault
drivers break things on purpose (stop a node, slow a node down, wipe a
node) so you can measure what happens. Breaking things on purpose in a
controlled way is called **failure injection**.

---

## 4. What the server can and cannot learn (be honest in your report)

The server **cannot** read file contents, file names, or keywords.

The server **can** learn: file sizes, how many files you have, when you
upload/download, that the same search token was used twice, which files
matched a search, and how common each token is. This is called **leakage**.
Your threat model document states this plainly. Examiners respect honesty
here; claiming perfect security would be wrong.

---

## 5. Folder tour (what each file is for)

```text
encstore/
  README.md                  Short overview and quick start
  pyproject.toml             Project settings and list of libraries needed
  Makefile                   Shortcuts: make check, make up, make reproduce
  docs/
    BEGINNER_GUIDE.md        This guide
    AWS_DEPLOYMENT.md        AWS steps in detail
    architecture.md          System design and diagram
    threat-model.md          What attackers can/cannot learn
    experiments.md           How to run scenarios S0-S9
    api.md                   List of web addresses (endpoints)
    DECISIONS.md             Choices and honest deviations from the blueprint
    PROGRESS.md              What is done and what is left
    report/outline.md        Suggested report structure
  src/encstore/
    client/                  crypto.py (locking), keywords.py (tokens),
                             api.py (talks to coordinator), cli.py (commands)
    coordinator/             main.py (web service), db.py (database),
                             repair.py (health check + repair), pool.py
                             (talks to nodes), strategies/ (replication.py,
                             erasure.py, erasure_codec.py)
    node/                    main.py + store.py (the blob shelves)
    bench/                   runner.py, workload.py, metrics.py,
                             ring_sim.py, cost_model.py, faults/,
                             scenarios/ S0.yaml ... S9.yaml
    common/                  hashring.py, checksums.py, config.py
  scripts/register_nodes.py  One command to register the 5 nodes (Step 6.4)
  tests/                     Automatic tests (unit + integration)
  deploy/
    docker-compose.yml       Runs everything locally with one command
    Dockerfile.*             Recipes to build coordinator/node containers
    terraform/               AWS infrastructure recipe (main.tf etc.)
    scripts/                 deploy_aws.sh, teardown.sh
  config/prices.yaml         AWS prices for the cost model (you must verify)
  results/                   Raw experiment results go here
```

You do not need to understand every line of code. You do need to be able to
explain what each part does, why it exists, and what your experiments showed.

---

## 6. Step by step: run it on your own computer

Do the local version first. Never start with AWS: AWS costs money and is
harder to debug.

### Step 6.1 — Install the tools

Install these once:

1. **Python 3.11 or newer** — check with `python3 --version`.
2. **Docker Desktop** (includes Docker Compose) — check with `docker --version`.
   Start Docker Desktop and wait until it says it is running.
3. **Git** — check with `git --version`.

### Step 6.2 — Unzip and enter the project

```bash
unzip encstore.zip
cd encstore
```

On Windows, right-click `encstore.zip` and choose "Extract All..." instead
of the `unzip` command, then open a terminal (PowerShell) inside the
extracted `encstore` folder.

### Step 6.3 — Install the project and run the tests

```bash
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e '.[dev]'
pytest
```

**Expected result: `18 passed`.** These tests check that encryption works,
tampering is detected, any 3 of 5 erasure pieces rebuild a file, the hash
ring spreads data across zones, both strategies survive node loss, repair
restores a lost replica, and the server never stores plaintext.

If `pytest` fails, stop and fix that first. Do not continue to AWS with
failing tests.

### Step 6.4 — Start the whole system locally

```bash
docker compose -f deploy/docker-compose.yml up -d --build
docker compose -f deploy/docker-compose.yml ps
```

This starts 7 containers: Postgres, the coordinator, and nodes n1–n5.
Now register the nodes with the coordinator (tell the manager where the
shelves are). One command does it on Windows, macOS, and Linux — it waits
for the coordinator to be ready, registers all 5 nodes, and prints the
result:

```bash
python scripts/register_nodes.py
```

You should see `registered n1` through `registered n5`, then "The
coordinator now knows 5 node(s)". Running it twice is safe. If it says it
could not reach the coordinator, Docker is probably not running yet —
start Docker Desktop, wait until it says it is running, and run the
command again.

### Step 6.5 — Create a user and upload a file both ways

```bash
encstore register alice 'choose-a-password'
echo "cloud storage failure test notes" > demo.txt
encstore upload alice 'choose-a-password' demo.txt --mode replication
encstore upload alice 'choose-a-password' demo.txt --mode erasure
```

Each upload prints a **file ID** (a long code). Copy one. The file was
locked on your computer before upload; the coordinator only received
locked bytes and search tokens.

### Step 6.6 — Search and download

```bash
encstore search alice 'choose-a-password' cloud
encstore download alice 'choose-a-password' <paste-file-id-here>
cat demo.txt
```

Search sends only the token for `cloud`. Download fetches locked bytes and
unlocks them on your computer. If the content matches, the full circle
works: lock → store → search → fetch → unlock.

### Step 6.7 — Break something on purpose (your first failure test)

```bash
docker compose -f deploy/docker-compose.yml stop node1
encstore download alice 'choose-a-password' <paste-file-id-here>
```

The download should still succeed: other copies/pieces survive. Now run
repair and bring the node back:

```bash
curl -s -X POST localhost:8000/admin/repair/run
docker compose -f deploy/docker-compose.yml start node1
```

Repair checks every stored copy/piece. For a replication file it copies a
surviving replica to another healthy node. For an erasure file with all 5
nodes already holding pieces, full repair needs a replacement node; when
node1 returns with its disk intact, redundancy is restored (this is
scenario S7). Permanent loss plus a replacement is scenario S8.

### Step 6.8 — Run your first benchmark (scenario S0, no failures)

```bash
python -m encstore.bench.runner --mode replication --scenario S0 --files 50
python -m encstore.bench.runner --mode erasure    --scenario S0 --files 50
python -m encstore.bench.ring_sim
```

Results appear under `results/raw/<run-id>/` with the config, seed, and
raw events. **Never edit raw numbers by hand.** Your graphs must be
regenerable from these files.

### Step 6.9 — Stop everything

```bash
docker compose -f deploy/docker-compose.yml down
```

Add `-v` only if you want to delete the stored data volumes too.

---

## 7. The experiments (S0–S9) and metrics

| ID | What you break | What you expect |
|---|---|---|
| S0 | Nothing | Baseline speed |
| S1 | 1 node crashes | Everything keeps working; repair restores copies |
| S2 | 2 nodes crash | Downloads work; new uploads fail (not enough nodes for quorum) |
| S3 | 3 nodes crash | Some downloads fail (beyond the tolerance limit) |
| S4 | A whole zone (2 nodes) | Same as S2; proves zone-aware placement matters |
| S5 | One node becomes slow (+100ms, then +300ms) | Slow downloads get worse; compare strategies |
| S6 | Network partition (coordinator cannot reach a node) | Looks like a crash to the coordinator |
| S7 | Crashed node returns with data | Cheap reconciliation, little copying |
| S8 | Node lost forever, empty replacement added | Full repair traffic and time (key H3 test) |
| S9 | Add a 6th node, then remove one | Only ~1/6 of data moves (H5) |

**Quorum** means "enough agreement to proceed": replication uploads need 2
of 3 copies stored; erasure uploads need 4 of 5 pieces stored.

Metrics you report, in plain words:

- **Availability:** percentage of requests that succeeded.
- **Latency:** how long requests took. p50 = typical (half were faster),
  p95/p99 = the slow tail (5% / 1% were slower). The tail matters most.
- **Time to repair:** from failure until every file is fully protected again.
- **Repair traffic:** bytes read + written during repair.
- **Storage overhead:** stored bytes ÷ original bytes (expect 3.0 vs 1.67).
- **Cost:** storage + computers + network transfer, using verified AWS prices.

Run each scenario **10 times per strategy locally** (5 on AWS). Repetition
is what makes your numbers believable. Report medians with 95% confidence
intervals (a range the true value likely falls in).

---

## 8. Step by step: implement it on AWS

AWS is Amazon's cloud. In this project you rent 7 small virtual computers
(called **EC2 instances**) for a few hours: 5 nodes, 1 coordinator, 1 bench
(tester). The bench runs inside AWS so your speed measurements are not
polluted by your home internet.

Key AWS words:

- **Region:** a geographic area (for example `ca-central-1`, Montreal).
- **Availability Zone (AZ):** a separate building group inside a region.
  Your zones z1/z2/z3 map to 3 AZs.
- **VPC:** your private network inside AWS.
- **Security group:** a firewall rule set. Nodes accept traffic only from
  the coordinator; SSH accepts only your IP address.
- **Key pair:** a digital house key for SSH login. Never share the `.pem` file.
- **Terraform:** a tool that creates AWS resources from a recipe file
  (`main.tf`), so your setup is repeatable and deletable in one command.

### Step 8.0 — Safety first (do not skip)

1. Ask your supervisor which region to use and whether your university has
   an AWS agreement or credits.
2. In the AWS console, create a **Budget alert** with a low limit you choose.
   This emails you before costs surprise you.
3. Check current prices and fill `config/prices.yaml` with real numbers,
   the source, and the date. Never invent prices.
4. Push the project to GitHub (the AWS computers will clone it).

### Step 8.1 — Set up access

```bash
aws configure                 # enter keys for a dedicated project IAM user
aws sts get-caller-identity   # confirms who you are logged in as
curl ifconfig.me              # your public IP address
```

In the AWS console (EC2 → Key Pairs), create a key pair in your region,
download the `.pem`, and run `chmod 400 encstore.pem`.

### Step 8.2 — Configure and preview (free)

```bash
cd deploy/terraform
cp terraform.tfvars.example terraform.tfvars
# Edit terraform.tfvars: region, your IP/32, key pair name, GitHub repo URL
terraform init      # downloads the AWS plugin
terraform plan      # SHOWS what would be created. Creates nothing. Read it.
```

Check the plan says: 1 VPC, 3 subnets, 7 instances, and nothing unexpected.

### Step 8.3 — Create the AWS computers (this costs money)

```bash
terraform apply     # type yes only after reading the plan
terraform output    # prints the IP addresses
```

### Step 8.4 — Install EncStore on those computers

```bash
cd ../scripts
SSH_KEY=~/.ssh/encstore.pem GIT_REPO=https://github.com/YOU/encstore.git ./deploy_aws.sh
```

This starts Postgres + coordinator, starts one node container on each node
computer, registers the nodes using private (internal) IPs, and prepares
the bench computer.

### Step 8.5 — Smoke test, then real experiments

SSH into the bench computer and run S0 for both strategies (commands are
printed by the deploy script). Then run the key AWS scenarios **S1, S2, S4,
S5, S8, S9**, 5 repetitions each:

- Crash a node: `aws ec2 stop-instances --instance-ids <id>` (start it back
  with `start-instances`).
- Slow a node: SSH in and run `sudo tc qdisc add dev eth0 root netem delay 300ms`.
- Zone loss: stop both instances in one AZ.
- After each session, copy results back:
  `scp -i encstore.pem -r ubuntu@<bench-ip>:~/encstore/results/raw ./results/raw/`

### Step 8.6 — Always destroy (stop paying)

```bash
./teardown.sh       # runs terraform destroy
```

Then check the AWS console that no `Project=encstore` resources remain, and
write down the actual spend from Cost Explorer for your report. Forgotten
instances keep billing — this is the most common beginner mistake.

---

## 9. Suggested order of work for your masters

1. **Understand:** read this guide and run the local system (Section 6).
2. **Verify:** all 18 tests pass; upload/search/download works both modes.
3. **Measure locally:** run S0–S9, 10 repetitions each; save raw results.
4. **Analyse:** make graphs (latency, availability over time, repair
   traffic, overhead, data moved); answer H1–H6 with numbers.
5. **Validate on AWS:** repeat key scenarios; fill the cost model with
   verified prices; record actual spend.
6. **Write:** follow `docs/report/outline.md`. Admit limitations plainly
   (coordinator single point of failure, small scale, search leakage).
7. **Reproduce check:** a fresh clone + your commands must regenerate your
   figures. Test this before submission.

### What is already done vs what you still must do

Already done for you: the codebase, tests, Docker setup, Terraform recipe,
bench harness, scenario definitions, and documentation skeletons.

Still yours to do: run the experiments, produce and interpret the graphs,
verify AWS prices, run the AWS validation, destroy AWS resources, record
costs, and write the report in your own words. Those are the assessed parts
of a masters project — the code is the instrument, the evidence and analysis
are the contribution.

---

## 10. Troubleshooting

| Problem | Likely cause and fix |
|---|---|
| `docker: command not found` / cannot connect | Docker Desktop is not installed or not started. Start it and wait. |
| Port 8000 already in use | Another program uses it. Stop it, or change the port mapping in `docker-compose.yml`. |
| `pytest` fails | Read the first failing test name. Fix code/tests before anything else. |
| Upload fails with 503 | Fewer than the quorum of nodes are up. Check `curl localhost:8000/admin/health` and that nodes were registered (Step 6.4). |
| Download fails after stopping 3 nodes | Expected (S3): you exceeded the tolerance limit. Start nodes back. |
| Repair repairs 0 erasure units | All 5 nodes already hold pieces; repair needs a replacement node (S8) or the original node back (S7). |
| SSH to AWS times out | Your public IP changed. Update `my_ip_cidr` in `terraform.tfvars` and re-apply. |
| AWS bill growing | You forgot teardown. Run `./teardown.sh` and check the console. |

---

## 11. Glossary

- **Blob:** a chunk of bytes stored by a node.
- **Checksum:** a fingerprint of data; if data changes, the fingerprint changes.
- **Ciphertext:** locked (encrypted) data. **Plaintext:** readable data.
- **Container:** a packaged program plus its libraries, run by Docker.
- **Erasure coding:** splitting data into pieces where any k of n rebuild it.
- **Failure injection:** breaking things on purpose, in a controlled way.
- **Latency:** how long one request takes.
- **Placement:** the record of which node holds which copy/piece.
- **Quorum:** the minimum number of confirmations needed to proceed.
- **Replication:** storing full copies.
- **Shard:** one erasure-coded piece.
- **Token:** a scrambled keyword the server can match but not read.
- **Zone / AZ:** a failure-separated location (separate building group).

---

## 12. Final checklist

- [ ] Local tests pass (`18 passed`)
- [ ] Local upload/search/download works in both modes
- [ ] Node-stop test: downloads still work
- [ ] S0–S9 run locally, raw results saved
- [ ] Graphs generated from raw results; H1–H6 answered
- [ ] AWS budget alert created; prices verified and dated
- [ ] AWS key scenarios run; results copied back
- [ ] AWS destroyed; actual spend recorded
- [ ] Report written with honest limitations
- [ ] Fresh-clone reproduction check passed
