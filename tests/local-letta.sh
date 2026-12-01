#!/usr/bin/env bash
# Exercise the actual pinned Letta package outside Docker with no provider credentials.
set -euo pipefail
if [[ $# != 3 ]]; then
    echo 'Usage: local-letta.sh /absolute/node-bin-dir /absolute/node_modules /absolute/venv-python' >&2
    exit 2
fi
repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
work=$(mktemp -d)
server_pid=''
cleanup() {
    if [[ -n $server_pid ]]; then
        kill "$server_pid" 2>/dev/null || true
        wait "$server_pid" 2>/dev/null || true
    fi
    rm -r -- "$work"
}
trap cleanup EXIT
umask 077
mkdir -p "$work/letta" "$work/published"
openssl rand -hex 32 > "$work/admin-token"
port=$("$3" -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')
export PATH="$1:/usr/bin:/bin"
let="${2%/}/.bin/letta"
env -i PATH="$PATH" HOME="$work/letta" LETTA_LOCAL_BACKEND_DIR="$work/letta/local" \
    DISABLE_AUTOUPDATER=1 LETTA_TELEMETRY_DISABLED=1 \
    "$let" server --backend local --listen "ws://127.0.0.1:$port" \
    --ws-auth capability-token --ws-token-file "$work/admin-token" >"$work/letta.log" 2>&1 &
server_pid=$!
for _ in {1..100}; do
    if curl -fsS "http://127.0.0.1:$port/readyz" >/dev/null 2>&1; then break; fi
    kill -0 "$server_pid" 2>/dev/null || { cat "$work/letta.log" >&2; exit 1; }
    sleep 0.2
done
curl -fsS "http://127.0.0.1:$port/readyz" >/dev/null
export HUB_LETTA_MODULES="$2" HUB_LETTA_ADMIN_URL="ws://127.0.0.1:$port" HUB_LETTA_TOKEN_FILE="$work/admin-token"
agent_id=$(node "$repo/letta/bootstrap.cjs")
[[ $(node "$repo/letta/bootstrap.cjs" --existing-only) == "$agent_id" ]]
[[ $(node "$repo/letta/bootstrap.cjs") == "$agent_id" ]]
"$3" "$repo/tests/local_letta.py" "$work" "$agent_id"
