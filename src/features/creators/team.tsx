"use client";

import { useEffect, useState, type FormEvent } from "react";
import { api, apiFetch } from "@/services/api";
import { useStudio } from "@/stores/studio";
import { Field, ToolPanel } from "../settings/shared";
import css from "../settings/tools.module.css";

type Member = { id: string; display_name: string; role: string };

export function WorkspaceTeam({ workspaceId, owner }: { workspaceId: string; owner: boolean }) {
  const [members, setMembers] = useState<Member[]>([]);
  const [email, setEmail] = useState("");
  const [role, setRole] = useState("viewer");
  const [invitation, setInvitation] = useState("");
  const [code, setCode] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const sync = useStudio((state) => state.syncFromBackend);
  const path = `/workspaces/${encodeURIComponent(workspaceId)}/members`;

  useEffect(() => {
    const controller = new AbortController();
    void apiFetch<{ members: Member[] }>(path, { signal: controller.signal })
      .then((result) => setMembers(result.members))
      .catch((error) => { if (!controller.signal.aborted) setError(error.message); });
    return () => controller.abort();
  }, [path]);

  async function submit(event: FormEvent, action: () => Promise<void>) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setError("");
    setMessage("");
    try {
      await action();
    } catch (error) {
      setError(error instanceof Error ? error.message : "The request failed.");
    } finally {
      setBusy(false);
    }
  }

  return <ToolPanel title="Workspace team" description="Editors can change projects. Viewers have read-only access.">
    <ul>{members.map((member) => <li key={member.id}>
      {member.display_name} · {member.role}{" "}
      {owner && member.role !== "owner" && <button type="button" className={css.button} disabled={busy}
        onClick={(event) => { if (window.confirm(`Remove ${member.display_name} from this workspace?`)) void submit(event, async () => {
          await apiFetch(path + "/" + encodeURIComponent(member.id), { method: "DELETE" });
          setMembers((current) => current.filter((entry) => entry.id !== member.id));
        }); }}>Remove</button>}
    </li>)}</ul>
    {owner && <form className={css.form} onSubmit={(event) => void submit(event, async () => {
      const result = await api.workspaces.inviteMember(workspaceId, email.trim(), role);
      setInvitation(String(result.invitation_token));
      setMessage("Send this invitation code privately to the address you selected. It expires in seven days.");
    })}>
      <Field label="Member email"><input type="email" required value={email} onChange={(e) => { setEmail(e.target.value); setInvitation(""); }} /></Field>
      <Field label="Member role"><select value={role} onChange={(e) => { setRole(e.target.value); setInvitation(""); }}>
        <option value="viewer">Viewer</option><option value="editor">Editor</option>
      </select></Field>
      <button className={css.button} disabled={busy}>Create invitation</button>
      {invitation && <Field label="Invitation code" wide><input readOnly value={invitation} onFocus={(e) => e.target.select()} /></Field>}
    </form>}
    <form className={css.form} onSubmit={(event) => void submit(event, async () => {
      await apiFetch("/workspaces/invitations/accept", { method: "POST", body: JSON.stringify({ token: code.trim() }) });
      await sync();
      setCode("");
      setMessage("You joined the workspace. Select it in the workspace library.");
    })}>
      <Field label="Join with an invitation"><input required value={code} autoComplete="off" onChange={(e) => setCode(e.target.value)} /></Field>
      <button className={css.button} disabled={busy}>Join workspace</button>
    </form>
    {message && <p role="status">{message}</p>}{error && <p role="alert">{error}</p>}
  </ToolPanel>;
}
