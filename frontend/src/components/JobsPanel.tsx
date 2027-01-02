"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { cancelJob, createBatchJob, listBatchJobs } from "@/lib/api";
import type { Job, JobType } from "@/types/api";

import { useAIStatus } from "./AIStatusProvider";
import { useAuth } from "./AuthProvider";
import { Button } from "./Button";
import { Card } from "./Card";
import { ACTIVE_JOBS, DraftingModel, JobProgress, RegenerateDrafts, jobError, useDraftCheck } from "./DraftControls";

const JOB_BUTTONS: { type: JobType; label: string }[] = [
  { type: "fit_score", label: "Rank all leads" },
  { type: "generate_summary", label: "Generate summaries" },
  { type: "generate_outreach", label: "Generate outreach drafts" },
];

const LABELS: Record<string, string> = Object.fromEntries(JOB_BUTTONS.map((b) => [b.type, b.label]));
LABELS.push_hot = "Previous Slack handoff";
LABELS.assistant_outreach = "Prepare assistant drafts";
LABELS.selected_outreach = "Draft selected leads";
LABELS.legacy_score = "Legacy score (retired)";

export function JobsPanel({
  batchId,
  batchIncomplete = false,
  rankingReady = true,
  pollMs = 2000,
  onComplete,
}: {
  batchId: string;
  batchIncomplete?: boolean;
  rankingReady?: boolean;
  pollMs?: number;
  onComplete?: () => void;
}) {
  const { session } = useAuth();
  const { status } = useAIStatus();
  const [jobs, setJobs] = useState<Job[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [revision, setRevision] = useState(0);
  const seq = useRef(0);
  const activeIds = useRef(new Set<string>());
  const readOnly = session?.role === "viewer";
  const drafts = useDraftCheck(readOnly ? [] : [{ batch: batchId, ids: [] }], false, revision);

  const load = useCallback(async () => {
    const mine = ++seq.current;
    try {
      const page = await listBatchJobs(batchId);
      if (mine !== seq.current) return;
      const finished = page.items.some((job) => activeIds.current.has(job.id) && !ACTIVE_JOBS.has(job.status));
      activeIds.current = new Set(page.items.filter((job) => ACTIVE_JOBS.has(job.status)).map((job) => job.id));
      setJobs(page.items);
      setError(null);
      if (finished) {
        setNotice("Work finished. Review the results below.");
        setRevision((n) => n + 1);
        onComplete?.();
      }
    } catch (e) {
      if (mine === seq.current) setError(jobError(e, "Could not refresh jobs."));
    }
  }, [batchId, onComplete]);

  useEffect(() => {
    activeIds.current.clear();
    setJobs(null);
    setNotice(null);
    void load();
    return () => { seq.current += 1; };
  }, [load]);

  const anyActive = jobs?.some((job) => ACTIVE_JOBS.has(job.status));
  const drafting = jobs?.some((job) => ACTIVE_JOBS.has(job.status) && job.job_type.endsWith("outreach"));
  const canDraft = !batchIncomplete && !drafts.checks?.[0]?.incomplete && !drafting && status?.mode !== "unavailable";
  useEffect(() => {
    if (!anyActive) return;
    const timer = setTimeout(() => void load(), pollMs);
    return () => clearTimeout(timer);
  }, [jobs, anyActive, load, pollMs]);

  async function act(key: string, action: () => Promise<Job>, message: (job: Job) => string) {
    setBusy(key);
    setNotice(null);
    setError(null);
    try {
      const job = await action();
      if (ACTIVE_JOBS.has(job.status)) activeIds.current.add(job.id);
      setNotice(message(job));
      await load();
    } catch (e) {
      setError(jobError(e, "Could not update this job."));
    } finally {
      setBusy(null);
    }
  }

  return (
    <Card title="Work on this import" subtitle="You can leave this page while work continues. Return here to check progress.">
      {!readOnly && <div className="space-y-3">
        <DraftingModel />
        {drafts.note}
        <div className="flex flex-wrap gap-2">
          {JOB_BUTTONS.map(({ type, label }) => {
            const running = jobs?.some((job) => job.job_type === type && ACTIVE_JOBS.has(job.status));
            return (
              <Button key={type} variant="secondary" size="sm" loading={busy === type}
                disabled={busy !== null || batchIncomplete || running || (type === "fit_score" && !rankingReady)
                  || (type === "generate_summary" && status?.mode === "unavailable")
                  || (type === "generate_outreach" && (!canDraft || !drafts.eligible))}
                onClick={() => act(type, () => createBatchJob(batchId, type), (job) =>
                  job.deduplicated ? `${label} is already queued or running.` : `${label} queued.`)}>
                {label}
              </Button>
            );
          })}
          <RegenerateDrafts key={batchId + revision} count={drafts.existing} disabled={!!busy || !canDraft}
            onConfirm={() => void act("regenerate", () => createBatchJob(batchId, "generate_outreach", { regenerate: true }),
              () => "Regeneration queued for existing drafts.")} />
        </div>
      </div>}
      {notice && <p className="mt-3 text-sm text-slate-600" role="status">{notice}</p>}
      {error && <div className="mt-3 flex flex-wrap items-center gap-2 text-sm text-red-700" role="alert">
        {error}<Button size="sm" variant="secondary" onClick={() => void load()}>Refresh jobs</Button>
      </div>}
      {!jobs && !error && <p className="mt-3 text-sm text-slate-600" aria-live="polite">Checking progress…</p>}
      {jobs !== null && jobs.length === 0 && <p className="mt-3 text-sm text-slate-600">No jobs for this import yet.</p>}
      {jobs && jobs.length > 0 && (
        <ul className="mt-4 divide-y divide-slate-100" aria-label="Jobs" aria-live="polite">
          {jobs.map((job) => (
            <li key={job.id} className="space-y-2 py-3 text-sm" aria-label={`Job ${LABELS[job.job_type] ?? job.job_type}`}>
              <p className="font-medium text-slate-800">
                {job.params.regenerate ? "Regenerate existing drafts" : LABELS[job.job_type] ?? job.job_type}
              </p>
              <JobProgress job={job} />
              {job.status === "queued" && <p className="text-xs text-slate-600">Waiting to start. Progress will update automatically.</p>}
              {!readOnly && ACTIVE_JOBS.has(job.status) && !job.cancel_requested && (
                <Button variant="ghost" size="sm" loading={busy === job.id} disabled={busy !== null}
                  onClick={() => act(job.id, () => cancelJob(job.id), () => "Cancellation requested.")}>
                  Cancel
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}
