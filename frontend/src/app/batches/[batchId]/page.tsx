"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";

import { useAuth } from "@/components/AuthProvider";
import { BatchSummaryCard } from "@/components/BatchSummaryCard";
import { JobsPanel } from "@/components/JobsPanel";
import { Button } from "@/components/Button";
import { Card } from "@/components/Card";
import { ErrorMessage } from "@/components/ErrorMessage";
import { LeadTable } from "@/components/LeadTable";
import { LoadingState } from "@/components/LoadingState";
import { PageHeader } from "@/components/PageHeader";
import { RankingBadge } from "@/components/PriorityBadge";
import { importDate } from "@/lib/leadNavigation";
import {
  APIError,
  getBatch,
  getBatchFitScores,
  getBatchFitSummary,
  getBatchReadiness,
  getLeads,
} from "@/lib/api";
import type {
  BatchFitSummary,
  CurrentReadiness,
  Lead,
  LeadBatch,
  LeadFitScore,
} from "@/types/api";

const PAGE_SIZE = 50;

// Mirrors the backend's INCOMPLETE_BATCH_STATUSES: the import has not
// finished committing, so nothing in it may be routed.
const INCOMPLETE_BATCH_STATUSES = new Set(["partial", "uploading"]);

type PageExtras = {
  fitScores: Record<string, LeadFitScore>;
  readiness: Record<string, CurrentReadiness>;
};

