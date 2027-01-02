"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";

import { useAuth } from "@/components/AuthProvider";
import { leadsReturnPath } from "@/lib/leadNavigation";
import { DraftActions } from "@/components/DraftActions";
import { draftModelLabel } from "@/components/AIStatusProvider";
import { AIOutputCard } from "@/components/AIOutputCard";
import { Button } from "@/components/Button";
import { Card } from "@/components/Card";
import { CurrentReadinessCard } from "@/components/CurrentReadinessCard";
import { ErrorMessage } from "@/components/ErrorMessage";
import { Icon } from "@/components/Icon";
import { LoadingState } from "@/components/LoadingState";
import { PageHeader } from "@/components/PageHeader";
import { RankingBadge } from "@/components/PriorityBadge";
import { LeadsActivity } from "@/components/LeadsActivity";
import { SlackHandoff } from "@/components/SlackHandoff";
import { PushHistory } from "@/components/PushHistory";
import { RankingCard } from "@/components/RankingCard";
import { StatusBadge } from "@/components/StatusBadge";
import { usePaginatedHistory } from "@/hooks/usePaginatedHistory";
import {
  APIError,
  type DraftOptions,
  type PushPreview,
  approveOutreach,
  resolvePush,
  generateOutreach,
  generateSummary,
  getAIOutputs,
  getLatestAIOutput,
  getLead,
  getLeadFitScore,
  getLeadReadiness,
  getPushes,
  getReviewState,
  getSellerProfileStatus,
  pushLead,
  rejectOutreach,
  reviseOutput,
  scoreLeadFit,
} from "@/lib/api";
import type {
  AIOutput,
  CurrentReadiness,
  Lead,
  LeadFitScore,
  ReviewState,
  SellerProfileStatus,
} from "@/types/api";

type ActionLabel =
  | "Rank"
  | "Summary"
  | "Outreach"
  | "Push"
  | "Approve"
  | "Reject"
  | "Edit"
  | "Refresh"
  | "Resolve"
  | null;

