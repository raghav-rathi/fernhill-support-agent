/**
 * The visitor's own API keys, on a server that holds no keys of its own. The page keeps them in
 * this browser, for this tab or, if the visitor asks, until they are forgotten, and hands them
 * to the server each time it connects. The server keeps them in memory while the conversation is
 * open, and writes them nowhere.
 */

import type { KeyState, KeysSet, ProviderOption } from "./protocol";

export interface OwnKeys {
  provider: string; // the ID of one of the providers the server offers
  apiKey: string;
  agentModel: string; // empty: the provider's suggestion
  judgeModel: string; // empty: the provider's suggestion
  deepgramKey: string; // empty: no voice
  remember: boolean; // kept in this browser past this tab
}

/** The lengths the server takes. Anything else is a slip of the paste and is not sent. */
export const MIN_KEY_LENGTH = 8;
const MAX_KEY_LENGTH = 512;
const MAX_MODEL_LENGTH = 200;

const STORE = "fernhill.keys";

/** Where keys may be kept: this tab, and this browser. Either can be blocked, and is then null. */
export interface Stores {
  tab: Storage | null;
  browser: Storage | null;
}

export function browserStores(): Stores {
  const open = (get: () => Storage): Storage | null => {
    try {
      return get();
    } catch {
      return null;
    }
  };
  return { tab: open(() => window.sessionStorage), browser: open(() => window.localStorage) };
}

function text(value: unknown): string {
  return typeof value === "string" ? value : "";
}

function parse(raw: string | null): OwnKeys | null {
  if (!raw) return null;
  try {
    const value = JSON.parse(raw) as Record<string, unknown>;
    const apiKey = text(value.apiKey);
    if (!text(value.provider) || apiKey.length < MIN_KEY_LENGTH) return null;
    return {
      provider: text(value.provider),
      apiKey,
      agentModel: text(value.agentModel),
      judgeModel: text(value.judgeModel),
      deepgramKey: text(value.deepgramKey),
      remember: value.remember === true,
    };
  } catch {
    return null; // written by something else, or cut off: no keys
  }
}

function read(store: Storage | null): string | null {
  try {
    return store?.getItem(STORE) ?? null;
  } catch {
    return null;
  }
}

/** The keys this browser holds, from this tab first. Null when it holds none. */
export function loadKeys(stores: Stores = browserStores()): OwnKeys | null {
  return parse(read(stores.tab)) ?? parse(read(stores.browser));
}

/** Keep the keys where the visitor chose, and take them out of the other place. */
export function saveKeys(keys: OwnKeys, stores: Stores = browserStores()): void {
  const [keep, drop] = keys.remember ? [stores.browser, stores.tab] : [stores.tab, stores.browser];
  try {
    drop?.removeItem(STORE);
  } catch {
    // blocked: there is nothing in it to take out
  }
  try {
    keep?.setItem(STORE, JSON.stringify(keys));
  } catch {
    // blocked or full: the keys last as long as the page, and the visitor gives them again
  }
}

export function forgetKeys(stores: Stores = browserStores()): void {
  for (const store of [stores.tab, stores.browser]) {
    try {
      store?.removeItem(STORE);
    } catch {
      // see saveKeys
    }
  }
}

/** The message that hands the keys to the server. Spaces a paste brings along stay behind. */
export function keysMessage(keys: OwnKeys): KeysSet {
  return {
    type: "keys.set",
    provider: keys.provider,
    api_key: keys.apiKey.trim(),
    agent_model: keys.agentModel.trim(),
    judge_model: keys.judgeModel.trim(),
    deepgram_key: keys.deepgramKey.trim() || null,
  };
}

/** What is wrong with keys before they are sent, in words for the visitor. Empty when nothing is. */
export function keyProblems(keys: OwnKeys, providers: ProviderOption[]): string[] {
  const problems: string[] = [];
  const provider = providers.find((p) => p.id === keys.provider);
  if (!provider) problems.push("Pick a provider.");
  const apiKey = keys.apiKey.trim();
  if (apiKey.length < MIN_KEY_LENGTH) problems.push(`Paste your ${provider?.label ?? "provider"} API key.`);
  if (apiKey.length > MAX_KEY_LENGTH) problems.push("That is longer than any API key. Paste the key alone.");
  const deepgram = keys.deepgramKey.trim();
  if (deepgram && deepgram.length < MIN_KEY_LENGTH) problems.push("The Deepgram key is too short to be one.");
  if (deepgram.length > MAX_KEY_LENGTH) problems.push("That is longer than any Deepgram key. Paste the key alone.");
  if (provider && !keys.agentModel.trim() && !provider.agent_model) problems.push("Name a model for the agent.");
  if (provider && !keys.judgeModel.trim() && !provider.judge_model) problems.push("Name a model for the judge.");
  if (keys.agentModel.trim().length > MAX_MODEL_LENGTH || keys.judgeModel.trim().length > MAX_MODEL_LENGTH) {
    problems.push("A model name is too long.");
  }
  return problems;
}

/** The provider's name, for a conversation that runs on keys. */
export function providerLabel(state: KeyState | null, providers: ProviderOption[]): string | null {
  if (!state?.ready || !state.provider) return null;
  return providers.find((p) => p.id === state.provider)?.label ?? state.provider;
}

/** What to tell a visitor whose own key a provider turned down in the middle of a turn. */
export const KEY_FAILURES: Record<number, string> = {
  401: "The provider did not accept your key.",
  402: "Your account with the provider has no credit left.",
  403: "The provider does not let your key use this model.",
  404: "The provider has no model by that name.",
  429: "The provider is limiting how fast your key may send requests.",
};
