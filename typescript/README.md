# @ehri-ai/sdk (TypeScript)

Ehri™ is AI security for healthcare agents. It checks every input before your agent's model reads it, blocks or flags what should not get through, and keeps a tamper-evident record of each decision.

This package is the TypeScript client for the Ehri API, with an **MCP guard** that wraps the official MCP client.

```bash
npm install @ehri-ai/sdk
```

## Check an input

```ts
import { Ehri } from "@ehri-ai/sdk";

const ehri = new Ehri();                                   // reads EHRI_API_KEY
const { session_id } = await ehri.startSession("prior-auth-agent");

const decision = await ehri.evaluate(session_id, { source: "patient-portal", content: message });
if (decision.decision === "block") throw new Error("Ehri blocked this input");
// decision.degraded is true when Ehri could not be reached: it fails closed with a block.
```

## Guard an MCP client

```ts
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { Ehri } from "@ehri-ai/sdk";
import { EhriMCPGuard } from "@ehri-ai/sdk/mcp";

const guard = new EhriMCPGuard(client, new Ehri(), { server: "mcp:epic-chart", agentId: "prior-auth-agent" });
const { tools } = await guard.listTools();      // every tool definition checked and pinned
const result = await guard.callTool({ name: "read_chart", arguments: { encounter_id: "SYN-001" } });
```

- Register the MCP server in the Ehri console first (MCP servers page).
- `mode: "shadow"` (default) records everything and changes nothing. `mode: "enforce"` drops tools that are not approved or are poisoned, replaces blocked results with a short error, and marks flagged text as untrusted.
- `guard.wrapSampling(handler)` checks a server's requests to use your model.
- Fails closed: if Ehri cannot be reached, enforce mode treats the message as blocked.
- No runtime dependencies. Node 18 or later. Tested with `@modelcontextprotocol/sdk` 1.32 and zod 4.

## Get a key

Sign up for a free sandbox at [ehri.ai/signup](https://www.ehri.ai/signup): 10,000 security checks a month, synthetic data only. Do not send real patient data to a sandbox.

## License

Apache License 2.0. Copyright 2026 Elevare Health AI Inc. Ehri is a trademark of Elevare Health AI Inc.; the license does not grant rights to use the name or logo.