export default function LeadDetailPage() {
  const { session } = useAuth();
  const guest = session?.role === "guest";
  const params = useParams<{ leadId: string }>();
  const leadId = params?.leadId ?? "";
  const [backPath, setBackPath] = useState("/leads");
  useEffect(() => setBackPath(leadsReturnPath(window.location.search)), [leadId]);

  const [lead, setLead] = useState<Lead | null>(null);
  // The lead's ranking against the active seller profile's target
  // customers (`is_current` false = ranked against earlier preferences).
  const [fitScore, setFitScore] = useState<LeadFitScore | null>(null);
  // CURRENT readiness + routing eligibility (live state, independent of
  // whether the lead was ever fit-scored). `undefined` = not resolved yet
  // or the lookup failed; push stays disabled until it resolves.
  const [readiness, setReadiness] = useState<CurrentReadiness | undefined>(
    undefined,
  );
  // Authoritative "what draft would approve/reject act on right now" --
  // resolved via a dedicated backend lookup (Part D.4), never by searching
  // whatever page of history happens to be loaded client-side. `null` means
  // "resolved: no outreach draft exists"; `undefined` means "not resolved
  // yet / lookup failed" -- these are deliberately distinct so the approve
  // UI never renders against an unresolved or failed lookup as if it were
  // a confirmed "no draft" state (Part D.3/D.4 of the Phase 4 closeout).
  const [latestOutreach, setLatestOutreach] = useState<
    AIOutput | null | undefined
  >(undefined);
  const [outreachLookupError, setOutreachLookupError] = useState<
    string | null
  >(null);
  // Which seller revision outreach generation would use right now.
  // `undefined` = not resolved yet or the lookup failed (the backend still
  // decides on every generate request).
  const [sellerStatus, setSellerStatus] = useState<
    SellerProfileStatus | undefined
  >(undefined);
  const [sellerStatusError, setSellerStatusError] = useState<string | null>(
    null,
  );
  // Phase 6: the shared review state (the same one Slack delivery
  // enforces). `undefined` = not resolved yet or the lookup failed.
  const [reviewState, setReviewState] = useState<ReviewState | undefined>(undefined);
  const [reviewStateError, setReviewStateError] = useState<string | null>(null);
  const [rejecting, setRejecting] = useState(false);
  // Phase 10: the reviewer's acknowledgement of the current draft's quality
  // flags, keyed by draft id so it never carries over to another draft.
  const [flagsAckFor, setFlagsAckFor] = useState<string | null>(null);
  const [rejectReason, setRejectReason] = useState("");
  const [editing, setEditing] = useState(false);
  const [tone, setTone] = useState<DraftOptions["tone"]>("professional");
  const [length, setLength] = useState<DraftOptions["length"]>("standard");
  const [editConflict, setEditConflict] = useState(false);
  const [editFields, setEditFields] = useState({ subject: "", email_body: "", call_note: "" });
  const [loadingLead, setLoadingLead] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);
  const [busy, setBusy] = useState<ActionLabel>(null);

  const outputsHistory = usePaginatedHistory(leadId, (id, limit, offset) =>
    getAIOutputs(id, { limit, offset }),
  );
  const pushesHistory = usePaginatedHistory(leadId, (id, limit, offset) =>
    getPushes(id, { limit, offset }),
  );

  // Same stale-response guard as usePaginatedHistory, applied here too
  // (Part A.2 of the Phase 4 closeout): a slow response for a lead the
  // user has already navigated away from must never overwrite the newly
  // selected lead's state. Bumped on every leadId change.
  const generationRef = useRef(0);

  const refreshLatestOutreach = useCallback(
    async (generation: number) => {
      setOutreachLookupError(null);
      try {
        const output = await getLatestAIOutput(leadId, "outreach_email");
        if (generationRef.current !== generation) return; // stale
        setLatestOutreach(output);
      } catch (e) {
        if (generationRef.current !== generation) return; // stale
        if (e instanceof APIError && e.status === 404) {
          setLatestOutreach(null); // resolved: no outreach draft exists yet
        } else {
          // Lookup genuinely failed (network, 5xx, etc.) -- leave
          // latestOutreach at `undefined` so the approve/reject UI stays
          // hidden rather than silently falling back to a stale prior
          // lead's draft or rendering with nothing to act on.
          setLatestOutreach(undefined);
          setOutreachLookupError(
            e instanceof APIError
              ? (e.detail ?? e.message)
              : "Failed to look up the current outreach draft.",
          );
        }
      }
    },
    [leadId],
  );

  const refreshSellerStatus = useCallback(async (generation: number) => {
    setSellerStatusError(null);
    try {
      const status = await getSellerProfileStatus();
      if (generationRef.current !== generation) return; // stale
      setSellerStatus(status);
    } catch (e) {
      if (generationRef.current !== generation) return; // stale
      setSellerStatus(undefined);
      setSellerStatusError(
        e instanceof APIError
          ? (e.detail ?? e.message)
          : "Could not check the active seller profile.",
      );
    }
  }, []);

  const refreshReviewState = useCallback(async (generation: number) => {
    setReviewStateError(null);
    try {
      const value = await getReviewState(leadId);
      if (generationRef.current !== generation) return; // stale
      setReviewState(value);
    } catch (e) {
      if (generationRef.current !== generation) return; // stale
      setReviewState(undefined);
      setReviewStateError(
        e instanceof APIError ? (e.detail ?? e.message) : "Could not load the review state.",
      );
    }
  }, [leadId]);

  const load = useCallback(async () => {
    if (!leadId) return;
    const generation = generationRef.current;
    setReviewState(undefined);
    void refreshReviewState(generation);
    // Independent of the lead's own data: a failure here must not hide the
    // lead, so it runs alongside the sequential loads below.
    void refreshSellerStatus(generation);
    setLoadingLead(true);
    setError(null);
    setLead(null);
    setFitScore(null);
    setReadiness(undefined);
    setLatestOutreach(undefined);
    try {
      const leadData = await getLead(leadId);
      if (generationRef.current !== generation) return; // stale
      setLead(leadData);

      await refreshLatestOutreach(generation);

      const readinessData = await getLeadReadiness(leadId);
      if (generationRef.current !== generation) return; // stale
      setReadiness(readinessData);

      try {
        const fitData = await getLeadFitScore(leadId);
        if (generationRef.current !== generation) return; // stale
        setFitScore(fitData);
      } catch (e) {
        if (generationRef.current !== generation) return; // stale
        if (e instanceof APIError && e.status === 404) {
          setFitScore(null);
        } else {
          throw e;
        }
      }
    } catch (e) {
      if (generationRef.current !== generation) return; // stale
      setError(
        e instanceof APIError ? (e.detail ?? e.message) : "Failed to load lead",
      );
    } finally {
      if (generationRef.current === generation) setLoadingLead(false);
    }
  }, [leadId, refreshLatestOutreach, refreshSellerStatus, refreshReviewState]);

  useEffect(() => {
    generationRef.current += 1;
    setTone("professional");
    setLength("standard");
    setEditConflict(false);
    setFlagsAckFor(null);
    setBusy(null);
    setInfo(null);
    setRejecting(false);
    setRejectReason("");
    setEditing(false);
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [leadId]);

  async function runAction(
    label: Exclude<ActionLabel, null>,
    fn: () => Promise<unknown>,
  ): Promise<boolean> {
    // Everything below was captured from THIS render (this lead). If the
    // user navigates to another lead while `fn` is in flight, the
    // follow-up refresh must not run: `load`/`reload` here still point at
    // the old lead and would paint its data into the new lead's page.
    const generation = generationRef.current;
    setBusy(label);
    setError(null);
    setInfo(null);
    try {
      await fn();
      if (generationRef.current !== generation) return false; // navigated away
      setInfo(`${label} complete.`);
      await load();
      if (generationRef.current !== generation) return true;
      outputsHistory.refresh();
      pushesHistory.refresh();
      return true;
    } catch (e) {
      if (generationRef.current !== generation) return false;
      if (label === "Edit" && e instanceof APIError && e.status === 409) setEditConflict(true);
      setError(
        e instanceof APIError
          ? (e.detail ?? e.message)
          : e instanceof Error
            ? e.message
            : `${label} failed.`,
      );
      return false;
    } finally {
      if (generationRef.current === generation) setBusy(null);
    }
  }

  // Current restrictions are re-checked immediately before sending, not
  // taken from whatever this page loaded earlier (the backend enforces
  // the same exclusions again at dispatch).
  async function pushWithCurrentCheck(preview: PushPreview) {
    const generation = generationRef.current;
    setBusy("Push");
    setInfo(null);
    setError(null);
    try {
      const fresh = await getLeadReadiness(leadId);
      if (generationRef.current !== generation) throw new Error("You left the lead. Nothing was sent.");
      setReadiness(fresh);
      if (fresh.eligibility.excluded) {
        throw new Error(`Not pushed: excluded from routing (${fresh.eligibility.reasons.join(", ")}).`);
      }
      return await pushLead(leadId, preview.requires_confirmation, preview.preview_hash);
    } finally {
      if (generationRef.current === generation) {
        pushesHistory.refresh();
        setBusy(null);
      }
    }
  }

  // Only the explicit demo CTA can start a free local draft. Consume the
  // flag before the request so refresh and Back cannot repeat it.
  useEffect(() => {
    if (!guest || lead?.id !== leadId || loadingLead || busy || latestOutreach !== null ||
        sellerStatus?.state !== "active") return;
    const url = new URL(window.location.href);
    if (url.searchParams.get("draft") !== "1") return;
    url.searchParams.delete("draft");
    window.history.replaceState(window.history.state, "", url);
    void runAction("Outreach", () => generateOutreach(leadId));
  }, [guest, lead?.id, leadId, loadingLead, busy, latestOutreach, sellerStatus?.state]);

  if (!lead) {
    return error ? (
      <div className="space-y-3">
        <ErrorMessage>{error}</ErrorMessage>
        <Button variant="secondary" onClick={() => void load()}>Retry loading lead</Button>
      </div>
    ) : <LoadingState text="Loading lead…" />;
  }

  const blocked = ["do_not_contact", "unsubscribed", "disqualified", "needs_review"].includes(lead.status);
  // Delivery also needs a current approval of the exact draft; the backend
  // enforces it at dispatch, this only avoids offering a doomed push.
  const exactDraft = !!latestOutreach && reviewState?.draft_id === latestOutreach.id &&
    reviewState.draft_content_hash === latestOutreach.content_hash;
  const staleDraft = reviewState?.delivery_blockers.some(code => [
    "draft_not_from_active_seller_profile", "draft_inputs_changed_since_generation",
  ].includes(code));
  const approved = exactDraft && reviewState?.approval_applicable && !staleDraft;
  const pushBlocked =
    blocked || editing || busy !== null || readiness === undefined ||
    readiness.eligibility.excluded ||
    !approved;
  // Actions that target a specific draft are only enabled once the
  // authoritative lookup has actually resolved to a real draft -- never
  // while it's still in flight (`undefined`, not yet resolved this
  // navigation) or failed (Part A.2: "disable stale actions during
  // navigation or lookup failure").
  const canReviewOutreach = latestOutreach !== undefined && latestOutreach !== null;
  const draftFlagCodes = Array.from(
    new Set((latestOutreach?.quality_flags ?? []).map((flag) => flag.code)),
  ).sort();
  const unresolved = draftFlagCodes.includes("placeholder_text");
  const flagsAcknowledged =
    draftFlagCodes.length === 0 || (latestOutreach != null && flagsAckFor === latestOutreach.id);
  const canEditOutreach =
    canReviewOutreach && latestOutreach?.output_schema_version === "v2";

  function startEditing() {
    if (!latestOutreach) return;
    const content = latestOutreach.content as Record<string, unknown>;
    setEditFields({
      subject: String(content.subject ?? ""),
      email_body: String(content.email_body ?? ""),
      call_note: String(content.call_note ?? ""),
    });
    setRejecting(false);
    setEditConflict(false);
    setEditing(true);
  }

  async function saveEdit() {
    if (!latestOutreach) return;
    const target = latestOutreach;
    const saved = await runAction("Edit", () =>
      reviseOutput(leadId, target.id, target.content_hash, {
        ...(target.content as Record<string, unknown>),
        ...editFields,
      }),
    );
    // On failure the editor stays open with the text intact.
    if (saved) {
      setFlagsAckFor(null);
      setEditing(false);
    }
  }

  async function confirmReject() {
    if (!latestOutreach || !rejectReason.trim()) return;
    const target = latestOutreach;
    const done = await runAction("Reject", () =>
      rejectOutreach(leadId, target.id, target.content_hash, rejectReason.trim()),
    );
    if (done) {
      setRejecting(false);
      setRejectReason("");
    }
  }
  // Known to have no active seller revision: generation would be refused,
  // so don't offer it. When the status is unknown the backend decides.
  const outreachUnavailable =
    blocked || (sellerStatus !== undefined && sellerStatus.state !== "active");
  const activeSellerProfileId =
    sellerStatus === undefined ? undefined : (sellerStatus.active_profile?.id ?? null);

  const draftAuthor = latestOutreach ? draftModelLabel(latestOutreach.model_used) : null;
  const reviewActions = canReviewOutreach && latestOutreach ? (
    <div className="flex flex-wrap items-center gap-2">
      {unresolved && <p role="alert" className="w-full text-sm text-red-800">Replace all placeholders and save the edited draft before approval.</p>}
      {reviewState && !exactDraft && <p role="alert" className="w-full text-sm text-amber-900">The draft changed. Refresh to review the latest version.</p>}
      {staleDraft && <p className="w-full text-sm text-amber-900">Lead or seller details changed. Regenerate the draft before approving it.</p>}
      {!unresolved && !approved && !staleDraft && draftFlagCodes.length > 0 && (
        <label className="flex w-full items-center gap-2 rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-900">
          <input
            type="checkbox"
            aria-label="I reviewed the quality flags"
            checked={flagsAckFor === latestOutreach.id}
            onChange={(e) => setFlagsAckFor(e.target.checked ? latestOutreach.id : null)}
          />
          I reviewed the {draftFlagCodes.length} quality flag
          {draftFlagCodes.length === 1 ? "" : "s"} on this draft
        </label>
      )}
      <Button
        icon="check"
        loading={busy === "Approve"}
        disabled={!exactDraft || unresolved || staleDraft || !flagsAcknowledged || editing || busy !== null || !!approved}
        onClick={() =>
          runAction("Approve", () =>
            approveOutreach(
              leadId,
              latestOutreach.id,
              latestOutreach.content_hash,
              flagsAcknowledged ? draftFlagCodes : [],
            ),
          )
        }
      >
        {approved ? "Approved" : "Approve outreach"}
      </Button>
      {canEditOutreach && (
        <Button variant="secondary" disabled={busy !== null} onClick={startEditing}>
          Edit draft
        </Button>
      )}
      <Button
        variant="ghost"
        disabled={busy !== null}
        onClick={() => {
          setEditing(false);
          setRejecting(true);
        }}
      >
        Reject outreach
      </Button>
    </div>
  ) : null;

  return (
    <div className="space-y-6">
      <PageHeader
        title={lead.company_name}
        back={{ href: backPath, label: backPath === "/leads" ? "All leads" : "Back to results" }}
        description={
          <span className="flex flex-wrap items-center gap-2">
            {!fitScore && !loadingLead && <RankingBadge priority={null} band={null} />}
            {fitScore && (
              <RankingBadge
                priority={fitScore.is_current ? fitScore.priority : null}
                band={fitScore.is_current ? fitScore.band : null}
                outdated={!fitScore.is_current}
              />
            )}
            <StatusBadge status={lead.status} />
            {fitScore?.is_current && fitScore.priority && <span className="text-slate-600">{fitScore.fit_score}/{fitScore.max_fit_score}</span>}
            {lead.industry && <span className="text-slate-500">· {lead.industry}</span>}
            {lead.location && <span className="text-slate-500">· {lead.location}</span>}
          </span>
        }
        actions={<>
          {session?.role === "operator" && !editing && <Link href={`/leads/${lead.id}/edit`}
            className="rounded-lg border bg-white px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50">Edit lead</Link>}
          <Button
            variant="ghost"
            icon="refresh"
            loading={busy === "Refresh"}
            disabled={editing || busy !== null}
            onClick={() => runAction("Refresh", async () => undefined)}
          >
            Refresh
          </Button>
        </>}
      />

      {blocked && <div role="status" className="rounded-lg border border-amber-200 bg-amber-50 p-4 text-sm text-amber-950">
        <strong>Outreach blocked.</strong> {lead.status === "needs_review" ? "Check the contact preference before proceeding." : "This contact is excluded from outreach."}
        {" "}Editing or importing this contact again keeps that restriction in place.
      </div>}
      {!blocked && fitScore?.is_current && (fitScore.strongest_match || !!fitScore.missing_fields?.length) && <div className="rounded-lg bg-slate-50 px-4 py-3 text-sm text-slate-700">
        <strong>{fitScore.priority ? "Why this lead" : "More information needed"}</strong>
        {fitScore.strongest_match && <p className="mt-1">{fitScore.strongest_match}</p>}
        {!!fitScore.missing_fields?.length && <p className="mt-1">Missing information includes {fitScore.missing_fields.slice(0, 3).join(", ")}.</p>}
      </div>}
      <SellerStatusNotice
        status={sellerStatus}
        error={sellerStatusError}
        onRetry={() => void refreshSellerStatus(generationRef.current)}
      />

      {info && (
        <div role="status" className="flex items-center gap-2.5 rounded-lg border border-brand-200 bg-brand-50 p-3.5 text-sm text-brand-900">
          <Icon name="check" className="h-4 w-4 flex-none text-brand-600" />
          {info}
        </div>
      )}
      {error && !editing && <ErrorMessage>{error}</ErrorMessage>}

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-[minmax(0,1fr)_20rem]">
        <div className="min-w-0 space-y-6">
          <section aria-labelledby="draft-heading" className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h2 id="draft-heading" className="text-lg font-semibold text-slate-900">
                  Current outreach draft
                </h2>
                <p className="text-sm text-slate-500">
                  {draftAuthor
                    ? `Written by: ${draftAuthor}. Automated checks can miss mistakes. Verify names and claims before use.`
                    : "Drafts use only this lead's record and your seller profile."}
                </p>
              </div>
              <div className="flex flex-wrap items-end gap-2">
                <label className="text-xs font-medium text-slate-700">Tone
                  <select className="mt-1 block rounded-lg border bg-white px-2 py-2 text-sm" value={tone} disabled={editing || !!busy}
                    onChange={event => setTone(event.target.value as DraftOptions["tone"])}>
                    <option value="professional">Professional</option><option value="friendly">Friendly</option><option value="direct">Direct</option>
                  </select>
                </label>
                <label className="text-xs font-medium text-slate-700">Length
                  <select className="mt-1 block rounded-lg border bg-white px-2 py-2 text-sm" value={length} disabled={editing || !!busy}
                    onChange={event => setLength(event.target.value as DraftOptions["length"])}>
                    <option value="standard">Standard</option><option value="short">Short</option>
                  </select>
                </label>
                <Button
                  variant={latestOutreach ? "secondary" : "primary"}
                  icon="sparkles"
                  loading={busy === "Outreach"}
                  disabled={outreachUnavailable || editing || rejecting || busy !== null || latestOutreach === undefined}
                  onClick={() => runAction("Outreach", () => generateOutreach(leadId, {
                    tone, length, ...(latestOutreach ? { expected_output_id: latestOutreach.id } : {}),
                  }))}
                >
                  {latestOutreach ? "Regenerate draft" : "Generate outreach"}
                </Button>
              </div>
            </div>
            {/*
              This card ALWAYS renders the exact content the approve/reject
              buttons act on, fetched via the authoritative latest-outreach
              lookup -- never inferred from the paginated history. The
              reviewer must be able to read this exact draft before approving.
            */}
            {latestOutreach === undefined ? (
              outreachLookupError ? (
                <Card>
                  <div className="space-y-2">
                    <ErrorMessage>{outreachLookupError}</ErrorMessage>
                    <div className="text-xs text-slate-500">
                      Reload the saved draft to continue.
                      <Button size="sm" variant="secondary" onClick={() => void load()}>Retry draft lookup</Button>
                    </div>
                  </div>
                </Card>
              ) : (
                <LoadingState text="Resolving the current draft…" />
              )
            ) : latestOutreach === null ? (
              <div className="rounded-xl border border-dashed border-slate-300 bg-white p-8 text-center text-sm text-slate-600">
                {blocked ? "Drafting is unavailable for this contact." : <>No outreach draft yet. Press <em>Generate outreach</em> to write one.</>}
              </div>
            ) : (
              <AIOutputCard
                output={latestOutreach}
                isLatestOfType
                activeSellerProfileId={activeSellerProfileId}
              />
            )}
          </section>

          {rejecting && latestOutreach && (
            <Card title="Reject this draft" subtitle="Say what is wrong so the next draft can be better.">
              <label className="block text-sm font-medium text-slate-700">
                Reason for rejecting (required)
                <textarea
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                  rows={2}
                  maxLength={2000}
                  value={rejectReason}
                  disabled={busy !== null}
                  onChange={(e) => setRejectReason(e.target.value)}
                />
              </label>
              <div className="mt-3 flex gap-2">
                <Button
                  variant="danger"
                  loading={busy === "Reject"}
                  disabled={!rejectReason.trim()}
                  onClick={() => void confirmReject()}
                >
                  Confirm rejection
                </Button>
                <Button variant="ghost" disabled={busy === "Reject"} onClick={() => setRejecting(false)}>
                  Cancel
                </Button>
              </div>
            </Card>
          )}

          {editing && latestOutreach && (
            <Card
              title="Edit draft"
              subtitle="Saving creates a new revision. The original model output is kept unchanged, and the new revision needs its own review."
            >
              <div className="space-y-3">
                {(["subject", "email_body", "call_note"] as const).map((field) => (
                  <label key={field} className="block text-sm font-medium text-slate-700">
                    {field === "subject" ? "Subject" : field === "email_body" ? "Body" : "Call note"}
                    <textarea
                      className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                      rows={field === "email_body" ? 8 : 2}
                      value={editFields[field]}
                      disabled={busy === "Edit"}
                      onChange={(e) => setEditFields((prev) => ({ ...prev, [field]: e.target.value }))}
                    />
                  </label>
                ))}
                {error && <ErrorMessage>{error}</ErrorMessage>}
                {editConflict && <p role="alert" className="text-sm text-amber-900">
                  This revision changed while you were editing. Copy your changes before reloading the saved draft.
                </p>}
                <div className="flex flex-wrap gap-2">
                  <Button disabled={editConflict || !editFields.subject.trim() || !editFields.email_body.trim()} loading={busy === "Edit"} onClick={() => void saveEdit()}>
                    Save as new revision
                  </Button>
                  <Button variant="ghost" disabled={busy === "Edit"} onClick={() => {
                    setEditing(false);
                    setError(null);
                    if (editConflict) { setEditConflict(false); void load(); }
                  }}>
                    {editConflict ? "Discard and reload" : "Cancel"}
                  </Button>
                </div>
              </div>
            </Card>
          )}

          <Card title="Your review" icon="check" subtitle="Approve the exact draft above, edit it, or reject it.">
            <div className="space-y-4">
              <ReviewStateCard
                state={reviewState}
                error={reviewStateError}
                onRetry={() => void refreshReviewState(generationRef.current)}
              />
              {blocked ? <p className="text-sm">This email is available for reference only.</p> : editing ? <p role="status" className="text-sm">Save or cancel your changes to continue.</p> : reviewActions}
              {!blocked && !editing && latestOutreach && approved && (
                <DraftActions key={latestOutreach.id} output={latestOutreach} company={lead.company_name} />
              )}
            </div>
          </Card>

          <LeadsActivity key={leadId} leadId={leadId} blocked={blocked} />
          <Card title="Slack handoff" icon="send" subtitle={guest ? "Practice sharing an approved draft inside the demo." : "Optional team handoff. You can copy or export an approved draft without Slack."}>
            <div className="space-y-4">
              <SlackHandoff key={leadId + ":" + latestOutreach?.id + ":" + !!approved}
                leadId={leadId} draftId={latestOutreach?.id} contentHash={latestOutreach?.content_hash}
                pending={busy === "Push"} disabled={pushBlocked} confirm={pushWithCurrentCheck}
                reason={blocked || readiness?.eligibility.excluded ? "This lead is excluded from routing."
                  : !approved ? "Approve the current draft first." : undefined} />
              <section>
                <div className="mb-2 flex items-center justify-between">
                  <h3 className="text-sm font-semibold text-slate-900">Push history</h3>
                  {pushesHistory.total > 0 && (
                    <span className="text-xs text-slate-500">
                      Showing {pushesHistory.items.length.toLocaleString()} of{" "}
                      {pushesHistory.total.toLocaleString()}
                    </span>
                  )}
                </div>
                <HistoryPanel
                  state={pushesHistory}
                  emptyLabel="Not sent yet."
                  renderItems={(items) => (
                    <PushHistory
                      pushes={items} currentDraftId={approved ? latestOutreach?.id : undefined}
                      onResolve={(pushId, resolution) =>
                        void runAction("Resolve", () => resolvePush(pushId, resolution))
                      }
                    />
                  )}
                />
              </section>
            </div>
          </Card>
        </div>

        <aside className="min-w-0 space-y-6">
          <Card title="Contact" icon="users">
            <dl className="space-y-3">
              <Field label="Name" value={lead.contact_name} />
              <Field label="Title" value={lead.contact_title} />
              <Field label="Email" value={lead.contact_email} />
              <Field label="Website" value={lead.website} />
              <Field label="Company size" value={lead.company_size} />
              <Field label="Source" value={lead.source} />
            </dl>
            {lead.cleaned_data && Object.keys(lead.cleaned_data).length > 0 && (
              <div className="mt-4 border-t border-slate-200 pt-4">
                <div className="text-xs font-medium uppercase tracking-wide text-slate-500">Notes from your import</div>
                <dl className="mt-2 space-y-2">
                  {Object.entries(lead.cleaned_data).map(([k, v]) => (
                    <Field key={k} label={k.replace(/_/g, " ")} value={stringify(v)} />
                  ))}
                </dl>
              </div>
            )}
          </Card>

          <section className="space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold text-slate-900">Why this ranking</h2>
              <Button
                variant="ghost"
                size="sm"
                loading={busy === "Rank"} disabled={editing || busy !== null}
                onClick={() => runAction("Rank", () => scoreLeadFit(leadId))}
              >
                {fitScore ? "Rank again" : "Rank lead"}
              </Button>
            </div>
            <Card>
              {fitScore ? (
                <RankingCard fit={fitScore} />
              ) : (
                <div className="text-sm text-slate-600">
                  Not ranked yet. Leads are ranked against the target customers in your{" "}
                  <Link href="/seller-profile" className="font-medium text-brand-700 hover:underline">seller profile</Link>.
                </div>
              )}
            </Card>
          </section>
        </aside>
      </div>

      <details className="group rounded-xl border border-slate-200 bg-white shadow-card">
        <summary className="flex cursor-pointer list-none items-center justify-between px-5 py-4 text-sm font-semibold text-slate-900">
          Technical details
          <span className="text-xs font-normal text-slate-500 group-open:hidden">
            Eligibility, review record and full AI history
          </span>
        </summary>
        <div className="space-y-6 border-t border-slate-100 p-5">
          {reviewState && (
            <section className="space-y-1 text-xs text-slate-500">
              <h2 className="mb-2 text-base font-semibold text-slate-900">Review record</h2>
              <p>
                Each review records the signed-in account that made it. Reviews made before sign-in
                existed are labeled &quot;local-demo-unauthenticated&quot;.
                {reviewState.draft_content_hash && (
                  <> Current draft content hash: <span className="font-mono">{reviewState.draft_content_hash.slice(0, 12)}</span>.</>
                )}
              </p>
              <p aria-label="Source freshness">
                Source: {reviewState.source.provider ?? reviewState.source.batch_source ?? "unknown"}
                {reviewState.source.reported_acquisition_date
                  ? ` · reported acquisition ${reviewState.source.reported_acquisition_date}`
                  : ""}
                . {reviewState.source.freshness_note}
              </p>
            </section>
          )}

          <section>
            <h2 className="mb-3 text-base font-semibold text-slate-900">Current readiness &amp; eligibility</h2>
            {readiness ? (
              <CurrentReadinessCard readiness={readiness.readiness} eligibility={readiness.eligibility} />
            ) : (
              <LoadingState text="Checking current readiness…" />
            )}
          </section>

          <section>
            <div className="mb-3 flex items-center justify-between">
              <h2 className="text-base font-semibold text-slate-900">All AI outputs (history)</h2>
              <div className="flex items-center gap-3">
                {outputsHistory.total > 0 && (
                  <span className="text-sm text-slate-500">
                    Showing {outputsHistory.items.length.toLocaleString()} of{" "}
                    {outputsHistory.total.toLocaleString()}
                  </span>
                )}
                <Button
                  variant="secondary"
                  size="sm"
                  loading={busy === "Summary"} disabled={editing || busy !== null}
                  onClick={() => runAction("Summary", () => generateSummary(leadId))}
                >
                  Generate summary
                </Button>
              </div>
            </div>
            <HistoryPanel
              state={outputsHistory}
              emptyLabel="No AI outputs yet."
              renderItems={(items) => (
                <div className="space-y-3">
                  {items.map((o) => (
                    <AIOutputCard
                      key={o.id}
                      output={o}
                      isLatestOfType={o.output_type !== "outreach_email" || o.id === latestOutreach?.id}
                    />
                  ))}
                </div>
              )}
            />
          </section>
        </div>
      </details>
    </div>
  );
}

