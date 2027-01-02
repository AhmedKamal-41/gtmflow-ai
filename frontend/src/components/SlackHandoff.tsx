"use client";

import { useState } from "react";
import { APIError, getPushPreview, type PushPreview } from "@/lib/api";
import type { IntegrationPush } from "@/types/api";
import { Button } from "./Button";

export function handoffResult(push: IntegrationPush) {
  if (push.status === "unknown" || push.status === "pending")
    return "Delivery is uncertain. Check Slack and the handoff history before trying again.";
  if (push.status === "failed") return "Slack delivery failed. Check the connection before retrying.";
  if (push.status === "mock_success")
    return push.replay ? "Already simulated. No message was sent." : "Slack handoff simulated. No message was sent.";
  if (push.status === "success")
    return push.replay ? "Already delivered. No second message was sent." : "Delivered to Slack. No email was sent.";
  return "Check the handoff history to verify this attempt.";
}

export function SlackHandoff({ leadId, draftId, contentHash, disabled, pending, reason, confirm }: {
  leadId: string; draftId?: string; contentHash?: string | null;
  disabled: boolean; pending: boolean; reason?: string;
  confirm: (preview: PushPreview) => Promise<IntegrationPush>;
}) {
  const [preview, setPreview] = useState<PushPreview | null>(null);
  const [checking, setChecking] = useState(false);
  const [confirmed, setConfirmed] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");

  async function open() {
    if (checking || disabled) return;
    setChecking(true);
    setConfirmed(false);
    setError("");
    setNotice("");
    try {
      const next = await getPushPreview(leadId);
      if (!draftId || next.approved_output_id !== draftId || next.approved_content_hash !== contentHash ||
          !next.preview_hash || !["real", "mock"].includes(next.mode)) {
        setError("The approved draft changed. Refresh and review it again.");
        return;
      }
      setPreview(next);
    } catch (e) {
      setError(e instanceof APIError && e.detail || "Could not load the preview. Try again.");
    } finally {
      setChecking(false);
    }
  }

  async function send() {
    if (!preview || disabled || checking || (preview.requires_confirmation && !confirmed)) return;
    setChecking(true);
    try {
      const result = await confirm(preview);
      const message = handoffResult(result);
      if (["mock_success", "success"].includes(result.status)) setNotice(message);
      else setError(message);
    } catch (e) {
      setError(e instanceof APIError && e.status && e.detail || (e instanceof Error && !(e instanceof APIError)
        ? e.message : "Could not verify delivery. Check the history and Slack before retrying."));
    } finally {
      setPreview(null);
      setChecking(false);
    }
  }

  return <div className="space-y-3 text-sm text-slate-700">
    {!preview ? <div className="flex flex-wrap items-center gap-3">
      <Button variant="secondary" icon="send" disabled={disabled || checking} loading={checking} onClick={open}>
        Preview Slack handoff
      </Button>
      {reason && <span>{reason}</span>}
    </div> : <section aria-label="Slack preview" className="space-y-3 rounded-xl border p-4">
      <p className="font-semibold">{preview.mode === "mock" ? "Simulation only. No message will leave GTMFlow." : "This will post to Slack."}</p>
      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 [overflow-wrap:anywhere]">
        <dt>Workspace</dt><dd>{preview.workspace}</dd>
        <dt>Channel</dt><dd>{preview.channel}</dd>
      </dl>
      <pre className="whitespace-pre-wrap rounded-lg bg-slate-50 p-3 font-sans [overflow-wrap:anywhere]">{preview.text}</pre>
      {preview.review_url?.startsWith("https://") &&
        <a className="inline-block text-brand-700 underline" href={preview.review_url} target="_blank" rel="noopener noreferrer">Open review link</a>}
      {preview.requires_confirmation && <label className="flex items-start gap-2">
        <input type="checkbox" disabled={pending} checked={confirmed} onChange={event => setConfirmed(event.target.checked)} />
        I understand this lead is below Hot priority and want to continue.
      </label>}
      <div className="flex flex-wrap gap-2">
        <Button disabled={disabled || checking || (preview.requires_confirmation && !confirmed)} loading={pending} onClick={send}>
          {preview.mode === "mock" ? "Simulate Slack handoff" : "Send to Slack"}
        </Button>
        <Button variant="secondary" disabled={checking} onClick={() => setPreview(null)}>Close preview</Button>
      </div>
    </section>}
    {notice && <p role="status">{notice}</p>}
    {error && <p role="alert" className="text-red-800">{error}</p>}
  </div>;
}
