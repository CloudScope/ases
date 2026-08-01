#!/usr/bin/env bash
# Build the Lambda deployment package: app code + third-party deps in build/lambda.
# boto3 is NOT bundled — the Lambda runtime provides it.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BUILD="$ROOT/build/lambda"
PY="${PYTHON:-python3}"

echo ">> cleaning $BUILD"
rm -rf "$BUILD"
mkdir -p "$BUILD"

echo ">> installing runtime dependencies (requirements-lambda.txt)"
# Target manylinux/aarch64 wheels to match the Lambda arm64 runtime where
# possible; fall back to a plain install if the platform wheels are unavailable.
"$PY" -m pip install \
  --quiet \
  --only-binary=:all: \
  --platform manylinux2014_aarch64 \
  --implementation cp \
  --python-version 3.12 \
  --target "$BUILD" \
  -r "$ROOT/requirements-lambda.txt" \
  || "$PY" -m pip install --quiet --target "$BUILD" -r "$ROOT/requirements-lambda.txt"

echo ">> copying application packages"
cp -r "$ROOT/ases" "$BUILD/ases"
cp -r "$ROOT/scenarios" "$BUILD/scenarios"

echo ">> pruning caches and tests to shrink the package"
find "$BUILD" -type d -name '__pycache__' -prune -exec rm -rf {} + 2>/dev/null || true
find "$BUILD" -type d -name 'tests' -prune -exec rm -rf {} + 2>/dev/null || true
find "$BUILD" -type d -name '*.dist-info' -prune -exec rm -rf {} + 2>/dev/null || true
find "$BUILD" -type f -name '*.pyc' -delete 2>/dev/null || true

SIZE=$(du -sh "$BUILD" | cut -f1)
echo ">> built Lambda package at $BUILD ($SIZE)"
