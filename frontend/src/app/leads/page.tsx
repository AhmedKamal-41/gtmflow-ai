"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useRef, useState } from "react";

import { draftModelLabel, useAIStatus } from "@/components/AIStatusProvider";
import { useAuth } from "@/components/AuthProvider";
import { Button } from "@/components/Button";
import { DraftingModel, RegenerateDrafts, useDraftCheck } from "@/components/DraftControls";
import { ErrorMessage } from "@/components/ErrorMessage";
import { Icon } from "@/components/Icon";
import { LoadingState } from "@/components/LoadingState";
import { PageHeader } from "@/components/PageHeader";
import { RankingBadge } from "@/components/PriorityBadge";
import { RankingBanner } from "@/components/RankingBanner";
import { stageLabel, StageBadge } from "@/components/StageBadge";
import {
  APIError,
  createBatchJob,
  getInbox,
  type InboxItem,
  type InboxPage,
  type InboxPriority,
  type LeadStage,
} from "@/lib/api";
import { MAX_SELECTED, readSelection, saveSelection } from "@/lib/leadSelection";

import { SelectedDraftJobs, type SubmittedDrafts } from "./SelectedDraftJobs";

const PAGE_SIZE = 50;
const TABS: (LeadStage | "all")[] = ["all", "to_review", "approved", "outdated", "needs_draft", "needs_score", "rejected", "simulated", "sent"];
const PRIORITIES: InboxPriority[] = ["Hot", "Warm", "Cold", "needs_data"];
const PRIORITY_LABELS: Record<InboxPriority, string> = { Hot: "Hot", Warm: "Warm", Cold: "Cold", needs_data: "Needs data" };

type Filters = { stage: LeadStage | "all"; priority?: InboxPriority; q: string; actionable: boolean; page: number };
const DEFAULTS: Filters = { stage: "all", q: "", actionable: false, page: 1 };

function parseFilters(search: string): Filters {
  const params = new URLSearchParams(search);
  const stage = params.get("stage") as LeadStage;
  const priority = params.get("priority") as InboxPriority;
  const page = Number(params.get("page"));
  return {
    stage: TABS.includes(stage) ? stage : "all",
    priority: PRIORITIES.includes(priority) ? priority : undefined,
    q: (params.get("q") ?? "").trim().slice(0, 100),
    actionable: ["true", "1"].includes(params.get("actionable") ?? ""),
    page: Number.isSafeInteger(page) && page > 0 ? page : 1,
  };
}

function inboxUrl(filters: Filters) {
  const params = new URLSearchParams();
  if (filters.stage !== "all") params.set("stage", filters.stage);
  if (filters.priority) params.set("priority", filters.priority);
  if (filters.q) params.set("q", filters.q);
  if (filters.actionable) params.set("actionable", "true");
  if (filters.page > 1) params.set("page", String(filters.page));
  return params.size ? `/leads?${params}` : "/leads";
}

function selectable(item: InboxItem) {
  return item.band !== null && !item.blocked && !item.ranking_outdated;
}

function LeadRanking({ item }: { item: InboxItem }) {
  const explanation = item.ranking_outdated ? "Rank again against your current target customers."
    : !item.band ? "Rank this lead to check its fit." : item.strongest_match || item.ranking_reason;
  return (
    <div className="space-y-1">
      <div className="flex flex-wrap items-center gap-2">
        <RankingBadge priority={item.priority} band={item.band} outdated={item.ranking_outdated} />
        {item.priority && item.score !== null && <span className="tabular text-xs text-slate-600">{item.score}/100</span>}
      </div>
      {explanation && <p className="text-xs leading-5 text-slate-700">{explanation}</p>}
      {!!item.missing_fields?.length && (
        <p className="text-xs leading-5 text-amber-800">Missing {item.missing_fields.join(", ")}</p>
      )}
    </div>
  );
}

