"use client";

import { useEffect, useState } from "react";

import { APIError, getDraftEligibility, type DraftEligibility } from "@/lib/api";
import type { Job } from "@/types/api";

import { ModelStatusPill, useAIStatus } from "./AIStatusProvider";
import { Button } from "./Button";

export const ACTIVE_JOBS = new Set(["queued", "running"]);

export function jobError(error: unknown, fallback: string) {
  return error instanceof APIError ? error.detail || error.message : fallback;
}

export function DraftingModel() {
  const { status } = useAIStatus();
  if (!status) return null;
  return (
    <div className="space-y-1 text-sm text-slate-700">
      <div className="flex flex-wrap items-center gap-2">
        Drafting model <ModelStatusPill status={status} />
        {status.model && <span className="break-all text-xs">{status.model}</span>}
      </div>
      {status.fallback_active || status.mode === "unavailable" ? <p className="text-amber-900">{status.detail}</p>
        : status.fallback_enabled && <p className="text-xs">If this model is unavailable, the demo generator can prepare drafts.</p>}
    </div>
  );
}

export function RegenerateDrafts({ count, disabled, onConfirm }: {
  count: number; disabled: boolean; onConfirm: () => void;
}) {
  const [confirm, setConfirm] = useState(false);
  if (!count) return null;
  if (!confirm) {
    return <Button variant="secondary" size="sm" disabled={disabled} onClick={() => setConfirm(true)}>Regenerate existing drafts ({count})</Button>;
  }
  return (
    <div className="w-full space-y-2 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-950">
      <p>Regenerate {count} existing {count === 1 ? "draft" : "drafts"}? This includes any approved or previously sent drafts.
        Previous versions stay in history. New drafts require a fresh review and approval.</p>
      <div className="flex flex-wrap gap-2">
        <Button size="sm" disabled={disabled} onClick={() => { setConfirm(false); onConfirm(); }}>Confirm regeneration</Button>
        <Button size="sm" variant="secondary" disabled={disabled} onClick={() => setConfirm(false)}>Keep existing drafts</Button>
      </div>
    </div>
  );
}

export function JobProgress({ job }: { job: Job }) {
  const count = job.counts;
  const active = ACTIVE_JOBS.has(job.status);
  return (
    <div className="space-y-1.5 text-sm text-slate-700">
      <p>
        {job.status}{job.cancel_requested && active ? " · cancellation requested" : ""}
        {job.total_items !== null && ` · ${job.done_items}/${job.total_items} processed`}
        {job.attempts > 1 && ` · attempt ${job.attempts}`}
      </p>
      {!!job.total_items && (
        <div className="h-1.5 overflow-hidden rounded bg-slate-200" role="progressbar" aria-label="Job progress"
          aria-valuemin={0} aria-valuemax={100} aria-valuenow={job.progress_pct ?? 0}>
          <div className="h-full bg-brand-600" style={{ width: `${job.progress_pct ?? 0}%` }} />
        </div>
      )}
      <p className="text-xs text-slate-600">
        {count.succeeded ?? 0} {job.job_type.endsWith("outreach") ? "generated" : "succeeded"} · {count.skipped ?? 0} skipped · {count.blocked ?? 0} blocked · {count.failed ?? 0} failed
      </p>
      {job.last_error && <p className="break-words text-xs text-red-700">{job.last_error}</p>}
    </div>
  );
}

type Group = { batch: string; ids: string[] };
export type CheckedGroup = Group & DraftEligibility;

// Keep a check tied to the exact frozen selection. Ignore late responses when choices change.
export function useDraftCheck(groups: Group[], assistant = false, revision = 0) {
  const [retry, setRetry] = useState(0);
  const key = JSON.stringify([groups, assistant, revision, retry]);
  const [result, setResult] = useState<{ key: string; groups?: CheckedGroup[]; error?: string } | null>(null);
  useEffect(() => {
    if (!groups.length) { setResult(null); return; }
    let active = true;
    Promise.all(groups.map(async ({ batch, ids }) => {
      const check = assistant
        ? await getDraftEligibility(batch, ids, "assistant_outreach")
        : await getDraftEligibility(batch, ids.length ? ids : undefined);
      return { batch, ids, ...check };
    })).then((checked) => { if (active) setResult({ key, groups: checked }); })
      .catch((e) => { if (active) setResult({ key, error: jobError(e, "Couldn’t check drafting eligibility.") }); });
    return () => { active = false; };
  }, [key]);

  const checks = result?.key === key ? result.groups : undefined;
  const error = result?.key === key ? result.error : null;
  const eligible = checks?.reduce((sum, c) => sum + c.eligible_count, 0) ?? 0;
  const existing = checks?.reduce((sum, c) => sum + c.existing_drafts, 0) ?? 0;
  const blocked = checks?.reduce((sum, c) => sum + c.blocked, 0) ?? 0;
  const note = error ? (
    <div role="alert" className="flex flex-wrap items-center gap-2 text-sm text-red-700">
      {error}
      <Button size="sm" variant="secondary" onClick={() => setRetry((n) => n + 1)}>Retry eligibility check</Button>
    </div>
  ) : checks ? (
    <p className="text-sm text-slate-700">
      {eligible} eligible for new drafts · {existing} existing drafts · {blocked} blocked
    </p>
  ) : <p className="text-sm text-slate-600">Checking drafting eligibility…</p>;
  return { checks, eligible, existing, blocked, note };
}
