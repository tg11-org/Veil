#!/usr/bin/env bash
# Runs veilctl against a real Umbra service, in a container without network
# access. Needs Docker and a checkout of Veil-Umbra.
#
# Usage: integration-tests/umbra.sh [path to Veil-Umbra]
set -euo pipefail
cd "$(dirname "$0")/.."
umbra=${1:-../Umbra}

docker build --file "$umbra/packaging/Dockerfile" --tag veil-umbra "$umbra"
docker build --file integration-tests/Dockerfile --tag veil-suite-test .
docker run --rm --network none veil-suite-test
