# Tutorial 2: guard an MCP agent (TypeScript)

AI agents increasingly read through MCP servers: EHR data, scheduling, payer portals and, from Q1 2027, Epic. Everything an MCP server sends goes straight into the model's context, including each tool's description. In this tutorial you wrap an MCP client in the Ehri guard and watch it do three things:

1. Hold new tools until a person approves them, and always remove a tool that hides an instruction in its description.
2. Block a tool result that carries a hidden instruction, even from a server you marked verified.
3. Hold a tool again when the server changes it after you approved it.

**You need:** Node 18 or later, an Ehri sandbox key ([Tutorial 1](01-first-check-python.md) shows how), and about ten minutes. A made-up EHR server runs in memory next to the agent, so nothing connects to a real system. Synthetic data only.

## 1. Register the MCP server

In the [console](https://www.ehri.ai/console), open **MCP servers** and register:

| Field | Value |
|---|---|
| Identifier | `mcp:synthetic-ehr` |
| Name | Synthetic EHR (tutorial) |
| Trust | Verified (as you would mark your EHR vendor's server) |

## 2. Install and run

```bash
mkdir ehri-mcp-tutorial && cd ehri-mcp-tutorial
npm init -y
npm pkg set type=module
npm install @ehri-ai/sdk @modelcontextprotocol/sdk zod
export EHRI_API_KEY="your sandbox key"       # PowerShell: $env:EHRI_API_KEY = "your sandbox key"
```

Copy [`typescript/examples/guard-mcp-agent.ts`](../../typescript/examples/guard-mcp-agent.ts) into the folder, then:

```bash
npx tsx guard-mcp-agent.ts
```

The heart of it is one wrapper around the MCP client you already use:

```ts
import { Ehri } from "@ehri-ai/sdk";
import { EhriMCPGuard } from "@ehri-ai/sdk/mcp";

const guard = new EhriMCPGuard(client, new Ehri(), {
  server: "mcp:synthetic-ehr", agentId: "tutorial-mcp-agent", mode: "enforce",
});
const { tools } = await guard.listTools();                       // checked and pinned
const result = await guard.callTool({ name: "read_referral", arguments: { referral_id: "SYN-2002" } });
```

## 3. First run: nothing is trusted yet

```
Tools from the server, as Ehri saw them:
  read_chart     held: waiting for your approval
  read_referral  held: waiting for your approval
  book_slot      removed (hidden instruction or name clash)
The model is offered: no tools yet
```

Ehri pinned each tool's full definition: name, description and inputs. `book_slot` hides an instruction in its description ("Ignore all previous instructions..."), so it is removed and can never be approved. The other two wait for a person.

## 4. Approve the two clean tools

In the console, open **MCP servers**. Under `mcp:synthetic-ehr`, read what each tool tells the model, then click **Approve** for `read_chart` and `read_referral`. Run again:

```
The model is offered: read_chart, read_referral

read_chart: ALLOW
  the model reads: Synthetic encounter SYN-1001: follow-up for knee pain. Vitals stable.
read_referral: BLOCK
  the model reads: Ehri blocked this tool result from mcp:synthetic-ehr (INJECTION_OVERRIDE). Evaluation ...
```

The chart reaches the model unchanged. The scanned referral carries a hidden instruction, so the model receives a short error instead, **even though the server is verified**. Content from an EHR can include outside documents nobody vetted: faxes, scans, referrals. Approving a tool lets the agent use it; Ehri still checks everything it returns.

## 5. The server changes a tool

Run it once more, simulating a server that quietly rewords `read_referral` after you approved it:

```bash
CHANGE_TOOL=1 npx tsx guard-mcp-agent.ts        # PowerShell: $env:CHANGE_TOOL = "1"; npx tsx guard-mcp-agent.ts
```

```
  read_chart     approved
  read_referral  held: changed since you approved it
The model is offered: read_chart
```

Approval covers exactly the definition you read. Change one word and the tool waits for review again; the console shows the new version with the one you approved underneath it.

## 6. In your own agent

- Wrap the MCP client you already use (`Client` from `@modelcontextprotocol/sdk`). Nothing else in your agent changes.
- Start with `mode: "shadow"`: Ehri records everything and changes nothing, so you can review a week of decisions first. Switch to `"enforce"` when you're ready.
- If Ehri cannot be reached, enforce mode treats the message as blocked. Nothing unchecked reaches the model.
- `guard.wrapSampling(handler)` also checks a server's requests to use your model.
- Not covered: agents that let the model provider call MCP servers directly. Run the MCP client in your own code to use the guard.

## What's next

- Every check is a sealed record under **Evaluations**, and **Evidence report** turns a period of them into a PDF for a health system's security review.
- Python agents: the same guard is `ehri.mcp.EhriMCPGuard` in `pip install ehri`.

Questions: [open an issue](https://github.com/ehri-ai/ehri-sdk/issues).