const STATUS_LABELS: Record<ReviewState["status"], string> = {
  no_draft: "No outreach draft",
  pending: "Pending review",
  approved: "Approved",
  rejected: "Rejected",
};

/**
 * Phase 6 review workspace summary: status of the exact current draft,
 * whether its approval (if any) still authorizes delivery and why not,
 * the latest decision, and where the company facts came from.
 */
function ReviewStateCard({
  state,
  error,
  onRetry,
}: {
  state: ReviewState | undefined;
  error: string | null;
  onRetry: () => void;
}) {
  if (error) {
    return (
      <div className="space-y-2">
        <ErrorMessage>{error}</ErrorMessage>
        <Button variant="secondary" onClick={onRetry}>
          Retry review state
        </Button>
      </div>
    );
  }
  if (!state) return <LoadingState text="Loading review state…" />;
  const review = state.latest_review;
  if (state.status === "no_draft") {
    return (
      <p aria-label="Review status" className="text-sm text-slate-600">
        Nothing to review yet. Generate a draft first.
      </p>
    );
  }
  return (
    <div>
      <div aria-label="Review status" className="space-y-3 text-sm text-slate-700">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-semibold text-slate-900">{STATUS_LABELS[state.status]}</span>
          {state.draft_origin === "human_edited" && (
            <span className="rounded-md bg-slate-100 px-1.5 py-0.5 text-xs">
              human-edited revision of {state.draft_parent_output_id?.slice(0, 8)}
            </span>
          )}
        </div>
        {state.approval_applicable ? (
          <p className="text-emerald-700">
            The approval applies to this exact draft and its current inputs.
          </p>
        ) : (
          <div>
            <p>Not authorized for delivery:</p>
            <ul className="mt-1 list-inside list-disc">
              {state.delivery_blockers.map((code) => (
                <li key={code}>{state.blocker_explanations[code] ?? code}</li>
              ))}
            </ul>
          </div>
        )}
        {review && (
          <p>
            Last decision: <strong>{review.decision}</strong> by {review.reviewer_label} on{" "}
            {new Date(review.created_at).toLocaleString()}
            {review.reason ? ` · reason: ${review.reason}` : ""}
          </p>
        )}
      </div>
    </div>
  );
}

