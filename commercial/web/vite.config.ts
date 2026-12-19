import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { resolve } from "node:path";

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      "@/lib/utils": resolve("src/utils.ts"),
      "@ui": resolve("../../web/src/components/ui"),
    },
    dedupe: [
      "react",
      "react-dom",
      "class-variance-authority",
      "@radix-ui/react-slot",
    ],
  },
});
