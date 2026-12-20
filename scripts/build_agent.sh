#!/usr/bin/env bash
# Build the agent's direct-code deployment package for AgentCore Runtime (ARM64, Python 3.12).
set -euo pipefail
cd "$(dirname "$0")/.."

AGENT="${1:-intake}"                       # intake | appeals
case "$AGENT" in
  intake)  MODULE="agents.claims_intake.runtime_main" ;;
  appeals) MODULE="agents.appeals_review.runtime_main" ;;
  *) echo "usage: $0 [intake|appeals]"; exit 1 ;;
esac
BUILD="build/agent_$AGENT"
ZIP="build/agent_runtime_$AGENT.zip"
rm -rf "$BUILD" "$ZIP"
mkdir -p "$BUILD"

# Dependencies compiled for Runtime's platform (ARM64 / Graviton), not your laptop's.
uv pip install --quiet --target "$BUILD" --python-version 3.12 \
  --python-platform aarch64-manylinux2014 --only-binary=:all: \
  bedrock-agentcore langgraph "pydantic>=2,<3" boto3 aws-opentelemetry-distro

# Our code: the shared platform and the agent (no tests, data, eval answers or local state).
cp -r agent_platform agents "$BUILD/"
# Reference data the agent needs at runtime: the plan/version catalogue used to resolve versions.
# Only this file is packaged; claims, documents and evaluation answers stay out of the release.
mkdir -p "$BUILD/data" && cp data/plans.json "$BUILD/data/"
find "$BUILD" -name "__pycache__" -prune -exec rm -rf {} +
cat > "$BUILD/main.py" <<PY
from $MODULE import app

if __name__ == "__main__":
    app.run()
PY

# Runtime uses POSIX permissions: make everything readable.
chmod -R a+rX "$BUILD"
(cd "$BUILD" && zip -qr "../$(basename "$ZIP")" .)
echo "built $ZIP for agent '$AGENT' ($(du -h "$ZIP" | cut -f1))"