export default function BatchDetailPage() {
  const { session } = useAuth();
  const params = useParams<{ batchId: string }>();
  const batchId = params?.batchId ?? "";
  const [batch, setBatch] = useState<LeadBatch | null>(null);
  const [leads, setLeads] = useState<Lead[] | null>(null);
  const [leadTotal, setLeadTotal] = useState(0);
  const [hasMoreLeads, setHasMoreLeads] = useState(false);
  const [loadingMoreLeads, setLoadingMoreLeads] = useState(false);
  // Per-lead data for the loaded pages. Each is fetched with ONE bounded
  // request per page of leads (never one request per lead), keyed by
  // lead id so it can't be misattributed even if two pages overlap.
  const [fitScores, setFitScores] = useState<Record<string, LeadFitScore>>({});
  const [readiness, setReadiness] = useState<Record<string, CurrentReadiness>>({});
  // Distinct-lead ranking counts for the whole batch (current ranking per lead).
  const [fitSummary, setFitSummary] = useState<BatchFitSummary | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [moreError, setMoreError] = useState<string | null>(null);
  const [showDetails, setShowDetails] = useState(false);

  // Bumped on every batchId change; responses for an older batch are dropped.
  const generationRef = useRef(0);

  const fetchPageExtras = useCallback(
    async (leadPage: Lead[], offset: number): Promise<PageExtras> => {
      const page = { limit: leadPage.length || 1, offset };
      const [fitPage, readinessPage] = await Promise.all([
        getBatchFitScores(batchId, page),
        getBatchReadiness(batchId, page),
      ]);
      const extras: PageExtras = { fitScores: {}, readiness: {} };
      for (const f of fitPage.items) extras.fitScores[f.lead_id] = f;
      for (const r of readinessPage.items) extras.readiness[r.lead_id] = r;
      return extras;
    },
    [batchId],
  );

  const load = useCallback(async () => {
    if (!batchId) return;
    const generation = ++generationRef.current;
    setError(null);
    setMoreError(null);
    setLoadingMoreLeads(false);
    try {
      const [b, leadPage, summary] = await Promise.all([
        getBatch(batchId),
        getLeads(batchId, { limit: PAGE_SIZE, offset: 0 }),
        getBatchFitSummary(batchId),
      ]);
      const extras = await fetchPageExtras(leadPage.items, 0);
      if (generationRef.current !== generation) return; // stale
      setBatch(b);
      setLeads(leadPage.items);
      setLeadTotal(leadPage.total);
      setHasMoreLeads(leadPage.has_more);
      setFitSummary(summary);
      setFitScores(extras.fitScores);
      setReadiness(extras.readiness);
    } catch (e) {
      if (generationRef.current !== generation) return;
      setError(
        e instanceof APIError ? (e.detail ?? e.message) : "Could not load this import.",
      );
    }
  }, [batchId, fetchPageExtras]);

  async function loadMoreLeads() {
    if (!leads || loadingMoreLeads) return;
    setMoreError(null);
    const generation = generationRef.current;
    setLoadingMoreLeads(true);
    try {
      const offset = leads.length;
      const leadPage = await getLeads(batchId, { limit: PAGE_SIZE, offset });
      const extras = await fetchPageExtras(leadPage.items, offset);
      if (generationRef.current !== generation) return; // stale
      setLeads((prev) => [...(prev ?? []), ...leadPage.items]);
      setHasMoreLeads(leadPage.has_more);
      setFitScores((prev) => ({ ...prev, ...extras.fitScores }));
      setReadiness((prev) => ({ ...prev, ...extras.readiness }));
    } catch (e) {
      if (generationRef.current !== generation) return;
      setMoreError(
        e instanceof APIError ? (e.detail ?? e.message) : "Failed to load more leads",
      );
    } finally {
      if (generationRef.current === generation) setLoadingMoreLeads(false);
    }
  }

  useEffect(() => {
    setBatch(null);
    setLeads(null);
    setShowDetails(false);
    void load();
    return () => { generationRef.current += 1; };
  }, [load]);

  if (!batch || batch.id !== batchId || !leads) {
    return error ? (
      <div className="space-y-3">
        <ErrorMessage>{error}</ErrorMessage>
        <Button variant="secondary" onClick={() => void load()}>Retry loading import</Button>
      </div>
    ) : <LoadingState text="Loading import…" />;
  }

  const batchIncomplete = INCOMPLETE_BATCH_STATUSES.has(batch.status);
  const rankingReady = fitSummary?.ranking_state === "ready";
  const readOnly = session?.role === "viewer";

  return (
    <div className="min-w-0 space-y-5">
      <PageHeader
        eyebrow={batch.created_at ? "Import · " + importDate(batch.created_at) : "Import"}
        title={batch.name ?? "Unnamed import"}
        back={{ href: "/imports", label: "All imports" }}
        description={session?.role === "guest"
          ? "Open a lead to review its draft and preview a simulated Slack handoff."
          : "Open a lead to review its draft. Preview and confirm each Slack handoff on that lead’s page."}
      />
      <BatchSummaryCard batch={batch} />

      {batchIncomplete && (
        <div role="alert" className="rounded-lg border border-amber-200 bg-amber-50 p-4 text-sm text-amber-950">
          This import is incomplete. <Link className="font-medium underline" href="/imports">Resume the import</Link> before ranking or preparing drafts.
        </div>
      )}
      {!rankingReady && !batchIncomplete && !readOnly && (
        <p className="rounded-lg bg-amber-50 p-4 text-sm text-amber-900">
          <Link className="font-medium underline" href="/seller-profile">Set up your target customers</Link> to rank leads in this import.
        </p>
      )}
      <JobsPanel key={batch.id} batchId={batch.id} batchIncomplete={batchIncomplete}
        rankingReady={rankingReady} onComplete={load} />

      {fitSummary && rankingReady && (
        <Card title="How well these leads fit" icon="target">
          {fitSummary.scored_leads === 0 ? (
            <p className="text-sm text-slate-600">No current rankings. {!readOnly && !batchIncomplete && "Choose Rank all leads to compare these companies with your target customers."}</p>
          ) : (
            <div className="flex flex-wrap items-center gap-4 text-sm">
              <span className="flex items-center gap-1.5"><RankingBadge priority="Hot" band="strong_match" /> {fitSummary.hot}</span>
              <span className="flex items-center gap-1.5"><RankingBadge priority="Warm" band="partial_match" /> {fitSummary.warm}</span>
              <span className="flex items-center gap-1.5"><RankingBadge priority="Cold" band="weak_match" /> {fitSummary.cold}</span>
              <span className="flex items-center gap-1.5">
                <RankingBadge priority={null} band="insufficient_evidence" /> {fitSummary.insufficient_evidence}
              </span>
              {fitSummary.average_fit_score !== null && <span className="text-slate-600">Average score {fitSummary.average_fit_score}/100</span>}
            </div>
          )}
          <p className="mt-2 text-sm text-slate-600">
            {fitSummary.scored_leads.toLocaleString()} of {fitSummary.total_leads.toLocaleString()} leads ranked.
            {fitSummary.outdated_leads > 0 && ` ${fitSummary.outdated_leads.toLocaleString()} ${fitSummary.outdated_leads === 1 ? "lead needs" : "leads need"} a fresh ranking after changes to target customers.`}
          </p>
          {showDetails && <p className="mt-1 text-xs text-slate-600">Seller profile version {fitSummary.profile_version} · {fitSummary.score_rows.toLocaleString()} rankings including previous versions</p>}
        </Card>
      )}

      {error && <div className="space-y-2">
        <ErrorMessage>{error}</ErrorMessage>
        <Button variant="secondary" onClick={() => void load()}>Retry loading import</Button>
      </div>}

      <div className="flex flex-wrap items-center justify-between gap-2">
        <div aria-live="polite" className="text-sm text-slate-600">
          Showing {leads.length.toLocaleString()} of {leadTotal.toLocaleString()} leads
        </div>
        <button
          type="button"
          aria-pressed={showDetails}
          onClick={() => setShowDetails((value) => !value)}
          className="text-sm font-medium text-brand-700 hover:underline"
        >
          {showDetails ? "Hide ranking details" : "Show ranking details"}
        </button>
      </div>
      <LeadTable
        leads={leads}
        fitScores={fitScores}
        readiness={readiness}
        showDetails={showDetails}
      />
      {moreError && <ErrorMessage>{moreError}</ErrorMessage>}
      {hasMoreLeads && (
        <div className="flex justify-center">
          <button
            type="button"
            onClick={loadMoreLeads}
            disabled={loadingMoreLeads}
            className="text-sm font-medium text-brand-600 hover:text-brand-700 disabled:opacity-50"
          >
            {loadingMoreLeads ? "Loading…" : moreError ? "Retry loading more leads" : "Load more leads"}
          </button>
        </div>
      )}
    </div>
  );
}