/**
 * Which seller revision generation uses right now (Phase 5). Generated
 * outputs carry their own recorded revision; this is only the current one.
 */
function SellerStatusNotice({
  status,
  error,
  onRetry,
}: {
  status: SellerProfileStatus | undefined;
  error: string | null;
  onRetry: () => void;
}) {
  if (error) {
    return (
      <div className="flex items-center gap-3 rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-800">
        <span className="flex-1">Seller profile status: {error}</span>
        <Button variant="secondary" onClick={onRetry}>
          Retry seller status
        </Button>
      </div>
    );
  }
  if (!status) return null;
  const active = status.active_profile;
  if (!active) {
    return (
      <div
        role="note"
        className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-sm text-slate-700"
      >
        No seller profile is active, so outreach generation is unavailable.
        Summaries describe only the lead record.{" "}
        <Link href="/seller-profile" className="font-medium text-brand-600 hover:text-brand-700">
          Review and activate a seller profile
        </Link>
      </div>
    );
  }
  const demo = active.profile.profile_kind === "demo";
  return (
    <div
      role="note"
      className={`rounded-lg border p-3 text-sm ${demo ? "border-amber-200 bg-amber-50 text-amber-900" : "border-slate-200 bg-slate-50 text-slate-700"}`}
    >
      New outreach uses seller profile version {active.version} (
      {active.profile.company_name}
      {demo ? ", demonstration only" : ""}).{" "}
      <span className="font-mono text-xs opacity-70">revision {active.content_hash.slice(0, 12)}</span>
    </div>
  );
}

