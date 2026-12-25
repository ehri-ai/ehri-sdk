import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";

const src = (f: string) => fileURLToPath(new URL(`./src/${f}`, import.meta.url));
export default defineConfig({
  // Examples import the published package names; tests point them at the source.
  resolve: { alias: [{ find: /^@ehri-ai\/sdk\/mcp$/, replacement: src("mcp.ts") }, { find: /^@ehri-ai\/sdk$/, replacement: src("index.ts") }] },
  test: { include: ["test/**/*.test.ts"], root: import.meta.dirname },
});
