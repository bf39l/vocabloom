import { defineConfig } from "vitest/config";

// Vitest owns the unit tests under src/ (render.test.ts); the e2e/*.spec.ts
// files belong to Playwright and must not be collected here.
export default defineConfig({
  test: {
    include: ["src/**/*.test.ts"],
  },
});
