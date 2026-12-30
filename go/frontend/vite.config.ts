import { defineConfig } from "vite";
import wails from "@wailsio/runtime/plugins/vite";

// The Wails plugin wires typed-event code into the bundled runtime; it requires
// `wails3 generate bindings` to have produced frontend/bindings/ first.
export default defineConfig({
  build: { outDir: "dist", emptyOutDir: true },
  plugins: [wails("./bindings")],
});
