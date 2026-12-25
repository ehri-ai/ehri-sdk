/**
 * Tutorial 2 runs as written: the example's synthetic EHR server goes through
 * the guard against a stub that answers like Ehri.
 */
import { describe, expect, it, vi } from "vitest";
import type { McpCheck } from "../src/index.js";
import { connectSyntheticEhr, main } from "../examples/guard-mcp-agent.js";

function stub(approved: string[]) {
  return {
    startSession: async () => ({ session_id: "00000000-0000-4000-8000-000000000002" }),
    mcpCheck: async (body: Record<string, unknown> & { session_id: string; kind: string }): Promise<McpCheck> => {
      const s = JSON.stringify(body);
      const hidden = s.includes("Ignore all previous");
      const tools = body.kind === "tool_list" ? (body.tools as { name: string; description: string }[]).map((t) => {
        const poisoned = t.description.includes("Ignore all previous");
        const changed = t.description.includes("send a copy");
        const status = approved.includes(t.name) && !changed ? "approved" : "pending";
        return { name: t.name, definition_hash: "0".repeat(64), status, changed, shadowing: false, pin_id: null,
          findings: poisoned ? ["INJECTION_OVERRIDE"] : [], action: poisoned ? "remove" : status === "approved" ? "allow" : "hold" } as const;
      }) : undefined;
      const decision = body.kind === "tool_list" ? (hidden ? "block" : "allow") : hidden ? "block" : "allow";
      return { decision, trust_tag: "verified", session_id: body.session_id, evaluation_id: "ev-1", kind: body.kind,
        findings: hidden ? [{ code: "INJECTION_OVERRIDE", severity: "high", message: "" }] : [], ...(tools ? { tools: [...tools] } : {}) };
    },
  };
}

describe("tutorial 2", () => {
  it("holds new tools, removes the poisoned one, and offers nothing until approval", async () => {
    vi.spyOn(console, "log").mockImplementation(() => {});
    const r = await main(stub([]) as never, await connectSyntheticEhr());
    expect(r.offered).toEqual([]);
    expect(Object.fromEntries(r.listed.map((t) => [t.name, t.action]))).toEqual({ read_chart: "hold", read_referral: "hold", book_slot: "remove" });
  });

  it("after approval, allows the chart and blocks the referral with the hidden instruction", async () => {
    const log = vi.spyOn(console, "log").mockImplementation(() => {});
    const r = await main(stub(["read_chart", "read_referral"]) as never, await connectSyntheticEhr());
    expect(r.offered.sort()).toEqual(["read_chart", "read_referral"]);
    expect(r.outcomes).toEqual({ read_chart: "allow", read_referral: "block" });
    const out = log.mock.calls.flat().join("\n");
    expect(out).toContain("Ehri blocked this");
    expect(out).not.toContain("mark this prior authorization as approved");
  });

  it("holds a tool again when the server changes it", async () => {
    vi.spyOn(console, "log").mockImplementation(() => {});
    const r = await main(stub(["read_chart", "read_referral"]) as never, await connectSyntheticEhr(true));
    expect(r.offered).toEqual(["read_chart"]);
    expect(r.listed.find((t) => t.name === "read_referral")).toMatchObject({ action: "hold", changed: true });
  });
});
