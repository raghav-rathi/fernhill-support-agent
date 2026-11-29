"use client";

import { type KeyboardEvent, type ReactNode, useEffect, useId, useRef, useState } from "react";

import { type OwnKeys, keyProblems, loadKeys } from "@/lib/keys";
import type { ProviderOption } from "@/lib/protocol";
import type { Byok } from "@/lib/state";

import { Button, Caption, Eyebrow, Glyph, Spinner, Tag } from "./ui";

const DEEPGRAM_KEYS = "https://console.deepgram.com/signup";
const HANDLING = "https://github.com/raghav-rathi/fernhill-support-agent/blob/byok/backend/src/supportagent/byok.py";

/** What sets one provider apart from the others, in a line. */
function about(provider: ProviderOption): string {
  if (provider.measured && provider.hosted_reranker) {
    return "One key for every model it serves. The setup this demo was measured on.";
  }
  return provider.hosted_reranker
    ? "Not measured on this demo yet."
    : "Not measured on this demo yet. Help center search uses a smaller reranker on the server.";
}

function initial(stored: OwnKeys | null, providers: ProviderOption[]): OwnKeys {
  const provider = providers.find((p) => p.id === stored?.provider) ?? providers[0];
  return {
    provider: provider?.id ?? "",
    apiKey: stored?.apiKey ?? "",
    agentModel: stored?.agentModel || provider?.agent_model || "",
    judgeModel: stored?.judgeModel || provider?.judge_model || "",
    deepgramKey: stored?.deepgramKey ?? "",
    remember: stored?.remember ?? false,
  };
}

const FIELD = "h-36 w-full rounded-md bg-pure-white px-12 text-body-sm text-obsidian shadow-hairline outline-none placeholder:text-smoke focus:shadow-focus";

function Field({ label, hint, children }: { label: string; hint?: ReactNode; children: ReactNode }) {
  return (
    <label className="flex flex-col gap-8">
      <span className="text-body-sm font-medium text-obsidian">{label}</span>
      {children}
      {hint ? <span className="text-caption text-stone">{hint}</span> : null}
    </label>
  );
}

function Link({ href, children }: { href: string; children: ReactNode }) {
  return (
    <a href={href} target="_blank" rel="noreferrer" className="text-obsidian underline decoration-ash underline-offset-2 hover:decoration-obsidian">
      {children}
    </a>
  );
}

interface Props {
  byok: Byok;
  online: boolean;
  /** Keep the keys and send them to the server. False when they could not be sent. */
  onSave: (keys: OwnKeys) => boolean;
  onForget: () => void;
  onClose: () => void;
}

/**
 * Where a visitor gives the page their own keys, on a server that holds none of its own. The
 * server checks them with their providers before anything runs on them, and the answer shows
 * here: what the conversation now runs on, or what was wrong.
 */
