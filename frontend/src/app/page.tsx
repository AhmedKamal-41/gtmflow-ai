"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import { useAIStatus } from "@/components/AIStatusProvider";
import { useAuth } from "@/components/AuthProvider";
import { Button } from "@/components/Button";
import { DueReminders } from "@/components/DueReminders";
import { Card } from "@/components/Card";
import { ErrorMessage } from "@/components/ErrorMessage";
import { Icon, type IconName } from "@/components/Icon";
import { LoadingState } from "@/components/LoadingState";
import { RankingBadge, PriorityBadge } from "@/components/PriorityBadge";
import { RankingBanner } from "@/components/RankingBanner";
import { StageBadge } from "@/components/StageBadge";
import { APIError, getInbox, getSellerProfileStatus, type InboxItem, type InboxPage, type LeadStage } from "@/lib/api";
import { SAMPLE_CSV_URL } from "@/lib/sampleData";

// Today: what needs the rep's attention, in workflow order.

const ACTIONABLE: LeadStage[] = ["to_review", "approved", "outdated", "needs_draft", "needs_score"];

const NEXT_STEP: Partial<Record<LeadStage, string>> = {
  to_review: "Review the draft",
  approved: "Copy or export",
  needs_score: "Rank lead",
  needs_draft: "Write a draft",
  outdated: "Write a new draft",
};

function greeting(): string {
  const hour = new Date().getHours();
  return hour < 12 ? "Good morning" : hour < 18 ? "Good afternoon" : "Good evening";
}

function DemoRecommendation({ lead }: { lead: InboxItem }) {
  const draft = lead.stage === "needs_draft";
  const approved = lead.stage === "approved";
  return (
    <section aria-label="Recommended lead" className="flex flex-col gap-5 rounded-xl border border-slate-200 bg-white p-5 shadow-card sm:flex-row sm:items-center sm:justify-between sm:p-6">
      <div className="min-w-0 space-y-2">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="text-lg font-semibold tracking-tight text-slate-900">{lead.company_name}</h2>
          <PriorityBadge priority="Hot" />
          {lead.score !== null && <span className="text-sm font-medium tabular text-slate-600">{lead.score}/100</span>}
        </div>
        <p className="text-sm text-slate-700">{lead.ranking_reason || "This company closely matches the sample seller’s ideal customer."}</p>
        <p className="text-sm text-slate-600">
          {draft ? "Draft a short email, then review and edit it before you approve it."
            : approved ? "Preview a simulated Slack handoff for this approved draft."
            : "Read the draft and check the company facts before you approve it."}
        </p>
      </div>
      <Link href={`/leads/${lead.id}${draft ? "?draft=1" : ""}`} prefetch={false}
        className="inline-flex shrink-0 items-center justify-center gap-2 rounded-lg bg-brand-600 px-4 py-3 text-sm font-medium text-white hover:bg-brand-700">
        <Icon name={draft ? "sparkles" : "arrow-right"} className="h-4 w-4" />
        {draft ? "Draft email" : approved ? "View handoff" : "Review draft"}
      </Link>
    </section>
  );
}

