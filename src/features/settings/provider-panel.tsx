"use client";

import { useState } from "react";
import { ArrowRight, Cable, Eye, EyeOff, ServerCog, ShieldCheck } from "lucide-react";
import { useStudioPreferences } from "./preferences";
import { providers, providerSchema } from "./providers";
import { Choice, Demo, Field, ToolPanel } from "./shared";
import css from "./tools.module.css";
import styles from "./settings.module.css";

export function ProviderPanel() {
  const saved = useStudioPreferences((state) => state.provider);
  const update = useStudioPreferences((state) => state.update);
  const [draft, setDraft] = useState(saved);
  const [key, setKey] = useState("");
  const [visible, setVisible] = useState(false);
  const [message, setMessage] = useState<{ error: boolean; text: string }>();
  const provider = providers.find(({ name }) => name === draft.provider) ?? providers[0];
  const needsUrl = provider.endpoint !== undefined;

  function handle(action: "save" | "test") {
    const valid = providerSchema.safeParse(draft);
    if (!valid.success) {
      setMessage({ error: true, text: valid.error.issues[0].message });
      return;
    }
    if (action === "test") {
      setMessage({ error: false, text: "Configuration validated locally. Testing the provider connection requires a backend." });
      return;
    }
    update({ provider: valid.data });
    setKey("");
    setVisible(false);
    setMessage({ error: false, text: "Provider preferences saved on this device." });
  }

  return <form noValidate onSubmit={(event) => { event.preventDefault(); handle("save"); }}>
    <ToolPanel title="AI providers" description="Choose a model for moment detection and scoring." action={<Demo>Backend required</Demo>} footer={<>
      <button type="button" onClick={() => handle("test")} className={css.button}><Cable size={16} /> Test connection</button>
      <button type="submit" className={css.primary}>Save preferences <ArrowRight size={16} /></button>
    </>}>
      <div className={styles.integration}>
        <span><ServerCog size={22} /></span>
        <div><strong>{provider.name}</strong><small>{draft.model || "Choose a model"}</small></div>
        <Demo>Awaiting integration</Demo>
      </div>
      <div className={css.form}>
        <Field label="Provider"><Choice value={draft.provider} values={providers.map(({ name }) => name)} onChange={(event) => {
          const next = providers.find(({ name }) => name === event.target.value);
          if (!next) return;
          setDraft({ provider: next.name, model: next.models[0], baseUrl: next.endpoint ?? "" });
          setKey(""); setVisible(false); setMessage(undefined);
        }} /></Field>
        <Field label="Model">{needsUrl ? <input value={draft.model} onChange={(event) => {
          setDraft({ ...draft, model: event.target.value }); setMessage(undefined);
        }} /> : <Choice value={draft.model} values={provider.models} onChange={(event) => {
          setDraft({ ...draft, model: event.target.value }); setMessage(undefined);
        }} />}</Field>
        {needsUrl && <Field label="Base URL" wide>
          <input type="url" placeholder="https://example.com/v1" value={draft.baseUrl} onChange={(event) => {
            setDraft({ ...draft, baseUrl: event.target.value }); setMessage(undefined);
          }} />
        </Field>}
        <div className={`${css.field} ${css.wide}`}>
          <label htmlFor="provider-test-key"><span>API key</span></label>
          <div className={styles.secret}>
            <input id="provider-test-key" type={visible ? "text" : "password"} autoComplete="off" spellCheck={false} placeholder="Session only" value={key} onChange={(event) => setKey(event.target.value)} />
            <button type="button" className={css.icon} aria-label={visible ? "Hide API key" : "Show API key"} onClick={() => setVisible(!visible)}>{visible ? <EyeOff size={16} /> : <Eye size={16} />}</button>
          </div>
          <small className={styles.hint}><ShieldCheck size={13} /> Use a test value. This field stays in memory while this panel is open.</small>
        </div>
      </div>
      {message && <p className={`${message.error ? css.error : css.status} ${styles.message}`} role={message.error ? "alert" : "status"}>{message.text}</p>}
    </ToolPanel>
  </form>;
}
