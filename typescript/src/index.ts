/**
 * Ehri TypeScript SDK. A small client for the Ehri API, plus the MCP guard
 * (import from "@ehri-ai/sdk/mcp").
 *
 *   const ehri = new Ehri();   // reads EHRI_API_KEY
 *   const session = await ehri.startSession("prior-auth-agent");
 *   const d = await ehri.evaluate(session.session_id, { source: "patient-portal", content });
 *
 * Fail closed: if Ehri cannot be reached, evaluate and mcpCheck return a block
 * decision with degraded = true (on_error "block", the default), so an outage
 * never lets an unchecked input through.
 *
 * Copyright 2026 Elevare Health AI Inc. Licensed under the Apache License, Version 2.0.
 */

export const DEFAULT_BASE_URL = "https://api.ehri.ai";
export const VERSION = "0.1.0";

export type DecisionValue = "allow" | "flag" | "block";

export interface Finding { code: string; severity: string; message: string }

export interface Decision {
  decision: DecisionValue;
  trust_tag: string;
  findings: Finding[];
  session_id: string;
  evaluation_id?: string;
  record?: { hash: string; content_fingerprint: string; prev_hash: string; recorded_at: string };
  engine_version?: string;
  /** True when Ehri could not be reached and the SDK failed closed. Nothing was recorded. */
  degraded?: boolean;
  error?: string;
}

export interface ToolVerdict {
  name: string;
  definition_hash: string;
  /** "approved", "pending" (new or changed, awaiting approval), "rejected" or "unregistered". */
  status: string;
  changed: boolean;
  shadowing: boolean;
  findings: string[];
  /** What an enforcing client does with the tool. */
  action: "allow" | "hold" | "remove";
  pin_id: string | null;
}

export interface McpCheck extends Decision {
  kind: string;
  tools?: ToolVerdict[];
}

export class EhriError extends Error {
  constructor(message: string, readonly status: number, readonly code: string) {
    super(message);
    this.name = "EhriError";
  }
}

export interface EhriOptions {
  apiKey?: string;
  baseUrl?: string;
  timeoutMs?: number;
  /** "block" (default): fail closed with a block decision. "raise": throw instead. */
  onError?: "block" | "raise";
  fetch?: typeof fetch;
}

export class Ehri {
  readonly baseUrl: string;
  private readonly key: string;
  private readonly timeoutMs: number;
  private readonly onError: "block" | "raise";
  private readonly fetchImpl: typeof fetch;

  constructor(opts: EhriOptions = {}) {
    const key = (opts.apiKey ?? process.env.EHRI_API_KEY ?? "").trim();
    if (!key.startsWith("ehri_sk_")) throw new Error("An Ehri API key (starting with 'ehri_sk_') is required. Pass apiKey or set EHRI_API_KEY.");
    this.key = key;
    this.baseUrl = (opts.baseUrl ?? process.env.EHRI_BASE_URL ?? DEFAULT_BASE_URL).replace(/\/+$/, "");
    this.timeoutMs = opts.timeoutMs ?? 10_000;
    this.onError = opts.onError ?? "block";
    this.fetchImpl = opts.fetch ?? fetch;
  }

  toJSON() { return { baseUrl: this.baseUrl }; } // never serialize the key

  private async request<T>(method: string, path: string, body?: unknown): Promise<T> {
    const res = await this.fetchImpl(`${this.baseUrl}/api/v1${path}`, {
      method,
      headers: { authorization: `Bearer ${this.key}`, "content-type": "application/json", "user-agent": `ehri-ts/${VERSION}` },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: AbortSignal.timeout(this.timeoutMs),
    });
    const data = await res.json().catch(() => null) as { error?: { code?: string; message?: string } } | null;
    if (!res.ok) throw new EhriError(data?.error?.message ?? `Ehri returned ${res.status}`, res.status, data?.error?.code ?? "error");
    return data as T;
  }

  private failClosed(sessionId: string, err: unknown): Decision {
    if (this.onError === "raise") throw err;
    return { decision: "block", trust_tag: "unverified", findings: [], session_id: sessionId, degraded: true,
      error: err instanceof Error ? err.message : String(err) };
  }

  startSession(agentId: string, opts: { model?: string; purpose?: string } = {}): Promise<{ session_id: string }> {
    return this.request("POST", "/session/start", { agent_id: agentId, ...opts });
  }

  async evaluate(sessionId: string, input: { source: string; content: string; contentType?: string }): Promise<Decision> {
    try {
      return await this.request<Decision>("POST", "/input/evaluate", {
        session_id: sessionId, source: { identifier: input.source }, content: input.content, content_type: input.contentType ?? "text" });
    } catch (err) {
      if (err instanceof EhriError && err.status < 500 && err.status !== 429) throw err; // a mistake in the request, not an outage
      return this.failClosed(sessionId, err);
    }
  }

  /** Check one MCP message. See EhriMCPGuard in "@ehri-ai/sdk/mcp", which calls this for you. */
  async mcpCheck(body: { session_id: string; kind: string; server: { identifier: string }; [k: string]: unknown }): Promise<McpCheck> {
    try {
      const r = await this.request<McpCheck & { server?: unknown }>("POST", "/mcp/check", body);
      return r;
    } catch (err) {
      if (err instanceof EhriError && err.status < 500 && err.status !== 429) throw err;
      return { ...this.failClosed(body.session_id, err), kind: body.kind };
    }
  }
}

export { EhriMCPGuard, wrapUntrusted } from "./mcp.js";
