#!/usr/bin/env bash
# Build the agent's direct-code deployment package for AgentCore Runtime (ARM64, Python 3.12).
set -euo pipefail
cd "$(dirname "$0")/.."

BUILD=build/agent
rm -rf "$BUILD" build/agent_runtime.zip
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
cat > "$BUILD/main.py" <<'PY'
from agents.claims_intake.runtime_main import app

if __name__ == "__main__":
    app.run()
PY

# Runtime uses POSIX permissions: make everything readable.
chmod -R a+rX "$BUILD"
(cd "$BUILD" && zip -qr ../agent_runtime.zip .)
echo "built build/agent_runtime.zip ($(du -h build/agent_runtime.zip | cut -f1))"
