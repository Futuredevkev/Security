import type { FrigateConfig } from "@/types/frigateConfig";

// The security reader verifies a named administrator session on the server.
// It does not need an inference provider.
export function chatAvailability(config?: FrigateConfig) {
  const local = config?.auth?.enabled === true;
  const assistant = Object.values(config?.genai ?? {}).some((agent) =>
    agent?.roles?.includes("chat"),
  );
  return { local, assistant, available: local || assistant };
}
