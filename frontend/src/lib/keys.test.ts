import { describe, expect, it } from "vitest";

import { type OwnKeys, type Stores, forgetKeys, keyProblems, keysMessage, loadKeys, saveKeys } from "./keys";
import type { ProviderOption, ServerEvent } from "./protocol";
import { initialState, reduce } from "./state";

/** Storage in memory, as a browser tab has it. */
class Memory implements Storage {
  private items = new Map<string, string>();
  get length() {
    return this.items.size;
  }
  clear() {
    this.items.clear();
  }
  getItem(key: string) {
    return this.items.get(key) ?? null;
  }
  key(index: number) {
    return [...this.items.keys()][index] ?? null;
  }
  removeItem(key: string) {
    this.items.delete(key);
  }
  setItem(key: string, value: string) {
    this.items.set(key, value);
  }
}

const stores = (): Stores & { tab: Memory; browser: Memory } => ({ tab: new Memory(), browser: new Memory() });

const KEYS: OwnKeys = {
  provider: "openrouter",
  apiKey: "test-openrouter-key-0123",
  agentModel: "",
  judgeModel: "",
  deepgramKey: "",
  remember: false,
};

const PROVIDERS: ProviderOption[] = [
  {
    id: "openrouter",
    label: "OpenRouter",
    key_url: "https://openrouter.ai/settings/keys",
    agent_model: "google/gemma-4-31b-it",
    judge_model: "google/gemini-3.6-flash",
    hosted_reranker: true,
    measured: true,
  },
  { id: "elsewhere", label: "Elsewhere", key_url: "https://example.com", agent_model: "", judge_model: "", hosted_reranker: false, measured: false },
];

describe("keys kept in the browser", () => {
  it("stay with the tab unless the visitor asks to keep them", () => {
    const where = stores();
    saveKeys(KEYS, where);
    expect(where.browser.length).toBe(0);
    expect(loadKeys(where)).toEqual(KEYS);

    // Kept for later, they leave the tab's storage: one copy, in the place the visitor chose.
    saveKeys({ ...KEYS, remember: true }, where);
    expect(where.tab.length).toBe(0);
    expect(loadKeys(where)?.remember).toBe(true);

    // And asked to stay with the tab again, they leave the browser's storage.
    saveKeys(KEYS, where);
    expect(where.browser.length).toBe(0);
  });

  it("are gone from both places once forgotten, and anything unreadable counts as none", () => {
    const where = stores();
    where.tab.setItem("fernhill.keys", JSON.stringify(KEYS));
    where.browser.setItem("fernhill.keys", JSON.stringify({ ...KEYS, remember: true }));
    forgetKeys(where);
    expect([where.tab.length, where.browser.length, loadKeys(where)]).toEqual([0, 0, null]);

    where.tab.setItem("fernhill.keys", "{not json");
    where.browser.setItem("fernhill.keys", JSON.stringify({ provider: "openrouter", apiKey: "short" }));
    expect(loadKeys(where)).toBeNull();
  });

  it("work when the browser blocks its storage", () => {
    saveKeys(KEYS, { tab: null, browser: null });
    expect(loadKeys({ tab: null, browser: null })).toBeNull();
  });
});

describe("keys on their way to the server", () => {
  it("go without the spaces a paste brings, and without an empty Deepgram key", () => {
    expect(keysMessage({ ...KEYS, apiKey: " test-openrouter-key-0123\n", agentModel: " acme/m " })).toEqual({
      type: "keys.set",
      provider: "openrouter",
      api_key: "test-openrouter-key-0123",
      agent_model: "acme/m",
      judge_model: "",
      deepgram_key: null,
    });
  });

  it("are not sent while something about them is plainly wrong", () => {
    expect(keyProblems(KEYS, PROVIDERS)).toEqual([]);
    expect(keyProblems({ ...KEYS, apiKey: "  ", deepgramKey: "dg" }, PROVIDERS)).toEqual([
      "Paste your OpenRouter API key.",
      "The Deepgram key is too short to be one.",
    ]);
    // A provider that suggests no models needs both named.
    expect(keyProblems({ ...KEYS, provider: "elsewhere" }, PROVIDERS)).toEqual([
      "Name a model for the agent.",
      "Name a model for the judge.",
    ]);
    expect(keyProblems({ ...KEYS, provider: "gone" }, PROVIDERS)[0]).toBe("Pick a provider.");
  });
});

const ready = (extra: Record<string, unknown>) =>
  ({
    type: "session.ready",
    seq: 0,
    ts: 0,
    turn_id: null,
    session_id: "s1",
    last_seq: 0,
    customer: null,
    tickets: [],
    busy: false,
    resumable: false,
    fault_injection: false,
    voice: false,
    byok: true,
    providers: PROVIDERS,
    keys: null,
    ...extra,
  }) as ServerEvent;

const status = (state: Record<string, unknown>, problems: string[] = []) =>
  ({
    type: "keys.status",
    seq: 0,
    ts: 0,
    turn_id: null,
    state: { ready: false, provider: null, agent_model: null, fallback_model: null, judge_model: null, reranker: null, voice: false, credit_usd: null, notes: [], ...state },
    problems,
  }) as ServerEvent;

describe("the state of a conversation that runs on the visitor's keys", () => {
  it("follows what the server says of the keys, and offers voice with a Deepgram key", () => {
    let state = reduce(initialState, { type: "event", event: ready({}) });
    expect([state.byok.on, state.byok.keys, state.voice.offered]).toEqual([true, null, false]);

    state = reduce(state, { type: "keys-sent" });
    expect(state.byok.checking).toBe(true);
    state = reduce(state, { type: "event", event: status({}, ["OpenRouter did not accept this key."]) });
    expect([state.byok.checking, state.byok.problems, state.byok.keys?.ready]).toEqual([false, ["OpenRouter did not accept this key."], false]);

    state = reduce(state, { type: "keys-sent" });
    expect(state.byok.problems).toEqual([]);
    state = reduce(state, { type: "event", event: status({ ready: true, provider: "openrouter", voice: true }) });
    expect([state.byok.keys?.ready, state.voice.offered]).toEqual([true, true]);
  });

  it("stops waiting when the server could not read the keys at all", () => {
    let state = reduce(initialState, { type: "event", event: ready({}) });
    state = reduce(state, { type: "keys-sent" });
    const error = { type: "error", seq: 0, ts: 0, turn_id: null, code: "bad_message", message: "no", client_id: null, chunk_id: null } as ServerEvent;
    state = reduce(state, { type: "event", event: error });
    expect([state.byok.checking, state.byok.problems.length, state.notice]).toEqual([false, 1, null]);
  });

  it("leaves voice to the server's own word where the server holds its own keys", () => {
    let state = reduce(initialState, { type: "event", event: ready({ byok: false, providers: [], voice: true }) });
    state = reduce(state, { type: "event", event: status({ ready: true, voice: false }) });
    expect(state.voice.offered).toBe(true);
  });
});
