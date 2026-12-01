#!/usr/bin/env bash
# Run AFTER `terraform apply`. Deploys app containers onto the EC2 instances.
# Usage: SSH_KEY=~/.ssh/encstore.pem GIT_REPO=https://github.com/you/encstore.git ./deploy_aws.sh
set -euo pipefail
cd "$(dirname "$0")/../terraform"
SSH_KEY="${SSH_KEY:?set SSH_KEY to your EC2 private key path}"
GIT_REPO="${GIT_REPO:?set GIT_REPO to your repo URL}"
SSH="ssh -i $SSH_KEY -o StrictHostKeyChecking=accept-new ubuntu@"

COORD_PUB=$(terraform output -raw coordinator_public_ip)
COORD_PRIV=$(terraform output -raw coordinator_private_ip)
BENCH_PUB=$(terraform output -raw bench_public_ip)
mapfile -t NODE_PUB < <(terraform output -json node_public_ips | python3 -c "import json,sys; [print(x) for x in json.load(sys.stdin)]")
mapfile -t NODE_PRIV < <(terraform output -json node_private_ips | python3 -c "import json,sys; [print(x) for x in json.load(sys.stdin)]")
ZONES=(z1 z1 z2 z2 z3)

echo "== Coordinator: Postgres + coordinator via Docker Compose =="
$SSH$COORD_PUB "git clone $GIT_REPO encstore || (cd encstore && git pull); cd encstore/deploy && sudo docker compose up -d --build postgres coordinator"

echo "== Nodes =="
for i in 0 1 2 3 4; do
  n=$((i+1))
  $SSH${NODE_PUB[$i]} "git clone $GIT_REPO encstore || (cd encstore && git pull); cd encstore && sudo docker build -f deploy/Dockerfile.node -t encstore-node . && sudo docker rm -f encstore-node || true; sudo docker run -d --name encstore-node --restart unless-stopped --cap-add NET_ADMIN -p 8001:8001 -e NODE_ID=n$n -e NODE_ZONE=${ZONES[$i]} -e NODE_DATA_DIR=/data -v encstore-data:/data encstore-node"
done

echo "== Register nodes with coordinator (private IPs) =="
for i in 0 1 2 3 4; do
  n=$((i+1))
  curl -s -X POST "http://$COORD_PUB:8000/admin/nodes" -H 'Content-Type: application/json' \
    -d "{\"node_id\":\"n$n\",\"url\":\"http://${NODE_PRIV[$i]}:8001\",\"zone\":\"${ZONES[$i]}\"}" ; echo
done

echo "== Bench host: install client/bench deps =="
$SSH$BENCH_PUB "git clone $GIT_REPO encstore || (cd encstore && git pull); cd encstore && pip3 install --user -e ."

echo "Done. Coordinator (private, for bench): http://$COORD_PRIV:8000"
echo "Frontend (from your allowed IP): http://$COORD_PUB:8000/ui/"
echo "Smoke test from bench host:"
echo "  ssh -i $SSH_KEY ubuntu@$BENCH_PUB 'cd encstore && python3 -m encstore.bench.runner --coordinator http://$COORD_PRIV:8000 --mode replication --scenario S0 --files 20'"
