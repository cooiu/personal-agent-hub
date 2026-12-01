#!/usr/bin/env bash
# Run as the dedicated tunnel user. Configure upstream access in Platform first.
set -euo pipefail
umask 077
if [[ $# != 4 ]]; then
    printf '%s\n' 'Usage: run-openai-tunnel.sh TUNNEL_ID /absolute/mcp.sock /absolute/runtime-api-key /absolute/hub-reader-token' >&2
    exit 2
fi
[[ $1 =~ ^tunnel_([a-z0-9]{4}_)?[a-z0-9]{32}$ && $2 == /* && -S $2 && $2 != *,* ]]
for credential in "$3" "$4"; do
    [[ $credential == /* && -f $credential && ! -L $credential && -O $credential ]]
    mode=$(stat -c '%a' -- "$credential")
    [[ $mode == 400 || $mode == 600 ]]
done
# Remove inherited config, credentials and proxy variables from the poller environment.
exec env -i PATH="$PATH" LANG=C.UTF-8 tunnel-client-runtime run \
    --control-plane.tunnel-id="$1" \
    --control-plane.api-key="file:$3" \
    --control-plane.poll-channel=main \
    --mcp.server-url="channel=main,url=http://localhost/mcp,unix-socket=$2" \
    --mcp.extra-headers="X-Hub-Tunnel-Key: file:$4" \
    --mcp.oauth-discovery=disabled \
    --health.listen-addr=127.0.0.1:9967