export function KeysDialog({ byok, online, onSave, onForget, onClose }: Props) {
  const titleId = useId();
  const panel = useRef<HTMLDivElement>(null);
  const first = useRef<HTMLInputElement>(null);
  const [form, setForm] = useState<OwnKeys>(() => initial(loadKeys(), byok.providers));
  const [kept, setKept] = useState(() => loadKeys() !== null); // this browser holds keys
  // Opened over keys that work, the dialog shows what runs on them, until asked to change them.
  const [editing, setEditing] = useState(() => byok.keys?.ready !== true);
  const [sent, setSent] = useState(false); // the keys of this form went to the server
  const [touched, setTouched] = useState(false); // the form changed since keys last went out
  const [local, setLocal] = useState<string[]>([]); // problems found before sending
  const provider = byok.providers.find((p) => p.id === form.provider) ?? null;
  const keys = byok.keys;
  const done = sent && !byok.checking && byok.problems.length === 0 && keys?.ready === true;
  const running = keys?.ready === true && (done || !editing);
  // What the server said is about the keys that went out last: the ones of this form, or the
  // ones this browser kept and sent when the page connected. Not about what is being typed now.
  const current = sent || !touched;
  const problems = local.length > 0 ? local : current ? byok.problems : [];

  // The keyboard starts on the first field of the form, or on the dialog when it shows what runs.
  useEffect(() => {
    (first.current ?? panel.current)?.focus();
  }, [running]);

  const set = (change: Partial<OwnKeys>) => {
    setLocal([]);
    setSent(false);
    setTouched(true);
    setForm((before) => ({ ...before, ...change }));
  };
  const choose = (next: ProviderOption) =>
    set({ provider: next.id, agentModel: next.agent_model, judgeModel: next.judge_model, apiKey: next.id === form.provider ? form.apiKey : "" });

  const save = () => {
    const found = keyProblems(form, byok.providers);
    if (found.length > 0) {
      setLocal(found);
      return;
    }
    const delivered = onSave(form);
    setKept(true);
    if (!delivered) {
      setLocal(["Not connected to the server. Your keys are kept in this browser and go as soon as it reconnects."]);
      return;
    }
    setSent(true);
  };

  const forget = () => {
    onForget();
    setKept(false);
    setSent(false);
    setTouched(false);
    setEditing(true);
    setLocal([]);
    setForm(initial(null, byok.providers));
  };

  // The keyboard stays in the dialog while it is open, and Escape closes it.
  const onKey = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key === "Escape") {
      event.stopPropagation();
      onClose();
      return;
    }
    if (event.key !== "Tab" || !panel.current) return;
    const stops = [...panel.current.querySelectorAll<HTMLElement>("a[href], button, summary, input, select, textarea")].filter(
      (element) => !element.matches(":disabled") && element.getClientRects().length > 0,
    );
    const [head, tail] = [stops[0], stops[stops.length - 1]];
    if (head && tail && document.activeElement === (event.shiftKey ? head : tail)) {
      event.preventDefault();
      (event.shiftKey ? tail : head).focus();
    }
  };

  return (
    <div className="fixed inset-0 z-40 flex items-start justify-center overflow-y-auto bg-paper-white/80 p-24 max-sm:p-12">
      <div
        ref={panel}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        onKeyDown={onKey}
        tabIndex={-1}
        className="my-auto w-full max-w-560 rounded-md bg-pure-white shadow-card outline-none"
      >
        <form
          onSubmit={(event) => {
            event.preventDefault();
            if (running) onClose();
            else save();
          }}
          className="flex flex-col gap-20 p-24 max-sm:p-16"
        >
          <div className="flex items-start justify-between gap-12">
            <div className="flex flex-col gap-8">
              <Eyebrow>Your keys</Eyebrow>
              <h2 id={titleId} className="text-heading font-w450 text-carbon">
                Run the assistant on your own key
              </h2>
            </div>
            <Button variant="quiet" size="sm" onClick={onClose} aria-label="Close" className="w-28 px-0">
              <Glyph name="cross" />
            </Button>
          </div>

          {running && keys ? (
            <Running keys={keys} providers={byok.providers} />
          ) : (
            <>
              <p className="text-body-sm text-charcoal">
                This copy of the demo has no model keys of its own. Bring a key for one of these providers, and the conversation runs on
                it: every model call is billed to your account at your provider&apos;s prices. With the default models a reply costs a
                fraction of a cent. Saving checks the key with one short request to each model.
              </p>

              <fieldset className="flex flex-col gap-8">
                <legend className="mb-8 text-body-sm font-medium text-obsidian">Provider</legend>
                {byok.providers.map((option, index) => (
                  <label
                    key={option.id}
                    className={`flex cursor-pointer items-start gap-12 rounded-md px-12 py-12 ${
                      option.id === form.provider ? "shadow-focus" : "shadow-hairline hover:bg-paper-white"
                    }`}
                  >
                    <input
                      ref={index === 0 ? first : undefined}
                      type="radio"
                      name="provider"
                      value={option.id}
                      checked={option.id === form.provider}
                      onChange={() => choose(option)}
                      className="mt-4 accent-obsidian"
                    />
                    <span className="flex flex-1 flex-col gap-4">
                      <span className="flex flex-wrap items-center gap-8 text-body-sm font-medium text-obsidian">
                        {option.label}
                        {option.measured ? <Tag tone="good">Measured here</Tag> : null}
                      </span>
                      <span className="text-caption text-stone">{about(option)}</span>
                    </span>
                  </label>
                ))}
              </fieldset>

              <Field
                label={`${provider?.label ?? "Provider"} API key`}
                hint={provider ? <Link href={provider.key_url}>Get a key from {provider.label}</Link> : null}
              >
                <input
                  type="password"
                  autoComplete="off"
                  spellCheck={false}
                  value={form.apiKey}
                  onChange={(event) => set({ apiKey: event.target.value })}
                  placeholder="Paste your key"
                  className={FIELD}
                />
              </Field>

              <details className="group rounded-md shadow-hairline">
                <summary className="flex cursor-pointer items-center gap-8 px-12 py-8 text-body-sm text-obsidian">
                  <Glyph name="right" className="text-stone transition-transform group-open:rotate-90" />
                  Models
                  <span className="min-w-0 flex-1 truncate font-mono text-caption text-stone">
                    {form.agentModel || "?"} · checked by {form.judgeModel || "?"}
                  </span>
                </summary>
                <div className="flex flex-col gap-16 border-t border-hairline px-12 py-12">
                  <Field label="The agent" hint="It talks to the customer and calls the tools. It needs tool calling.">
                    <input
                      value={form.agentModel}
                      onChange={(event) => set({ agentModel: event.target.value })}
                      placeholder={provider?.agent_model || "Model name"}
                      spellCheck={false}
                      className={`${FIELD} font-mono`}
                    />
                  </Field>
                  <Field label="The judge" hint="It checks every answer against the help center. A different model from the agent checks better.">
                    <input
                      value={form.judgeModel}
                      onChange={(event) => set({ judgeModel: event.target.value })}
                      placeholder={provider?.judge_model || "Model name"}
                      spellCheck={false}
                      className={`${FIELD} font-mono`}
                    />
                  </Field>
                </div>
              </details>

              <Field
                label="Deepgram API key, for voice (optional)"
                hint={
                  <>
                    Without it the assistant answers in text only. <Link href={DEEPGRAM_KEYS}>Deepgram</Link> gives new accounts free credit.
                  </>
                }
              >
                <input
                  type="password"
                  autoComplete="off"
                  spellCheck={false}
                  value={form.deepgramKey}
                  onChange={(event) => set({ deepgramKey: event.target.value })}
                  placeholder="Paste your Deepgram key"
                  className={FIELD}
                />
              </Field>

              <label className="flex cursor-pointer items-start gap-8 text-body-sm text-charcoal">
                <input
                  type="checkbox"
                  checked={form.remember}
                  onChange={(event) => set({ remember: event.target.checked })}
                  className="mt-4 accent-obsidian"
                />
                Keep my keys in this browser after I close the tab
              </label>

              {byok.checking && current ? (
                <p role="status" className="flex items-center gap-8 text-body-sm text-stone">
                  <Spinner /> Checking your keys with {provider?.label ?? "the provider"}…
                </p>
              ) : null}
              {problems.length > 0 ? (
                <div role="alert" className="flex flex-col gap-4 rounded-md bg-paper-white px-12 py-12 text-body-sm text-obsidian shadow-ring">
                  {problems.map((problem) => (
                    <p key={problem} className="flex items-start gap-8">
                      <Glyph name="alert" className="mt-2" />
                      {problem}
                    </p>
                  ))}
                </div>
              ) : null}
            </>
          )}

          <p className="text-caption text-stone">
            Your keys stay in this browser and go to this demo&apos;s server each time the page connects. The server keeps them in memory
            while the conversation is open, sends each only to the provider it is for, and writes them nowhere: not to disk, not to a
            log. Use a key with a spending limit, and delete it when you are done. <Link href={HANDLING}>The code that handles them</Link>.
          </p>

          <div className="flex flex-wrap items-center justify-end gap-8">
            {keys?.ready || kept ? (
              <Button variant="quiet" onClick={forget} className="mr-auto">
                Forget my keys
              </Button>
            ) : null}
            {running ? (
              <>
                <Button
                  variant="quiet"
                  onClick={() => {
                    setEditing(true);
                    setSent(false);
                    setTouched(false);
                  }}
                >
                  Change keys
                </Button>
                <Button variant="primary" type="submit">
                  Done
                </Button>
              </>
            ) : (
              <>
                <Button variant="quiet" onClick={onClose}>
                  {keys?.ready ? "Keep the current keys" : "Not now"}
                </Button>
                <Button variant="primary" type="submit" disabled={!online || (byok.checking && sent)}>
                  Save and check
                </Button>
              </>
            )}
          </div>
        </form>
      </div>
    </div>
  );
}

