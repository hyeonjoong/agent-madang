#!/usr/bin/env bash
# Assemble the folder that gets uploaded to the Hugging Face Space.
# Usage: scripts/build_space.sh [output-dir]   (default: build/space)
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
out="${1:-$root/build/space}"
rm -rf "$out"
mkdir -p "$out"
cp "$root/space/Dockerfile" "$root/space/README.md" "$root/pyproject.toml" "$root/LICENSE" "$out/"
cp -R "$root/src" "$out/src"
find "$out" -name "__pycache__" -type d -prune -exec rm -rf {} +
find "$out" -name "*.egg-info" -type d -prune -exec rm -rf {} +
echo "Space folder ready at $out"
echo "Upload with: hf upload <user>/agent-madang $out . --repo-type space"
