import { describe, expect, it, vi } from "vitest";

vi.mock("@/lib/language-stacks", async (orig) => {
  const real = await orig<typeof import("@/lib/language-stacks")>();
  return {
    ...real,
    buildConfigsForLanguageStack: () => ({
      stt: { provider: "bhashini" },
      tts: { provider: "bhashini" },
      llm: { provider: "kenpath" },
    }),
  };
});

import { agentToForm, formToAgentCreatePayload } from "@/lib/agent-mapper";
import type { AgentApiResponse } from "@/lib/api-types";
import { DEFAULT_FORM } from "@/lib/wizard-data";

const form = { ...DEFAULT_FORM, name: "MahaVistaar", primaryLang: "mr", langs: ["mr"] };

describe("keypad input (behaviour.dtmf)", () => {
  it("is off by default and still sent, so a save never drops it", () => {
    const payload = formToAgentCreatePayload(form, {} as never);
    expect(payload.config.behaviour.dtmf).toEqual({ enabled: false, timeout_secs: 3 });
  });

  it("sends the toggle and pause", () => {
    const payload = formToAgentCreatePayload({ ...form, keypadInput: true, keypadTimeoutSecs: 4 }, {} as never);
    expect(payload.config.behaviour.dtmf).toEqual({ enabled: true, timeout_secs: 4 });
  });

  it("reads a saved agent back into the form", () => {
    const payload = formToAgentCreatePayload({ ...form, keypadInput: true }, {} as never);
    const back = agentToForm({ id: "a1", ...payload } as unknown as AgentApiResponse);
    expect(back.keypadInput).toBe(true);
    expect(back.keypadTimeoutSecs).toBe(3);
  });

  it("treats agents saved before this change as off", () => {
    const payload = formToAgentCreatePayload(form, {} as never);
    const behaviour = { ...(payload.config.behaviour as Record<string, unknown>) };
    delete behaviour.dtmf;
    const legacy = { id: "a2", ...payload, config: { ...payload.config, behaviour } };
    expect(agentToForm(legacy as unknown as AgentApiResponse).keypadInput).toBe(false);
  });
});
