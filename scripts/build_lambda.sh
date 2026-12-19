#!/usr/bin/env bash
# Build the tools Lambda package: agent_platform code + pydantic compiled for Lambda (Linux x86_64, Python 3.12).
set -euo pipefail
cd "$(dirname "$0")/.."

BUILD=build/lambda
rm -rf "$BUILD" build/tools_lambda.zip
mkdir -p "$BUILD"

# Install pydantic for Lambda's platform, not your laptop's. boto3 is already in the Lambda runtime.
if command -v uv >/dev/null 2>&1; then
  uv pip install --quiet --target "$BUILD" --python-version 3.12 \
    --python-platform x86_64-manylinux_2_17 "pydantic>=2,<3"
else
  python -m pip install --quiet --target "$BUILD" --implementation cp --python-version 3.12 \
    --platform manylinux2014_x86_64 --only-binary=:all: "pydantic>=2,<3"
fi

# Only the modules the Lambda needs (no retrieval/LLM code).
mkdir -p "$BUILD/agent_platform"
for f in __init__ config identity repository schemas tools lambda_handler; do
  cp "agent_platform/$f.py" "$BUILD/agent_platform/"
done

(cd "$BUILD" && find . -name "__pycache__" -prune -exec rm -rf {} + && zip -qr ../tools_lambda.zip .)
echo "built build/tools_lambda.zip ($(du -h build/tools_lambda.zip | cut -f1))"
