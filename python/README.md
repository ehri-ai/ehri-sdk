# ehri (Python)

Ehri™ is AI security for healthcare agents. Every input your agent reads is
**inspected, recorded, then acted on**, in that order, before the model sees it.

```bash
pip install ehri
```

```python
from ehri import Ehri

ehri = Ehri()  # reads EHRI_API_KEY
session = ehri.sessions.start("prior-auth-agent", model="gpt-4o")

decision = session.evaluate(source="patient-portal", content=message)
decision.raise_if_blocked()   # stop here if Ehri says block
```

- Model-agnostic: works in front of any LLM. Ehri never calls a model.
- Fails closed: if Ehri cannot be reached, `evaluate` returns a `block` decision
  (`decision.degraded is True`) rather than letting an unchecked input through.
- Sync (`Ehri`) and async (`AsyncEhri`) clients with the same interface.
- One dependency: `httpx`. Python 3.10+.

## MCP guard

Check everything an MCP server sends before your agent's model reads it. Wrap the
client you already use (official `mcp` package, `Client` or `ClientSession`):

```python
from mcp import Client
from ehri import AsyncEhri
from ehri.mcp import EhriMCPGuard

async with Client("https://ehr.example.com/mcp") as client, AsyncEhri() as ehri:
    guard = EhriMCPGuard(client, ehri, server="mcp:epic-chart", agent_id="prior-auth-agent")
    tools = await guard.list_tools()          # every definition checked and pinned
    result = await guard.call_tool("read_chart", {"encounter_id": "SYN-001"})
```

Register the server first as a source with `source_type="mcp_server"`. In `mode="shadow"`
(default) the guard records everything and changes nothing; in `mode="enforce"` it drops
tools that are not approved or are poisoned, replaces blocked results with a short error,
and marks flagged text as untrusted. Use `guard.wrap_sampling(callback)` as the client's
`sampling_callback` to check a server's requests to use your model. Tested with `mcp` 2.3.

See [`examples/guarded_agent.py`](examples/guarded_agent.py) for a runnable agent, and
[`examples/ehri_guard.py`](examples/ehri_guard.py) for a shared checkpoint to copy into your codebase.

## Get a key

Sign up for a free sandbox at [ehri.ai/signup](https://www.ehri.ai/signup): 10,000 security checks a
month, synthetic data only. Do not send real patient data to a sandbox.

## License

Apache License 2.0. Copyright 2026 Elevare Health AI Inc. Ehri is a trademark of Elevare Health AI Inc.;
the license does not grant rights to use the name or logo.