export default function TodayPage() {
  const router = useRouter();
  const { session } = useAuth();
  const guest = session?.role === "guest";
  const { status } = useAIStatus();
  const [inbox, setInbox] = useState<InboxPage | null>(null);
  const [hotNeedingDraft, setHotNeedingDraft] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [sellerFailed, setSellerFailed] = useState(false);
  const [sellerActive, setSellerActive] = useState<boolean | undefined>(undefined);

  const checkSeller = useCallback(() => {
    if (guest) return;
    setSellerFailed(false);
    getSellerProfileStatus()
      .then((status) => setSellerActive(status.state === "active"))
      .catch(() => setSellerFailed(true));
  }, [guest]);
  useEffect(checkSeller, [checkSeller]);

  const load = useCallback(async () => {
    setError(null);
    try {
      const [all, hot] = await Promise.all([
        getInbox({ actionable: true, limit: 8 }),
        getInbox({ priority: "Hot", stage: "needs_draft", actionable: true, limit: 1 }),
      ]);
      setInbox(all);
      setHotNeedingDraft(hot.total);
    } catch (e) {
      setError(e instanceof APIError ? (e.detail ?? e.message) : "Could not load your leads.");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const name = session?.username.split("@")[0];
  const header = (
    <div className="space-y-1">
      <h1 className="text-2xl font-bold tracking-tight text-slate-900 sm:text-3xl">
        {guest ? "Today" : greeting() + (name ? `, ${name}` : "")}
      </h1>
      <p className="text-sm text-slate-600">
        {guest && inbox ? `We ranked ${inbox.counts.all} sample companies. The ${inbox.counts.hot} Hot leads are the closest matches for the sample seller.`
          : "Here is what needs your attention."}
      </p>
    </div>
  );

  if (error && !inbox) return <div className="space-y-6">{header}<ErrorMessage>{error}</ErrorMessage>
    <Button onClick={() => void load()}>Retry loading leads</Button></div>;
  const sellerRetry = sellerFailed && (
    <div className="flex flex-wrap items-center gap-3 rounded-lg bg-amber-50 p-3 text-sm text-amber-900" role="alert">
      We couldn’t check your seller profile.
      <Button variant="secondary" size="sm" onClick={checkSeller}>Retry profile check</Button>
    </div>
  );
  const setup = !guest && sellerActive === false && session?.role !== "viewer";
  if (!inbox) return <div className="space-y-6">{header}<LoadingState /></div>;

  if (inbox.counts.all === 0) {
    if (guest) return <Card title="No sample leads">Use Reset demo above to restore the sample companies.</Card>;
    if (session?.role === "viewer") return <Card title="No leads yet">Your read-only workspace will show leads here once they are added.</Card>;
    return (
      <div className="space-y-6">
        {header}
        {sellerRetry}
        <Card>
          <div className="mx-auto max-w-xl space-y-5 py-8 text-center">
            <span className="mx-auto grid h-12 w-12 place-items-center rounded-xl bg-brand-50 text-brand-600">
              <Icon name="upload" className="h-6 w-6" />
            </span>
            <div className="space-y-2">
              <h2 className="text-lg font-semibold text-slate-900">
                {setup ? "Set up your seller profile" : "Start with your lead list"}
              </h2>
              <p className="text-sm text-slate-600">
                {setup ? "Describe what you sell, your ideal customer and how you sign emails. This gives GTMFlow the details to rank and draft for you."
                  : "Add your first leads to see who matches your customer profile and draft a personalized email."}
              </p>
            </div>
            <div className="flex flex-wrap justify-center gap-2">
              {setup && <Button icon="target" onClick={() => router.push("/seller-profile")}>Set up seller profile</Button>}
              <Button icon="upload" variant={setup ? "secondary" : "primary"} onClick={() => router.push("/imports")}>Import leads</Button>
              <Link href="/leads/new" className="rounded-lg border border-slate-300 px-4 py-2 text-sm font-medium text-slate-800 hover:bg-slate-50">
                Add one lead
              </Link>
            </div>
            <a href={SAMPLE_CSV_URL} download className="inline-block text-xs font-medium text-brand-700 hover:underline">
              Download the CSV template
            </a>
            {error && <ErrorMessage>{error}</ErrorMessage>}
          </div>
        </Card>
      </div>
    );
  }

  const counts = inbox.counts;
  const actionable = inbox.items.filter(item => ACTIONABLE.includes(item.stage) && !item.blocked && !item.delivery_unknown);
  const rankingReady = inbox.ranking.state === "ready";
  const hot = guest ? actionable.filter((item) => item.priority === "Hot") : [];
  const recommendation = hot.find((item) => item.stage === "needs_draft")
    ?? hot.find((item) => item.stage === "to_review") ?? hot.find((item) => item.stage === "approved");
  const next = actionable.filter((item) => item.id !== recommendation?.id).slice(0, 6);
  const tiles: { label: string; value: number; href: string; icon: IconName; tone: string }[] = [
    { label: "Drafts to review", value: counts.to_review, href: "/leads?stage=to_review", icon: "file", tone: "text-amber-600 bg-amber-50" },
    { label: guest ? "Approved drafts" : "Ready to send", value: counts.approved, href: "/leads?stage=approved", icon: "send", tone: "text-emerald-600 bg-emerald-50" },
    { label: "Hot leads without a draft", value: hotNeedingDraft, href: "/leads?stage=needs_draft&priority=Hot", icon: "flame", tone: "text-red-600 bg-red-50" },
    { label: guest ? "Simulated handoffs" : "Sent to Slack", value: guest ? counts.simulated : counts.sent, href: guest ? "/leads?stage=simulated" : "/leads?stage=sent", icon: "check", tone: "text-brand-600 bg-brand-50" },
  ];

  return (
    <div className="space-y-6">
      {header}
      {recommendation && <DemoRecommendation lead={recommendation} />}
      {sellerRetry}
      {setup && (
        <div className="flex flex-wrap items-center gap-4 rounded-xl border border-brand-200 bg-brand-50 p-4">
          <span className="grid h-9 w-9 flex-none place-items-center rounded-lg bg-white text-brand-600">
            <Icon name="target" className="h-5 w-5" />
          </span>
          <div className="min-w-0 flex-1 text-sm">
            <div className="font-semibold text-slate-900">Tell GTMFlow what you sell and who you want as customers</div>
            <div className="text-slate-600">Leads are ranked against your target customers, and drafts may only describe your product the way your seller profile does.</div>
          </div>
          <Link href="/seller-profile" className="rounded-lg bg-brand-600 px-3 py-2 text-sm font-medium text-white hover:bg-brand-700">
            Set up seller profile
          </Link>
        </div>
      )}
      {sellerActive === true && <RankingBanner onRecalculated={() => void load()} />}
      <DueReminders />
      {!guest && counts.simulated > 0 && <Link href="/leads?stage=simulated"
        className="block text-sm text-brand-700 hover:underline">
        {counts.simulated} simulated {counts.simulated === 1 ? "handoff" : "handoffs"} · View practice activity
      </Link>}
      {counts.delivery_unknown > 0 && (
        <div role="alert" className="flex items-center gap-3 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
          <Icon name="alert" className="h-4 w-4 flex-none" />
          <span className="flex-1">
            {counts.delivery_unknown} Slack {counts.delivery_unknown === 1 ? "delivery has" : "deliveries have"} an
            unknown outcome. Check the channel and confirm on the lead page.
          </span>
        </div>
      )}

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        {tiles.map((tile) => (
          <Link key={tile.label} href={tile.href}
            className="rounded-xl border border-slate-200 bg-white p-4 shadow-card transition-colors hover:border-brand-300">
            <span className={`grid h-8 w-8 place-items-center rounded-lg ${tile.tone}`}>
              <Icon name={tile.icon} className="h-4 w-4" />
            </span>
            <div className="mt-3 text-2xl font-bold tabular text-slate-900">{tile.value}</div>
            <div className="text-sm text-slate-600">{tile.label}</div>
          </Link>
        ))}
      </div>

      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_18rem]">
        <Card title="Next up" subtitle={inbox.total ? `${inbox.total.toLocaleString()} leads need attention, with the closest matches first.` : "Based on all leads in this workspace."}
          actions={<Link href="/leads" className="text-sm font-medium text-brand-700 hover:underline">All leads</Link>}
          padding="none">
          {next.length === 0 ? (
            <p className="p-5 text-sm text-slate-600">{recommendation ? "No other leads need attention."
              : setup || !rankingReady ? "Finish your seller setup to rank these leads."
              : counts.delivery_unknown ? "Resolve the uncertain handoffs before retrying."
              : inbox.total === 0 && !sellerFailed && !error ? "All caught up. No leads need action right now."
              : "Check All leads to review the remaining work."}</p>
          ) : (
            <ul className="divide-y divide-slate-100">
              {next.map((item: InboxItem) => (
                <li key={item.id}>
                  <Link href={item.stage === "needs_score" && !rankingReady ? "/seller-profile" : `/leads/${item.id}`} className="flex flex-wrap items-center gap-2 px-5 py-3 hover:bg-slate-50 sm:gap-3">
                    <div className="min-w-0 basis-full sm:flex-1">
                      <div className="truncate font-medium text-slate-900">{item.company_name}</div>
                      <div className="truncate text-xs text-slate-500">
                        {[item.contact_name, item.contact_title].filter(Boolean).join(" · ") || item.industry || "No contact"}
                      </div>
                      {item.ranking_reason && <p className="mt-1 text-xs text-slate-600">{item.strongest_match || item.ranking_reason}</p>}
                      {!!item.missing_fields?.length && <p className="mt-1 text-xs text-slate-600">Missing {item.missing_fields.slice(0, 3).join(", ")}</p>}
                    </div>
                    <RankingBadge priority={item.priority} band={item.band} outdated={item.ranking_outdated} />
                    <StageBadge stage={item.stage} demo={guest} />
                    <span className="text-sm font-medium text-brand-700 sm:w-32 sm:text-right">
                      {item.stage === "needs_score" && !rankingReady ? "Set up ranking" :
                        !item.priority && item.band && item.stage === "needs_draft" ? "Check details" : NEXT_STEP[item.stage]} →
                    </span>
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </Card>

        <Card title="Drafting model" icon="cpu">
          {status ? (
            <div className="space-y-2 text-sm">
              <div className="font-medium text-slate-900">{status.label}</div>
              <p className="text-slate-600">{status.detail}</p>
              <Link href="/settings" className="inline-block text-sm font-medium text-brand-700 hover:underline">
                Model settings
              </Link>
            </div>
          ) : (
            <p className="text-sm text-slate-500">Checking the model…</p>
          )}
        </Card>
      </div>
    </div>
  );
}
