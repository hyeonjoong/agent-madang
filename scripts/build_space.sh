#!/usr/bin/env bash
# Assemble a folder to upload to a Hugging Face Space.
#
#   scripts/build_space.sh demo   [output-dir]   static Space: the engine in the browser (default)
#   scripts/build_space.sh server [output-dir]   Docker Space: the full HTTP server
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
kind="${1:-demo}"
out="${2:-$root/build/space-$kind}"
rm -rf "$out"
mkdir -p "$out"
case "$kind" in
  demo)
    cp "$root/space/demo/index.html" "$root/space/demo/README.md" "$out/"
    # The page unpacks this archive into Pyodide and imports the package from it.
    (cd "$root/src" && find madang -name "*.py" | sort | zip -q -X "$out/madang.zip" -@)
    ;;
  server)
    cp "$root/space/server/Dockerfile" "$root/space/server/README.md" "$root/pyproject.toml" "$root/LICENSE" "$out/"
    cp -R "$root/src" "$out/src"
    find "$out" -name "__pycache__" -type d -prune -exec rm -rf {} +
    find "$out" -name "*.egg-info" -type d -prune -exec rm -rf {} +
    ;;
  *)
    echo "usage: scripts/build_space.sh demo|server [output-dir]" >&2
    exit 2
    ;;
esac
echo "Space folder ready at $out"
echo "Upload with: hf upload <user>/<space> $out . --repo-type space"
