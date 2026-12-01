#!/usr/bin/env bash
# ALWAYS run this at the end of an AWS session unless you intend to keep paying.
set -euo pipefail
cd "$(dirname "$0")/../terraform"
terraform destroy
echo "Destroyed. Verify in the AWS console (EC2, VPC) that nothing encstore-tagged remains,"
echo "and record the session's actual spend from Billing / Cost Explorer in your report."
