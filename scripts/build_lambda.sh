#!/usr/bin/env bash
# Build the tools Lambda package REPRODUCIBLY: same commit -> byte-identical zip, on any machine.
#
# Why it matters: Terraform decides whether to update the Lambda by hashing this zip. If two
# builds of the same code differ (timestamps, file order, installer metadata), every plan shows
# a fake change and real changes hide in the noise.
#
#   ./scripts/build_lambda.sh          # build from the lock file
#   ./scripts/build_lambda.sh --lock   # re-resolve requirements-lambda.in -> requirements-lambda.txt
set -euo pipefail
cd "$(dirname "$0")/.."
command -v uv >/dev/null || { echo "uv is required (pip install uv)"; exit 1; }

PY=3.12
PLATFORM=x86_64-manylinux_2_17   # Lambda's platform, not your laptop's

if [[ "${1:-}" == "--lock" ]]; then
  uv pip compile requirements-lambda.in --python-version "$PY" --python-platform "$PLATFORM" \
    --no-header --quiet -o requirements-lambda.txt
  echo "locked:"; cat requirements-lambda.txt
  exit 0
fi
[[ -f requirements-lambda.txt ]] || { echo "requirements-lambda.txt missing: run $0 --lock"; exit 1; }

BUILD=build/lambda
rm -rf "$BUILD" build/tools_lambda.zip
mkdir -p "$BUILD/agent_platform"

# 1. exact versions from the lock, no resolution at build time, no .pyc files
uv pip install --quiet --target "$BUILD" --python-version "$PY" --python-platform "$PLATFORM" \
  --no-deps --no-compile -r requirements-lambda.txt

# 2. only the modules the Lambda needs (no retrieval/LLM code)
for f in __init__ config identity repository schemas tools lambda_handler; do
  cp "agent_platform/$f.py" "$BUILD/agent_platform/"
done

# 3. remove what differs between installs: caches and installer bookkeeping
find "$BUILD" -name "__pycache__" -prune -exec rm -rf {} +
find "$BUILD" -path "*.dist-info/*" \( -name RECORD -o -name INSTALLER -o -name REQUESTED -o -name direct_url.json \) -delete

# 4. normalise permissions and timestamps, then zip in a fixed order without extra attributes
find "$BUILD" -type d -exec chmod 755 {} +
find "$BUILD" -type f -exec chmod 644 {} +
find "$BUILD" -exec touch -h -d "1980-01-02 00:00:00 UTC" {} +
(cd "$BUILD" && find . -type f | LC_ALL=C sort | TZ=UTC zip -q -X -D ../tools_lambda.zip -@)

echo "built build/tools_lambda.zip  sha256=$(sha256sum build/tools_lambda.zip | cut -c1-16)  ($(du -h build/tools_lambda.zip | cut -f1))"
