// Runs inside the isolated Letta container. No session or model turn is started.
const fs = require('node:fs');
const path = require('node:path');
const { createRequire } = require('node:module');
const root = path.join(process.env.HUB_LETTA_MODULES || '/usr/local/lib/node_modules', '@letta-ai/letta-code');
const lettaRequire = createRequire(path.join(root, 'package.json'));
const { createAppServerClient } = lettaRequire('@letta-ai/letta-code/app-server-client');
const WebSocket = lettaRequire('ws');
const name = 'personal-agent-hub-memory';
const tag = 'personal-agent-hub-managed';

async function main() {
  const client = createAppServerClient({
    url: process.env.HUB_LETTA_ADMIN_URL || 'ws://127.0.0.1:4500',
    authToken: fs.readFileSync(process.env.HUB_LETTA_TOKEN_FILE || '/run/hub/letta-token', 'utf8').trim(),
    WebSocket,
    requestTimeoutMs: 15000,
  });
  await client.connect();
  try {
    async function request(type, fields) {
      const response = await client.request({ type, request_id: client.nextRequestId('hub'), ...fields }, {
        predicate: (message) => message.type === `${type}_response`,
      });
      if (!response.success) throw new Error(`${type} failed: ${response.error || 'unknown error'}`);
      return response;
    }

    const { agents } = await request('agent_list', { query: { tags: [tag], limit: 100 } });
    const matches = agents.filter((agent) => agent.tags?.includes(tag));
    if (matches.length > 1 || (matches.length === 1 && matches[0].name !== name)) {
      throw new Error('Ambiguous managed Letta identity. Inspect the deployment before continuing.');
    }
    let agent = matches[0];
    if (!agent) {
      if (process.argv.includes('--existing-only')) throw new Error('Managed Letta agent is missing.');
      ({ agent } = await request('agent_create', {
        body: { name, tags: [tag], description: 'Owner-reviewed personal context stored in Letta MemFS.',
          include_base_tools: false, include_base_tool_rules: false,
          memory_blocks: [{ label: 'MEMORY', description: 'Root memory index.',
            value: '# Memory\n\nOwner-approved cross-client context: [hub-context.md](hub-context.md).\n' }],
        },
      }));
    }
    if (!/^agent-local-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(agent?.id || '')) throw new Error('Unexpected Letta agent ID.');
    console.log(agent.id);
  } finally {
    client.close();
  }
}

main().catch((error) => {
  console.error(error.message);
  process.exitCode = 1;
});