function LeadsInbox() {
  const { session } = useAuth();
  const guest = session?.role === "guest";
  const readOnly = session?.role === "viewer";
  const scope = JSON.stringify([session?.username, session?.expires_at]);
  const router = useRouter();
  const params = useSearchParams()?.toString() ?? "";
  const [filters, setFilters] = useState(() => parseFilters(params));
  const [search, setSearch] = useState(filters.q);
  const [page, setPage] = useState<InboxPage | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState(() => readSelection(scope));
  const [drafting, setDrafting] = useState(false);
  const [submitted, setSubmitted] = useState<SubmittedDrafts[]>([]);
  const { status: ai } = useAIStatus();
  const [draftMessage, setDraftMessage] = useState<string | null>(null);
  const [draftError, setDraftError] = useState<string | null>(null);
  const [reload, setReload] = useState(0);
  const byBatch = new Map<string, string[]>();
  for (const [id, batch] of selected) byBatch.set(batch, [...(byBatch.get(batch) ?? []), id]);
  const checks = useDraftCheck(Array.from(byBatch, ([batch, ids]) => ({ batch, ids })), false, reload);
  const canDraft = !drafting && !!page && ai?.mode !== "unavailable" && !readOnly;
  const { stage, priority, actionable, q, page: pageNumber } = filters;
  const returnTo = inboxUrl(filters);
  const currentUrl = useRef(returnTo);
  const offset = (pageNumber - 1) * PAGE_SIZE;

  useEffect(() => { saveSelection(scope, selected); }, [scope, selected]);

  // Restore browser Back/Forward navigation without overwriting a newer search as the URL settles.
  useEffect(() => {
    const incoming = parseFilters(params);
    const url = inboxUrl(incoming);
    if (currentUrl.current === url) return;
    currentUrl.current = url;
    setFilters(incoming);
    setSearch(incoming.q);
  }, [params]);

  const navigate = useCallback((next: Filters, push = false) => {
    const url = inboxUrl(next);
    currentUrl.current = url;
    setFilters(next);
    if (push) router.push(url);
    else router.replace(url, { scroll: false });
  }, [router]);

  useEffect(() => {
    if (search.trim() === q) return;
    const timer = window.setTimeout(() => navigate({ ...filters, q: search.trim(), page: 1 }), 250);
    return () => window.clearTimeout(timer);
  }, [search, filters, q, navigate]);

  function filter(changes: Partial<Filters>) {
    navigate({ ...filters, q: search.trim(), ...changes, page: 1 });
  }

  useEffect(() => {
    let active = true;
    setError(null);
    setPage(null);
    getInbox({ stage: stage === "all" ? undefined : stage, priority, q: q || undefined, actionable: actionable || undefined,
      offset, limit: PAGE_SIZE })
      .then((result) => {
        if (!active) return;
        const last = Math.max(1, Math.ceil(result.total / PAGE_SIZE));
        if (pageNumber > last) {
          navigate({ ...filters, page: last });
          return;
        }
        setPage(result);
        // Only discard a choice when the lead is known to be ineligible.
        setSelected((previous) => {
          if (!previous.size) return previous;
          if (result.counts.all === 0) return new Map();
          const next = new Map(previous);
          for (const item of result.items) if (!selectable(item)) next.delete(item.id);
          return next.size === previous.size ? previous : next;
        });
      })
      .catch((e) => {
        if (active) setError(e instanceof APIError ? (e.detail ?? e.message) : "Could not load leads.");
      });
    return () => { active = false; };
  }, [stage, priority, q, actionable, offset, pageNumber, reload]);

  function toggle(item: InboxItem) {
    setSubmitted([]);
    setDraftMessage(null);
    setDraftError(null);
    setSelected((previous) => {
      const next = new Map(previous);
      if (next.has(item.id)) next.delete(item.id);
      else if (next.size < MAX_SELECTED) next.set(item.id, item.batch_id);
      return next;
    });
  }

  const finishDrafts = useCallback((succeeded: string[]) => {
    setSelected((previous) => {
      const next = new Map(previous);
      succeeded.forEach((id) => next.delete(id));
      return next;
    });
    setDrafting(false);
    setDraftMessage(succeeded.length
      ? `${succeeded.length} new ${succeeded.length === 1 ? "draft" : "drafts"} ready for review. Nothing is approved or sent automatically.`
      : "No drafts were prepared. Check the job details before retrying.");
    setReload((n) => n + 1);
  }, []);

  async function draftSelected(regenerate = false) {
    if (!checks.checks || !canDraft) return;
    setDrafting(true);
    setDraftError(null);
    setDraftMessage(null);
    setSubmitted([]);
    const failures: string[] = [];
    const queued: SubmittedDrafts[] = [];
    for (const group of checks.checks) {
      const allowed = regenerate ? group.existing_ids : group.eligible_ids;
      const ids = group.ids.filter((id) => allowed?.includes(id));
      if (!ids.length || group.incomplete) continue;
      try {
        const job = await createBatchJob(group.batch, "selected_outreach", {
          lead_ids: ids, ...(regenerate ? { regenerate: true } : {}),
        });
        queued.push({ job, ids });
      } catch (e) {
        failures.push(e instanceof APIError ? (e.detail ?? e.message) : "Could not queue drafts.");
      }
    }
    if (queued.length) {
      setSubmitted(queued);
      setDraftMessage("Preparing drafts for eligible leads. You’ll review each draft before sending.");
    } else {
      setDrafting(false);
      if (!failures.length) failures.push("No eligible leads for this action.");
    }
    if (failures.length) setDraftError(`${failures.join(" ")} Unqueued leads stay selected for retry.`);
  }

  const hasFilters = stage !== "all" || priority || actionable || q;
  const offPage = selected.size - (page?.items.filter((item) => selected.has(item.id)).length ?? 0);
  return (
    <div className="min-w-0 space-y-5">
      <PageHeader
        title="Leads"
        description={guest ? "Explore the sample companies by fit. Select leads to draft emails or open one to review a draft."
          : "Your leads are ranked by fit with your target customers. Open a lead to review the evidence and draft."}
        actions={session?.role === "operator" && <>
          <Button variant="secondary" icon="upload" onClick={() => router.push("/imports")}>Import leads</Button>
          <Button onClick={() => router.push("/leads/new")}>Add one lead</Button>
        </>}
      />

      <RankingBanner refreshKey={reload} onRecalculated={() => setReload((n) => n + 1)} />

      <div className="flex flex-wrap gap-1.5" role="tablist" aria-label="Stage">
        {TABS.filter((tab) => !guest || tab !== "sent").map((tab) => {
          const active = tab === stage;
          // The API's stage counts are global. Only the filtered total is valid with other filters.
          const count = priority || q || actionable ? (active ? page?.total : undefined) : page?.counts[tab];
          return (
            <button key={tab} type="button" role="tab" aria-selected={active}
              id={`stage-${tab}`} aria-controls="lead-results" tabIndex={active ? 0 : -1}
              onKeyDown={(event) => {
                const index = TABS.indexOf(tab);
                const move: Record<string, number> = {
                  ArrowRight: (index + 1) % TABS.length,
                  ArrowLeft: (index + TABS.length - 1) % TABS.length,
                  Home: 0, End: TABS.length - 1,
                };
                if (!(event.key in move)) return;
                event.preventDefault();
                const destination = TABS[move[event.key]];
                document.getElementById(`stage-${destination}`)?.focus();
                filter({ stage: destination });
              }}
              onClick={() => filter({ stage: tab })}
              className={`rounded-full px-3 py-2 text-sm font-medium transition-colors ${
                active ? "bg-slate-900 text-white" : "bg-white text-slate-600 ring-1 ring-slate-200 hover:bg-slate-50"}`}>
              {tab === "all" ? "All" : stageLabel(tab, guest)}
              {count !== undefined && <span className={`ml-1.5 tabular ${active ? "text-slate-300" : "text-slate-500"}`}>{count}</span>}
            </button>
          );
        })}
      </div>

      <div className="flex flex-wrap items-center gap-3">
        <label className="relative w-full sm:w-auto sm:max-w-sm sm:flex-1">
          <span className="sr-only">Search companies or contacts</span>
          <Icon name="search" className="pointer-events-none absolute left-3 top-3 h-4 w-4 text-slate-400" />
          <input value={search} onChange={(e) => setSearch(e.target.value)} maxLength={100} placeholder="Search companies or contacts"
            className="w-full rounded-lg border border-slate-300 bg-white py-2 pl-9 pr-3 text-base sm:text-sm" />
        </label>
        <label className="flex items-center gap-2 text-sm text-slate-700">
          Priority
          <select value={priority ?? ""} onChange={(e) => filter({ priority: (e.target.value || undefined) as InboxPriority | undefined })}
            className="rounded-lg border border-slate-300 bg-white px-2 py-2 text-base sm:text-sm">
            <option value="">Any</option>
            {PRIORITIES.map((p) => <option key={p} value={p}>{PRIORITY_LABELS[p]}</option>)}
          </select>
        </label>
        <label className="flex cursor-pointer items-center gap-2 py-2 text-sm text-slate-700">
          <input type="checkbox" checked={actionable} onChange={(e) => filter({ actionable: e.target.checked })} />
          Actionable only
        </label>
        {hasFilters && <Button size="sm" variant="ghost" onClick={() => { setSearch(""); navigate(DEFAULTS); }}>Clear filters</Button>}
      </div>

      {selected.size > 0 && !readOnly && (
        <div className="flex flex-wrap items-center gap-3 rounded-lg border border-brand-200 bg-brand-50 p-3 text-sm text-slate-800">
          <span className="font-medium">{selected.size} selected</span>
          {page && offPage > 0 && <span>{offPage} outside this page. Drafting includes eligible selections across pages.</span>}
          {selected.size === MAX_SELECTED && <span>Selection limit reached.</span>}
          <div className="w-full space-y-2">
            {checks.note}
            <DraftingModel />
          </div>
          <Button size="sm" icon="sparkles" loading={drafting} disabled={!canDraft || !checks.eligible} onClick={() => void draftSelected()}>
            Draft outreach for selected
          </Button>
          <RegenerateDrafts key={Array.from(selected.keys()).join(",")} count={checks.existing} disabled={!canDraft}
            onConfirm={() => void draftSelected(true)} />
          <Button size="sm" variant="ghost" disabled={drafting} onClick={() => { setSelected(new Map()); setDraftError(null); setSubmitted([]); }}>Clear</Button>
        </div>
      )}
      {draftMessage && <p role="status" className="text-sm text-slate-700">{draftMessage}</p>}
      {draftError && <ErrorMessage>{draftError}</ErrorMessage>}
      {submitted.length > 0 && <SelectedDraftJobs key={submitted.map(({ job }) => job.id).join(",")} jobs={submitted} onDone={finishDrafts} />}

      <div id="lead-results" role="tabpanel" aria-labelledby={`stage-${stage}`} className="space-y-3">
      {error && <><ErrorMessage>{error}</ErrorMessage>
        <Button variant="secondary" onClick={() => setReload((n) => n + 1)}>Retry loading leads</Button></>}
      {!page && !error && <LoadingState />}
      {page && (
        <p aria-live="polite" className="text-sm text-slate-600">
          {page.items.length ? `Showing ${offset + 1}–${offset + page.items.length} of ` : ""}
          {page.total} {hasFilters ? "matching " : ""}{page.total === 1 ? "lead" : "leads"}
          {hasFilters && ` · ${page.counts.all} total`}
        </p>
      )}
      {page && !page.items.length && (
        <div className="rounded-xl border border-dashed border-slate-300 bg-white p-8 text-center text-sm text-slate-600">
          {page.counts.all === 0 ? guest ? "Use Reset demo above to restore your sample leads." : readOnly ? "No leads yet." : (
            <>No leads yet. <Link href="/imports" className="font-medium text-brand-700 hover:underline">Import a list</Link> to get started.</>
          ) : "No leads match these filters."}
        </div>
      )}
      {page && page.items.length > 0 && (
        <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-card">
          <table className="block w-full divide-y divide-slate-200 text-sm md:table md:table-fixed">
            <thead className="sr-only bg-slate-50 text-left text-xs font-semibold uppercase tracking-wide text-slate-500 md:not-sr-only md:table-header-group">
              <tr>
                {!readOnly && <th className="w-10"><span className="sr-only">Select</span></th>}
                <th className="px-3 py-3">Company</th>
                <th className="w-[32%] px-3 py-3">Ranking</th>
                <th className="px-3 py-3">Stage</th>
                <th className="hidden px-3 py-3 xl:table-cell">Draft by</th>
                <th className="px-3 py-3">Import</th>
              </tr>
            </thead>
            <tbody className="block divide-y divide-slate-100 md:table-row-group">
              {page.items.map((item) => {
                const href = `/leads/${item.id}?returnTo=${encodeURIComponent(returnTo)}`;
                const date = item.batch_created_at && new Date(item.batch_created_at);
                return (
                  <tr key={item.id} className="grid cursor-pointer grid-cols-[auto_minmax(0,1fr)] gap-y-2 break-words p-4 hover:bg-slate-50 md:table-row md:p-0"
                    onClick={() => router.push(href)}>
                    {!readOnly && (
                      <td className="row-span-4 pr-3 md:px-3 md:py-3" onClick={(e) => e.stopPropagation()}>
                        <input type="checkbox" aria-label={`Select ${item.company_name}`} className="h-4 w-4"
                          checked={selected.has(item.id)}
                          disabled={drafting || !selectable(item) || (!selected.has(item.id) && selected.size >= MAX_SELECTED)}
                          title={item.blocked ? "Do not contact" : !selectable(item) ? "Rank this lead first" : undefined}
                          onChange={() => toggle(item)} />
                      </td>
                    )}
                    <td className="col-start-2 md:px-3 md:py-3">
                      <Link href={href} className="font-semibold text-slate-900 hover:text-brand-700" onClick={(e) => e.stopPropagation()}>
                        {item.company_name}
                      </Link>
                      <div className="mt-1 text-xs text-slate-600">
                        {[item.contact_name, item.contact_title].filter(Boolean).join(" · ") || item.industry}
                      </div>
                    </td>
                    <td className="col-start-2 md:px-3 md:py-3" title={item.ranking_reason ?? undefined}><LeadRanking item={item} /></td>
                    <td className="col-start-2 md:px-3 md:py-3">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <StageBadge stage={item.stage} demo={guest} />
                        {item.blocked && <span className="text-xs font-medium text-red-700">Do not contact</span>}
                        {item.delivery_unknown && <span className="text-xs font-medium text-amber-700">Delivery unknown</span>}
                      </div>
                    </td>
                    <td className="hidden px-3 py-3 text-slate-600 xl:table-cell">{item.draft_model ? draftModelLabel(item.draft_model) : "—"}</td>
                    <td className="col-start-2 text-xs text-slate-600 md:px-3 md:py-3">
                      <Link href={`/batches/${item.batch_id}`} className="hover:text-brand-700" onClick={(e) => e.stopPropagation()}>
                        {item.batch_name || "Unnamed import"}
                        {date && <time className="mt-1 block text-slate-500" dateTime={item.batch_created_at}>
                          {date.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })}
                        </time>}
                      </Link>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {page.total > PAGE_SIZE && (
            <nav aria-label="Lead pages" className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 p-3 text-sm">
              <span>Page {pageNumber} of {Math.ceil(page.total / PAGE_SIZE)}</span>
              <div className="flex gap-2">
                <Button variant="secondary" disabled={pageNumber <= 1} onClick={() => navigate({ ...filters, page: pageNumber - 1 }, true)}>Previous</Button>
                <Button variant="secondary" disabled={offset + PAGE_SIZE >= page.total} onClick={() => navigate({ ...filters, page: pageNumber + 1 }, true)}>Next</Button>
              </div>
            </nav>
          )}
        </div>
      )}
      </div>
    </div>
  );
}

export default function LeadsPage() {
  return (
    <Suspense fallback={<LoadingState />}>
      <LeadsInbox />
    </Suspense>
  );
}
