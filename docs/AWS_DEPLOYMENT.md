# Implementing EncStore on AWS

This deploys the Phase 9 architecture: one VPC across 3 availability zones,
5 storage-node EC2 instances (z1: n1,n2 · z2: n3,n4 · z3: n5), 1 coordinator
instance (coordinator + Postgres containers), and 1 bench instance so measured
latency is intra-VPC rather than over home internet. The coordinator also serves
the browser frontend at `/ui/`, where a user can register, login, upload,
search, list, download, and delete files. Browser encryption uses the same
PBKDF2/HKDF/AES-GCM/HMAC-token format as the Python client.

**Nothing here runs automatically.** Every step that creates billable
resources is manual and approval-gated. Always finish a session with
`terraform destroy` (see Step 8).

## Step 0 — Before you spend anything

1. **Confirm the region** with your supervisor / university agreement
   (the example uses `ca-central-1`). Check your account's free-plan limits
   and credits — do not assume t3 instances are free. The Terraform defaults
   now use t3.micro for nodes, coordinator, and bench for free-tier friendliness,
   but 7 simultaneous instances share the free EC2 hours, so run AWS in short
   sessions and destroy it immediately afterwards. EBS volumes and public IPv4
   addresses can still create charges once free allowances/credits are exhausted.
2. **Create an AWS Budget alert** (Billing → Budgets) with a low threshold you
   choose, before the first `terraform apply`.
3. **Verify current pricing** for the cost model and fill
   `config/prices.yaml` with numbers, source URL, and retrieval date.
   Never invent prices.
4. Push this repo to a git host the instances can clone (a public GitHub repo
   is simplest; for a private repo, use a deploy key or push built images to
   ECR instead and adjust the deploy script).

## Step 1 — Local tooling and credentials

```bash
# Install: AWS CLI v2, Terraform >= 1.5, git, an SSH client.
aws configure            # use a dedicated IAM user/role for this project; never commit keys
aws sts get-caller-identity
```

Create an EC2 key pair in your chosen region (EC2 → Key Pairs) and save the
`.pem` locally with `chmod 400`.

Find your public IP (e.g. `curl ifconfig.me`) — SSH and the coordinator API
are restricted to your `/32` in the security groups.

## Step 2 — Configure Terraform

```bash
cd deploy/terraform
cp terraform.tfvars.example terraform.tfvars   # edit: region, my_ip_cidr, key_name, git_repo_url
terraform init
terraform fmt
terraform validate
terraform plan        # READ THIS. Confirm: 7 instances, 1 VPC, 3 subnets, no surprises.
```

Security model in `main.tf`: node blob ports (8001) accept traffic **only**
from the coordinator security group; the coordinator API (8000) accepts your
IP and VPC-internal traffic (the bench host); SSH accepts only your IP.
There is no load balancer and no Kubernetes (cost).

## Step 3 — Apply (billable — explicit decision point)

```bash
terraform apply       # type yes only after reviewing the plan
terraform output      # coordinator/bench/node IPs
```

Instance `user_data` installs Docker and git. The app itself is deployed in
Step 4, so you can inspect instances before running anything.

## Step 4 — Deploy the application

```bash
cd ../scripts
SSH_KEY=~/.ssh/encstore.pem GIT_REPO=https://github.com/YOU/encstore.git ./deploy_aws.sh
```

This script: starts Postgres + coordinator on the coordinator instance via
Docker Compose; builds and runs one node container per node instance (with
`NET_ADMIN` for latency injection); registers the 5 nodes with the coordinator
using **private** IPs; and installs the bench on the bench instance.

## Step 5 — Smoke test (frontend and both modes)

Open the frontend from the IP allowed in `my_ip_cidr`:

```text
http://<coordinator_public_ip>:8000/ui/
```

Register a test user, login, upload a small `.txt` file in replication mode,
search one keyword from the file, download it, then repeat in erasure mode.

Then run the bench smoke test:

```bash
ssh -i ~/.ssh/encstore.pem ubuntu@<bench_public_ip>
cd encstore
python3 -m encstore.bench.runner --coordinator http://<coordinator_private_ip>:8000 --mode replication --scenario S0 --files 20
python3 -m encstore.bench.runner --coordinator http://<coordinator_private_ip>:8000 --mode erasure    --scenario S0 --files 20
```

Then verify failure behaviour by hand once: stop one node instance
(`aws ec2 stop-instances --instance-ids <id>`), download a file (must succeed),
run `curl -X POST http://<coordinator_private_ip>:8000/admin/repair/run`, and
confirm the file returns to `complete`.

## Step 6 — Run the AWS experiment set

Run the key scenarios **S1, S2, S4, S5, S8, S9** with 5 repetitions per mode
(local runs use 10). Fault actions on AWS:

- Crash / restore: `aws ec2 stop-instances` / `start-instances`
- Latency: SSH to the node, `sudo tc qdisc add dev eth0 root netem delay 300ms`
  (clear with `tc qdisc del dev eth0 root`)
- Zone loss (S4): stop both instances in z1 or z2
- Elasticity (S9): register a 6th node, trigger repair/rebalance, record the
  fraction of objects moved

Log every fault action with a timestamp so plots can overlay fault markers.
Copy results off the bench host after each session:

```bash
scp -i ~/.ssh/encstore.pem -r ubuntu@<bench_public_ip>:~/encstore/results/raw ./results/raw/
```

## Step 7 — Cost accounting

Record the session's actual spend from Billing / Cost Explorer in your report,
and combine measured repair traffic (S1/S8) with the verified prices in
`config/prices.yaml` via `encstore.bench.cost_model`.

## Step 8 — Teardown (always)

```bash
./teardown.sh         # terraform destroy
```

Verify in the console that no `Project=encstore` resources remain (EC2, VPC,
volumes). Un-destroyed instances keep billing.

## Troubleshooting

- **Bench cannot reach coordinator:** use the coordinator *private* IP from
  the bench host; check the coordinator security group allows VPC traffic on 8000.
- **Coordinator cannot reach nodes:** node URLs must be private IPs; the node
  security group only allows the coordinator security group on 8001.
- **Node registration lost after coordinator restart:** re-run the registration
  loop in `deploy_aws.sh` (nodes live in Postgres, so this only happens if the
  database volume was wiped).
- **SSH timeouts:** your public IP changed — update `my_ip_cidr` and re-apply.
- **TLS:** local/AWS runs in this project use plain HTTP inside the VPC plus
  SSH for administration. Do not claim network-level confidentiality; document
  this in the threat model (TLS or SSH tunnels are the stretch hardening step).