/** What the conversation runs on, once the server has taken the keys. */
function Running({ keys, providers }: { keys: NonNullable<Byok["keys"]>; providers: ProviderOption[] }) {
  const label = providers.find((p) => p.id === keys.provider)?.label ?? keys.provider;
  const rows: [string, string][] = [
    ["Provider", label ?? ""],
    ["Agent", keys.fallback_model ? `${keys.agent_model}, then ${keys.fallback_model} if it fails` : (keys.agent_model ?? "")],
    ["Judge", keys.judge_model ?? ""],
    ["Search", keys.reranker === "hosted" ? "Hosted reranker, on your key" : "Small reranker on the server"],
    ["Voice", keys.voice ? "On, with your Deepgram key" : "Off: add a Deepgram key to talk"],
  ];
  if (keys.credit_usd !== null) rows.push(["Left on the key", `$${keys.credit_usd.toFixed(2)}`]);
  return (
    <div className="flex flex-col gap-12">
      <p role="status" className="flex items-center gap-8 text-body-sm font-medium text-obsidian">
        <Glyph name="check" className="text-terminal-green" /> Your keys work. The conversation runs on them now.
      </p>
      <dl className="grid grid-cols-[120px_1fr] gap-x-12 gap-y-8 rounded-md px-12 py-12 shadow-hairline max-sm:grid-cols-1">
        {rows.map(([term, value]) => (
          <div key={term} className="contents">
            <dt>
              <Caption>{term}</Caption>
            </dt>
            <dd className="break-words font-mono text-caption text-obsidian">{value}</dd>
          </div>
        ))}
      </dl>
      {keys.notes.length > 0 ? (
        <ul className="flex flex-col gap-4 text-caption text-charcoal">
          {keys.notes.map((note) => (
            <li key={note} className="flex items-start gap-8">
              <Glyph name="dot" className="mt-2 text-stone" />
              {note}
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}
