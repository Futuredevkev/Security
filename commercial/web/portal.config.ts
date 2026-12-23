import { defineConfig, loadConfigFromFile, mergeConfig } from "vite";

export default defineConfig(async (env) => {
  const base = await loadConfigFromFile(env, "vite.config.ts");
  if (!base) throw new Error("Commercial Vite configuration is missing");
  return mergeConfig(base.config, { root: "portal", publicDir: "public" });
});
