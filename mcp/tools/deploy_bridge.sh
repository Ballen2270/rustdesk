#!/bin/zsh
# deploy_bridge.sh — one command to get a working `bridge` binary in place.
#
# Priority: keep an existing target/release/bridge; else download the newest
# successful CI build of the spike workflow from the fork (gh must be
# authenticated); else build locally. Ends with a 3-second smoke test on a
# throwaway port — success prints "[bridge] listening".
#
# Usage:  mcp/tools/deploy_bridge.sh [--force]
#   --force  redownload/rebuild even when a binary already exists
set -euo pipefail

REPO_ROOT="${0:A:h:h:h}"
DEST="$REPO_ROOT/target/release/bridge"
FORK_REPO="Ballen2270/rustdesk"
WORKFLOW="spike.yml"
ARTIFACT="mhxy-bridge-macos-aarch64"

FORCE=0
[[ "${1:-}" == "--force" ]] && FORCE=1

smoke() {
  local tmp_log pid
  tmp_log=$(mktemp)
  "$DEST" 127.0.0.1 dummy >"$tmp_log" 2>&1 &
  pid=$!
  sleep 3
  kill "$pid" 2>/dev/null || true
  wait "$pid" 2>/dev/null || true
  if grep -q "\[bridge\] listening" "$tmp_log"; then
    echo "smoke: OK"
    rm -f "$tmp_log"
    return 0
  fi
  echo "smoke: FAILED — banner not found:" >&2
  head -5 "$tmp_log" >&2
  rm -f "$tmp_log"
  return 1
}

if [[ $FORCE -eq 0 && -x "$DEST" ]]; then
  echo "already present: $DEST ($(stat -f %Sm "$DEST"))"
  smoke
  exit 0
fi

mkdir -p "$REPO_ROOT/target/release"

if command -v gh >/dev/null 2>&1 && gh auth status >/dev/null 2>&1; then
  echo "downloading latest successful CI build ($WORKFLOW)…"
  tmp=$(mktemp -d)
  run_id=$(gh run list --repo "$FORK_REPO" --workflow "$WORKFLOW" \
             --status success --limit 1 --json databaseId -q '.[0].databaseId')
  [[ -n "$run_id" ]] || { echo "no successful CI run found" >&2; exit 1; }
  gh run download "$run_id" --repo "$FORK_REPO" -n "$ARTIFACT" -D "$tmp"
  tarball=("$tmp"/*.tar.gz)
  tar -xzf "$tarball[1]" -C "$tmp"
  mv "$tmp/bundle/bridge" "$DEST"
  chmod +x "$DEST"
  rm -rf "$tmp"
  echo "deployed CI build -> $DEST"
  smoke
  exit 0
fi

echo "gh not available/authenticated — building locally (cargo)…"
(cd "$REPO_ROOT" && cargo build --release --bin bridge)
echo "deployed local build -> $DEST"
smoke
