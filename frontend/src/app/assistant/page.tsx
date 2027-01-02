"use client";

import { importDate } from "@/lib/leadNavigation";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";

import { useAuth } from "@/components/AuthProvider";
import { useAIStatus } from "@/components/AIStatusProvider";
import { DraftingModel, JobProgress, useDraftCheck } from "@/components/DraftControls";
import { Button } from "@/components/Button";
import { Card } from "@/components/Card";
import { PageHeader } from "@/components/PageHeader";
import { APIError, cancelJob, createBatchJob, getAssistantStatus, getBatches, getJob, planOutreach,
  type AssistantResult, type AssistantStatus } from "@/lib/api";
import type { Job, LeadBatch, Page } from "@/types/api";

const ACTIVE = new Set(["queued", "running"]);
const STEPS: Record<string, string> = {
  search_leads: "Search records", inspect_leads: "Check company facts", propose_leads: "Choose leads",
  filters: "Check filters", planner: "Assistant request", unavailable_tool: "Action refused",
};

function errorMessage(error: unknown): string {
  return error instanceof APIError ? error.detail || error.message : "The request could not be completed. Please try again.";
}

export default function AssistantPage() {
  const guest = useAuth().session?.role === "guest";
  const { status: drafting } = useAIStatus();
  const [status, setStatus] = useState<AssistantStatus | null>(null);
  const [batches, setBatches] = useState<Page<LeadBatch> | null>(null);
  const [offset, setOffset] = useState(0);
  const [batchId, setBatchId] = useState("");
  const [description, setDescription] = useState("Find Hot leads for outreach.");
  const [maxLeads, setMaxLeads] = useState(5);
  const [result, setResult] = useState<AssistantResult | null>(null);
  const [job, setJob] = useState<Job | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [pollError, setPollError] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const generation = useRef(0);
  const proposed = result?.status === "proposed" && result.leads.length > 0;
  const check = useDraftCheck(proposed && result && !job ? [{
    batch: result.batch_id, ids: result.leads.map((lead) => lead.id),
  }] : [], true);
  const proposalIds = result?.leads.map((lead) => lead.id) ?? [];
  const eligible = check.checks?.[0]?.eligible_ids;
  const ready = proposed && eligible && proposalIds.every((id) => eligible.includes(id));

  useEffect(() => () => { generation.current += 1; }, []);

  useEffect(() => {
    let active = true;
    Promise.all([getAssistantStatus(), getBatches({ limit: 50, offset })]).then(([nextStatus, page]) => {
      if (!active) return;
      setStatus(nextStatus);
      setBatches(page);
      if (guest && page.items.length === 1) setBatchId(page.items[0].id);
      setLoadError(null);
    }).catch((reason: unknown) => { if (active) setLoadError(errorMessage(reason)); });
    return () => { active = false; };
  }, [offset, refresh, guest]);

  useEffect(() => {
    if (!job || !ACTIVE.has(job.status) || pollError || busy) return;
    let active = true;
    const timer = setTimeout(() => {
      getJob(job.id).then((next) => { if (active) setJob(next); })
        .catch(() => { if (active) setPollError(true); });
    }, 2000);
    return () => { active = false; clearTimeout(timer); };
  }, [job, pollError, busy]);

  function invalidate() {
    generation.current += 1;
    setResult(null);
    setJob(null);
    setPollError(false);
    setError(null);
    setBusy(false);
  }

  async function find() {
    const current = ++generation.current;
    setBusy(true);
    setError(null);
    setResult(null);
    setJob(null);
    setPollError(false);
    try {
      const next = await planOutreach(batchId, description.trim(), maxLeads);
      if (generation.current === current) {
        if (next.batch_id !== batchId || !next.matched_filters) {
          setError("We couldn’t verify the search filters. Please try again.");
        } else setResult(next);
      }
    } catch (reason) {
      if (generation.current === current) setError(errorMessage(reason));
    } finally {
      if (generation.current === current) setBusy(false);
    }
  }

  async function prepare() {
    if (!result || !ready || job || busy) return;
    const current = ++generation.current;
    setBusy(true);
    setError(null);
    try {
      const next = await createBatchJob(result.batch_id, "assistant_outreach", {
        lead_ids: proposalIds,
      });
      if (generation.current === current) setJob(next);
    } catch (reason) {
      if (generation.current === current) setError(errorMessage(reason));
    } finally {
      if (generation.current === current) setBusy(false);
    }
  }

  async function stopJob() {
    if (!job) return;
    const current = generation.current;
    setBusy(true);
    try {
      const next = await cancelJob(job.id);
      if (generation.current === current) setJob(next);
    } catch (reason) {
      if (generation.current === current) setError(errorMessage(reason));
    } finally {
      if (generation.current === current) setBusy(false);
    }
  }

  const selectedBatch = batches?.items.find((batch) => batch.id === batchId);
  const incomplete = selectedBatch && ["partial", "uploading"].includes(selectedBatch.status);
  return (
    <div className="space-y-6">
      <PageHeader title="Outreach assistant" description="Find leads in an import, check the company facts, and prepare drafts for your review." />
      <Card>
        {status && <div className="mb-4 rounded-lg bg-slate-50 p-3 text-sm text-slate-600">
          <p className="font-medium text-slate-900">{status.mode === "mock" ? "Demo assistant" : "AI assistant · OpenAI"}</p>
          <p className="mt-1">{status.detail || (status.mode === "mock"
            ? "This demo searches stored records using rules. It does not call an AI provider."
            : "Your request and selected company facts go to OpenAI.")}</p>
          {status.mode === "openai" && <p className="mt-1">Finding leads uses paid AI requests.</p>}
          {status.model && <p className="mt-1 break-words text-xs">
            Search model · {status.model} · {status.fallback_enabled ? "Fallback enabled" : "Fallback off"}
          </p>}
          {!status.can_run && <p className="mt-2">{!status.configured ? "The assistant needs configuration before it can run."
            : "Your account cannot run the assistant on this server."}</p>}
        </div>}
        <form className="space-y-4" onSubmit={(event) => { event.preventDefault(); void find(); }}>
          <div className="grid gap-4 sm:grid-cols-[1fr_10rem]">
            <label className="text-sm font-medium text-slate-700">Import
              <select aria-label="Import" value={batchId} disabled={busy} className="mt-1 block w-full rounded-lg border border-slate-300 bg-white p-2"
                onChange={(event) => { invalidate(); setBatchId(event.target.value); }}>
                <option value="">Choose an import</option>
                {batches?.items.map((batch) => <option key={batch.id} value={batch.id}>{batch.name || "Untitled import"} · {batch.total_leads} leads{batch.created_at ? " · " + importDate(batch.created_at) : ""}</option>)}
              </select>
            </label>
            <label className="text-sm font-medium text-slate-700">Maximum leads
              <select aria-label="Maximum leads" value={maxLeads} disabled={busy} className="mt-1 block w-full rounded-lg border border-slate-300 bg-white p-2"
                onChange={(event) => { invalidate(); setMaxLeads(Number(event.target.value)); }}>
                {[1, 2, 3, 4, 5].map((count) => <option key={count} value={count}>{count}</option>)}
              </select>
            </label>
          </div>
          {batches && (offset > 0 || batches.has_more) && <div className="flex gap-2">
            <Button variant="ghost" size="sm" disabled={busy || offset === 0} onClick={() => { invalidate(); setBatchId(""); setOffset(offset - 50); }}>Previous imports</Button>
            <Button variant="ghost" size="sm" disabled={busy || !batches.has_more} onClick={() => { invalidate(); setBatchId(""); setOffset(offset + 50); }}>More imports</Button>
          </div>}
          {batches?.total === 0 && <p className="text-sm text-slate-600"><Link className="text-brand-700 underline" href="/imports">Import leads</Link> to get started.</p>}
          <label className="block text-sm font-medium text-slate-700">Which leads are you looking for?
            <textarea value={description} maxLength={1000} rows={3} disabled={busy} className="mt-1 block w-full rounded-lg border border-slate-300 p-3 font-normal"
              onChange={(event) => { invalidate(); setDescription(event.target.value); }} />
          </label>
          <p className="text-sm text-slate-600">Try “Find Hot healthcare leads.” Unsupported filters need clarification.
            The search excludes blocked leads and existing drafts. A match does not establish buying interest.</p>
          {incomplete && <p role="alert" className="text-sm text-amber-800">Finish this import before finding leads.</p>}
          <Button type="submit" icon="search" loading={busy && !result}
            disabled={busy || !status?.can_run || !batchId || !description.trim() || Boolean(incomplete)}>Find leads</Button>
        </form>
      </Card>
      {loadError && <div role="alert" className="rounded-lg bg-red-50 p-4 text-sm text-red-800">
        <p>{loadError}</p>
        <Button variant="ghost" onClick={() => setRefresh(refresh + 1)}>Retry loading</Button>
      </div>}
      {error && <div role="alert" className="rounded-lg bg-red-50 p-4 text-sm text-red-800">
        <p>{error}</p>
      </div>}
      {result?.status === "clarification_required" && (
        <div role="alert" className="space-y-1 rounded-xl border border-amber-200 bg-amber-50 p-4 text-sm text-amber-950">
          <p className="font-semibold">Clarify your search</p>
          <p>{result.message}</p>
          <p>Edit the request above and choose Find leads again. No drafts were queued.</p>
        </div>
      )}
      {result && result.status !== "clarification_required" && <Card title="Your shortlist">
        <div className="mb-4 space-y-2 text-sm text-slate-700">
          <p className="font-semibold text-slate-900">Applied filters</p>
          <div className="flex flex-wrap gap-2">
            {[
              ["Priority", result.matched_filters.priority], ["Industry", result.matched_filters.industry],
              ["Location", result.matched_filters.location], ["Company", result.matched_filters.company_name],
              ["Maximum", result.matched_filters.max_leads],
            ].map(([name, value]) => value && (
              <span key={name} className="break-words rounded-lg bg-brand-50 px-3 py-1 text-brand-900">{name} · {value}</span>
            ))}
          </div>
          <p>{result.eligible_count} eligible · {result.matched_count} matched · {result.leads.length} shortlisted</p>
        </div>
        <p role="status" className="text-sm text-slate-700">{result.message}</p>
        <ul className="mt-4 divide-y divide-slate-100">
          {result.leads.map((lead) => <li key={lead.id} className="py-4">
            <Link href={`/leads/${lead.id}`} className="font-semibold text-brand-700 hover:underline">{lead.company_name}</Link>
            <p className="mt-1 text-sm text-slate-600">{lead.priority ? `${lead.priority} · ${lead.score}/100` : lead.score === null ? "Not ranked" : "Needs data"}</p>
            <ul className="mt-2 space-y-1 text-sm text-slate-600">{lead.evidence.map((fact, index) => <li key={index}>{fact}</li>)}</ul>
            {lead.unknowns.length > 0 && <p className="mt-2 text-xs text-slate-600">Unknown · {lead.unknowns.join(", ")}.</p>}
          </li>)}
        </ul>
        <details className="mt-4 text-sm text-slate-600">
          <summary className="cursor-pointer font-medium">How these leads were selected</summary>
          <ol className="mt-3 list-inside list-decimal space-y-2">{result.steps.map((step, index) => <li key={index}>
            {STEPS[step.tool] || "Assistant step"} · {step.detail}
          </li>)}</ol>
          <p className="mt-3 text-xs">{(result.duration_ms / 1000).toFixed(1)} seconds · {result.usage.total_tokens ?? 0} reported tokens · {result.model}</p>
        </details>
        {result.status === "proposed" && result.leads.length > 0 && <div className="mt-5 border-t border-slate-100 pt-4">
          <div className="mb-3 space-y-2">
            <DraftingModel />
            {!job && check.note}
            {!job && check.checks && !ready && <p role="alert" className="text-sm text-amber-900">
              Some leads are no longer eligible. Find leads again to update the shortlist.
            </p>}
          </div>
          <p className="mb-3 text-sm text-slate-600">Preparing drafts uses your configured drafting model and requires an active seller profile. Every draft still needs your review and approval before sending.</p>
          <Button onClick={() => void prepare()} loading={busy} disabled={!status?.can_run || !ready || Boolean(job) || drafting?.mode === "unavailable"}>Prepare {result.leads.length} {result.leads.length === 1 ? "draft" : "drafts"}</Button>
        </div>}
      </Card>}
      {job && <Card title="Draft preparation">
        <div aria-live="polite"><JobProgress job={job} /></div>
        {job.status === "queued" && <p className="mt-2 text-sm text-slate-600">Waiting to start. Progress is also available on the import.</p>}
        {job.status === "completed" && !!job.counts.succeeded && <Link href="/leads?stage=to_review" className="mt-2 inline-block text-sm text-brand-700 underline">Review drafts</Link>}
        {pollError && <div role="alert" className="mt-3 text-sm text-amber-800">Could not refresh progress. The job may still be running.
          <Button variant="ghost" size="sm" onClick={() => setPollError(false)}>Refresh progress</Button></div>}
        <div className="mt-4 flex items-center gap-4">
          <Link className="text-sm text-brand-700 underline" href={`/batches/${job.batch_id}`}>Open import and jobs</Link>
          {ACTIVE.has(job.status) && <Button variant="secondary" size="sm" onClick={() => void stopJob()} disabled={busy || job.cancel_requested}>Cancel remaining drafts</Button>}
        </div>
      </Card>}
    </div>
  );
}
