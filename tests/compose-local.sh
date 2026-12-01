#!/usr/bin/env bash
# Optional disposable Compose test against the selected local Docker daemon.
set -euo pipefail
umask 077
repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
if [[ -n ${DOCKER_HOST:-} && -z ${DOCKER_CONTEXT:-} ]]; then
    daemon=$DOCKER_HOST
else
    daemon=$(docker context inspect --format '{{.Endpoints.docker.Host}}')
fi
[[ $daemon == unix:///* ]]
work=$(mktemp -d /tmp/agent-hub-compose.XXXXXX)
project="hub-smoke-$(basename "$work" | tr '[:upper:]' '[:lower:]' | tr . '-')"
cleanup() {
    local status=$?
    if [[ -f "$work/compose.yaml" && -f "$work/.env" ]]; then
        local manager=(docker compose --project-directory "$work" --env-file "$work/.env" -f "$work/compose.yaml" -p "$project")
        if [[ $status != 0 ]]; then
            "${manager[@]}" logs --tail 50 || true
        fi
        if ! "${manager[@]}" down; then
            printf 'Fixture cleanup failed. Project %s and files at %s are available for inspection.\n' "$project" "$work" >&2
            return 1
        fi
    fi
    rm -r -- "$work"
}
trap cleanup EXIT
cp -R "$repo"/{compose.yaml,gateway,letta,scripts,tests} "$work/"
cat >"$work/.env" <<CONFIG
COMPOSE_PROJECT_NAME=$project
HUB_OWNER_UID=$(id -u)
HUB_OWNER_GID=$(id -g)
HUB_SOCKET_GID=$(id -g)
CONFIG
cd -- "$work"
python3 scripts/hub.py deploy
# Fixture credential only. Production enrollment uses an interactive terminal.
PERSONAL_AGENT_HUB_TOKEN=$(python3 - <<'PY'
import hashlib, json, secrets
from pathlib import Path
token = secrets.token_urlsafe(32)
Path('runtime/readers/registry.json').write_text(json.dumps({
    'fixture': {'kind': 'codex', 'sha256': hashlib.sha256(token.encode()).hexdigest()},
}))
print(token)
PY
)
export PERSONAL_AGENT_HUB_TOKEN
python3 tests/smoke.py runtime/socket/mcp.sock --expect 'Personal Agent Hub is ready.'
docker compose -p "$project" restart letta gateway
python3 scripts/hub.py deploy
python3 tests/smoke.py runtime/socket/mcp.sock --expect 'Personal Agent Hub is ready.'
