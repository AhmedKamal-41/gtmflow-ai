import Link from "next/link";
import { useEffect, useState } from "react";

import { Button } from "@/components/Button";
import { ACTIVE_JOBS, JobProgress } from "@/components/DraftControls";
import { getJob, listJobItems } from "@/lib/api";
import type { Job } from "@/types/api";

export type SubmittedDrafts = { job: Job; ids: string[] };

async function successful({ job, ids }: SubmittedDrafts) {
  if (job.counts.succeeded === ids.length) return ids;
  if (!job.counts.succeeded) return [];
  // Each selection contains at most 25 leads, well below one 200-item page.
  const { items } = await listJobItems(job.id);
  return items.filter((item) => item.status === "succeeded" && ids.includes(item.lead_id)).map((item) => item.lead_id);
}

export function SelectedDraftJobs({ jobs, onDone }: {
  jobs: SubmittedDrafts[]; onDone: (succeeded: string[]) => void;
}) {
  const [latest, setLatest] = useState(jobs);
  const [paused, setPaused] = useState(false);
  const [finished, setFinished] = useState(false);

  useEffect(() => {
    if (finished || paused) return;
    let current = true;
    if (!latest.some(({ job }) => ACTIVE_JOBS.has(job.status))) {
      Promise.all(latest.map(successful)).then((groups) => {
        if (!current) return;
        setFinished(true);
        onDone(groups.flat());
      }).catch(() => { if (current) setPaused(true); });
      return () => { current = false; };
    }
    const timer = window.setTimeout(async () => {
      try {
        const next = await Promise.all(latest.map(async ({ job, ids }) => ({
          job: ACTIVE_JOBS.has(job.status) ? await getJob(job.id) : job, ids,
        })));
        if (current) setLatest(next);
      } catch {
        if (current) setPaused(true);
      }
    }, 2000);
    return () => { current = false; window.clearTimeout(timer); };
  }, [latest, finished, paused, onDone]);

  return (
    <section aria-label="Draft progress" className="space-y-3 rounded-xl border border-slate-200 bg-white p-4">
      <h2 className="text-sm font-semibold text-slate-900">Draft progress</h2>
      {latest.map(({ job }, index) => (
        <div key={job.id} className="space-y-1">
          <Link className="text-sm font-medium text-brand-700 hover:underline" href={`/batches/${job.batch_id}`}>
            Open import {latest.length > 1 ? index + 1 : ""} and jobs
          </Link>
          <JobProgress job={job} />
        </div>
      ))}
      {finished && latest.some(({ job, ids }) => job.counts.succeeded !== ids.length) && (
        <p className="text-sm text-amber-900">Leads without a new draft stay selected. Check the job before trying again.</p>
      )}
      {paused && (
        <div role="alert" className="flex flex-wrap items-center gap-2 text-sm text-amber-900">
          Couldn’t refresh progress. The jobs may still be running.
          <Button size="sm" variant="secondary" onClick={() => setPaused(false)}>Refresh progress</Button>
        </div>
      )}
    </section>
  );
}
