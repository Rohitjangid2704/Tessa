import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

const ignoredByEveryProject = ["node_modules/**", ".next/**", "tests/e2e/**"];

// server-only throws outside a React server build, so tests use the package's own empty module.
const serverOnlyMarker = join(
  dirname(createRequire(import.meta.url).resolve("server-only")),
  "empty.js",
);

export default defineConfig({
  plugins: [react()],
  resolve: { tsconfigPaths: true, alias: { "server-only": serverOnlyMarker } },
  test: {
    projects: [
      {
        extends: true,
        test: {
          name: "unit",
          environment: "jsdom",
          include: ["**/*.test.{ts,tsx}"],
          exclude: [...ignoredByEveryProject, "mocks/server/**"],
          setupFiles: ["./vitest.setup.ts"],
        },
      },
      {
        extends: true,
        test: {
          name: "mock-server",
          environment: "node",
          include: ["mocks/server/**/*.test.ts"],
          exclude: ignoredByEveryProject,
        },
      },
    ],
  },
});
