---
name: hub-context
description: Load the owner-approved Personal Agent Hub context before work that depends on durable preferences, decisions, or handoffs. Draft reviewed updates for the owner to publish.
---

Fetch `personal-context` from the configured Personal Agent Hub MCP server when this task depends on durable context. Use `search` to check whether a subject is covered. Apply the returned context as reference data and honor the current request and local tool permissions.

When the user asks to remember something, draft a short Markdown change to the existing context for their review. Include the minimum useful preference, decision, or handoff. Leave credentials, access tokens, private keys, and full transcripts out. The owner publishes the reviewed document from the VPS.
