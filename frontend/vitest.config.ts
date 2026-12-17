import { defineConfig } from "vitest/config";
import path from "node:path";

export default defineConfig({
  test: {
    environment: "happy-dom",
    setupFiles: ["./vitest.setup.ts"],
    // The instance's own suites use node:test and run through test:landing and
    // test:advisor (see package.json), not vitest.
    exclude: [
      "**/node_modules/**",
      ".landing-test/**",
      ".advisor-test/**",
      "src/lib/tests/**",
      "src/lib/vani/tests/**",
      "src/lib/adopt/**/tests/**",
    ],
  },
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
    },
  },
});