/**
 * Shared rendering for a paginated history panel: distinguishes loading,
 * a genuinely empty result, a failed request (with a retry button and
 * whatever was already loaded still shown above it), and a "load more"
 * control -- Phase 3 closeout Part D.1/D.2.
 */
function HistoryPanel<T>({
  state,
  emptyLabel,
  renderItems,
}: {
  state: ReturnType<typeof usePaginatedHistory<T>>;
  emptyLabel: string;
  renderItems: (items: T[]) => React.ReactNode;
}) {
  if (state.loading) {
    return <LoadingState text="Loading history…" />;
  }

  if (state.items.length === 0) {
    if (state.error) {
      return (
        <Card>
          <div className="space-y-2">
            <ErrorMessage>{state.error}</ErrorMessage>
            <Button variant="secondary" onClick={state.reload}>
              Retry
            </Button>
          </div>
        </Card>
      );
    }
    return (
      <Card>
        <div className="text-sm text-slate-600">{emptyLabel}</div>
      </Card>
    );
  }

  return (
    <div className="space-y-3">
      {renderItems(state.items)}
      {state.error && (
        <div className="flex items-center gap-3 rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-800">
          <span className="flex-1">{state.error}</span>
          <Button variant="secondary" onClick={state.reload}>
            Retry
          </Button>
        </div>
      )}
      {!state.error && state.hasMore && (
        <div className="flex justify-center">
          <button
            type="button"
            onClick={state.loadMore}
            disabled={state.loadingMore}
            className="text-sm font-medium text-brand-600 hover:text-brand-700 disabled:opacity-50"
          >
            {state.loadingMore ? "Loading…" : "Load more"}
          </button>
        </div>
      )}
    </div>
  );
}

function Field({
  label,
  value,
}: {
  label: string;
  value: string | null | undefined;
}) {
  const display = value && String(value).length > 0 ? value : null;
  return (
    <div>
      <dt className="text-xs uppercase tracking-wide text-slate-500">
        {label}
      </dt>
      <dd className="text-sm text-slate-900">
        {display ?? <span className="text-slate-400">-</span>}
      </dd>
    </div>
  );
}

function stringify(value: unknown): string {
  if (value === null || value === undefined) return "";
  if (typeof value === "string") return value;
  return JSON.stringify(value);
}
