"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import { Button } from "@/components/Button";
import { Card } from "@/components/Card";
import { Donut } from "@/components/charts";
import { ErrorMessage } from "@/components/ErrorMessage";
import { Icon } from "@/components/Icon";
import { LoadingState } from "@/components/LoadingState";
import { PageHeader } from "@/components/PageHeader";
import { APIError, getMetricsDashboard } from "@/lib/api";
import { useAuth } from "@/components/AuthProvider";
import { SAMPLE_CSV_URL } from "@/lib/sampleData";
import type { MetricsDashboard } from "@/types/api";

export default function MetricsPage() {
  const router = useRouter();
  const [metrics, setMetrics] = useState<MetricsDashboard | null>(null);
  const [error, setError] = useState<string | null>(null);
  const role = useAuth().session?.role;

  const load = useCallback(async () => {
    setError(null);
    try {
      setMetrics(await getMetricsDashboard());
    } catch (e) {
      setError(
        e instanceof APIError
          ? (e.detail ?? e.message)
          : "Failed to load metrics",
      );
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const isEmpty = metrics != null && metrics.total_leads_uploaded === 0;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Insights"
        description="See which leads have a current draft and track the conversations you record."
        actions={
          (error || (metrics && !isEmpty)) ? (
            <Button variant="secondary" icon="refresh" onClick={load}>
              Refresh
            </Button>
          ) : undefined
        }
      />

      {error && <ErrorMessage>{error}</ErrorMessage>}
      {!metrics && !error && <LoadingState text="Loading metrics…" />}

      {isEmpty && (
        <Card>
          <div className="flex flex-col items-center gap-3 py-10 text-center">
            <span className="grid h-12 w-12 place-items-center rounded-xl bg-brand-50 text-brand-600">
              <Icon name="chart" className="h-6 w-6" />
            </span>
            <div className="text-lg font-semibold text-slate-900">
              No data yet
            </div>
            {role === "operator" ? (
              <>
                <p className="max-w-sm text-sm text-slate-600">Add your first leads to start tracking progress.</p>
                <div className="flex flex-wrap justify-center gap-2">
                  <Button icon="upload" onClick={() => router.push("/imports")}>Import leads</Button>
                  <Link href="/leads/new" className="rounded-lg border border-slate-300 px-4 py-2 text-sm font-medium hover:bg-slate-50">Add one lead</Link>
                </div>
                <a href={SAMPLE_CSV_URL} download className="text-xs font-medium text-brand-700 hover:underline">Download the CSV template</a>
              </>
            ) : (
              <p className="text-sm text-slate-600">
                {role === "guest" ? "Use Reset demo to restore your sample companies." : "Insights appear after leads have been added."}
              </p>
            )}
          </div>
        </Card>
      )}

      {metrics && !isEmpty && <Dashboard m={metrics} />}
    </div>
  );
}

function Totals({ values }: { values: [string, number | string][] }) {
  return (
    <dl className="grid grid-cols-2 gap-x-4 gap-y-5 sm:grid-cols-4">
      {values.map(([label, value]) => (
        <div key={label}>
          <dt className="text-sm font-medium text-slate-600">{label}</dt>
          <dd className="tabular mt-1 text-2xl font-semibold text-slate-900">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

function Dashboard({ m }: { m: MetricsDashboard }) {
  const leads = m.lead_counts;
  const progress = [
    { name: "Active leads", count: m.total_leads_uploaded, color: "bg-brand-600" },
    { name: "Currently ranked", count: m.fit_scored_leads, color: "bg-brand-500" },
    { name: "With a draft", count: leads.drafted, color: "bg-indigo-500" },
    { name: "Current draft approved", count: leads.approved, color: "bg-emerald-600" },
    { name: "Sent to Slack", count: leads.sent, color: "bg-teal-600" },
    { name: "Simulated handoffs", count: leads.simulated, color: "bg-slate-400" },
  ];
  return (
    <div className="space-y-5">
      <DataModeBanner mode={m.data_mode} />
      <Card title="Customer conversations" icon="chart"
        subtitle="Each active lead counts once per outcome you record. Slack handoffs and copies do not count as customer contact.">
        <Totals values={[
          ["Contacted", leads.contacted], ["Replied", leads.replied], ["Converted", leads.converted],
          ["Reply rate", leads.contacted ? leads.reply_rate + "%" : "—"],
        ]} />
        <p className="mt-4 text-sm text-slate-600">
          {leads.contacted ? <>{leads.replied_after_contact} of {leads.contacted} contacted leads have a reply recorded after contact.</>
            : "Record a contact on a lead to start measuring reply rate."}
        </p>
      </Card>

      <div className="grid gap-5 lg:grid-cols-2">
        <Card title="Lead progress" subtitle="Each row shows distinct leads as a share of active leads." icon="layers">
          <dl className="space-y-3">
            {progress.map(({ name, count, color }) => {
              const percent = Math.round(100 * count / m.total_leads_uploaded);
              return (
                <div key={name} className="grid grid-cols-[1fr_auto] gap-1.5 text-sm">
                  <dt className="text-slate-700">{name}</dt>
                  <dd className="tabular font-semibold">{count.toLocaleString()} <span className="ml-2 text-xs font-normal text-slate-500">{percent}%</span></dd>
                  <div aria-hidden="true" className="col-span-2 h-1.5 rounded-full bg-slate-100">
                    <div className={"h-full rounded-full " + color} style={{ width: percent + "%" }} />
                  </div>
                </div>
              );
            })}
          </dl>
          <p className="mt-4 text-xs text-slate-600">Handoffs count only for the latest approved version. A real Slack handoff takes precedence over a simulation.</p>
        </Card>
        <Card title="Target customer fit" icon="target"
          subtitle={m.ranking_profile_version ? "Current rankings for seller profile version " + m.ranking_profile_version : undefined}>
          {m.ranking_state === "ready" ? (
            <>
              <div className="flex justify-center py-2 [&>div]:flex-wrap [&>div]:justify-center">
                <Donut centerValue={m.fit_scored_leads} centerLabel="Ranked" size={148} segments={[
                  { label: "Hot", value: m.hot_leads, color: "#ef4444" },
                  { label: "Warm", value: m.warm_leads, color: "#f59e0b" },
                  { label: "Cold", value: m.cold_leads, color: "#64748b" },
                  { label: "Needs data", value: m.fit_insufficient_evidence, color: "#818cf8" },
                ]} />
              </div>
              <p className="mt-3 text-sm text-slate-600">
                {m.fit_scored_leads ? <>Average match {m.average_lead_score}/100. </> : null}
                {m.fit_outdated_leads} outdated rankings.
              </p>
              {m.fit_insufficient_evidence > 0 && (
                <Link className="mt-2 inline-block text-sm font-medium text-brand-700 hover:underline" href="/leads?priority=needs_data">
                  Review leads with missing information
                </Link>
              )}
            </>
          ) : (
            <p className="text-sm text-slate-600">
              <Link className="font-medium text-brand-700 hover:underline" href="/seller-profile">
                {m.ranking_state === "setup_required" ? "Add target customers" : "Activate a seller profile"}
              </Link>{" "}to rank your leads.
            </p>
          )}
        </Card>
      </div>

      <Card title="Draft versions" icon="sparkles"
        subtitle="New drafts and saved edits each create a version. Each version counts once by its latest review.">
        <Totals values={[
          ["Saved versions", m.outreach_generated], ["Approved versions", m.outreach_approved],
          ["Rejected versions", m.outreach_rejected], ["Pending review", m.outreach_pending_review],
          ["Approved of reviewed", m.outreach_approved + m.outreach_rejected ? m.reviewed_approval_rate + "%" : "—"],
          ["Current drafts to review", leads.pending_review], ["Current drafts rejected", leads.rejected],
          ["Outdated drafts", leads.outdated],
        ]} />
        <p className="mt-4 text-xs text-slate-600">Repeat reviews replace the previous decision for that version, so the approval rate can never pass 100%. Older versions stay in this history.</p>
      </Card>

      <Card title="Slack activity" icon="send" subtitle="Attempts include retries and earlier versions. Simulations stay inside the app.">
        <Totals values={[
          ["Real handoffs", m.real_messages_delivered], ["Simulations", m.mock_messages_delivered],
          ["Delivery outcome unknown", m.push_unknown_count], ["Failed attempts", m.failed_push_count],
        ]} />
        {!!m.push_unknown_count && <p className="mt-4 text-sm text-amber-800">Check Slack before retrying any handoff with an unknown outcome.</p>}
      </Card>

      <ModeBreakdown m={m} />
      <Card title="Estimated time saved" icon="clock">
        <p className="text-sm text-slate-700"><strong>{m.estimated_time_saved_minutes.toLocaleString()} minutes</strong> estimated at 5 minutes per ranked lead.
          Actual time saved is not measured.</p>
        <p className="mt-2 text-sm text-slate-600">{m.missing_data_rate}% of active leads lack an email address or website.</p>
      </Card>
    </div>
  );
}

const DATA_MODE_TEXT: Record<MetricsDashboard["data_mode"], string | null> = {
  empty: null,
  mock_only:
    "Drafting and Slack activity used local tools. For simulated handoffs, no message left this app.",
  real_only: "Recorded model or Slack activity used live integrations.",
  mixed: "This data mixes mock and real activity. The tables below separate draft generation and Slack handoffs.",
};

function DataModeBanner({ mode }: { mode: MetricsDashboard["data_mode"] }) {
  const text = DATA_MODE_TEXT[mode];
  if (!text) return null;
  return (
    <div
      aria-label="Data mode"
      className={`rounded-xl border p-3.5 text-sm ${
        mode === "mock_only"
          ? "border-brand-200 bg-brand-50 text-brand-800"
          : "border-amber-200 bg-amber-50 text-amber-900"
      }`}
    >
      {text}
    </div>
  );
}

const MODE_LABEL = { mock: "Mock", real: "Real", unknown: "Not recorded" } as const;

function ModeBreakdown({ m }: { m: MetricsDashboard }) {
  const modes = ["mock", "real", "unknown"] as const;
  return (
    <Card
      title="Activity by mode"
      subtitle="Draft versions are grouped by their original generator. Slack attempts are grouped by delivery mode."
      icon="chart"
    >
      <div className="grid min-w-0 gap-6 xl:grid-cols-2">
        <div className="min-w-0 overflow-x-auto"><table aria-label="Generation by mode" className="w-full min-w-[460px] text-sm">
          <thead>
            <tr className="text-left text-xs text-slate-500">
              <th className="py-1">Drafts</th>
              <th>Generated</th>
              <th>Approved</th>
              <th>Rejected</th>
              <th>Pending</th>
              <th>Approval rate</th>
            </tr>
          </thead>
          <tbody>
            {modes.map((mode) => {
              const g = m.generation_by_mode[mode];
              return (
                <tr key={mode} className="border-t border-slate-100">
                  <td className="py-1.5 font-medium text-slate-700">{MODE_LABEL[mode]}</td>
                  <td>{g.drafts_generated}</td>
                  <td>{g.drafts_approved}</td>
                  <td>{g.drafts_rejected}</td>
                  <td>{g.drafts_pending_review}</td>
                  <td>{g.approval_rate}%</td>
                </tr>
              );
            })}
          </tbody>
        </table></div>
        <div className="min-w-0 overflow-x-auto"><table aria-label="Delivery by mode" className="w-full min-w-[460px] text-sm">
          <thead>
            <tr className="text-left text-xs text-slate-500">
              <th className="py-1">Slack</th>
              <th>Attempts</th>
              <th>Delivered</th>
              <th>Unique leads</th>
              <th>Failed</th>
              <th>Unknown</th>
              <th>Pending</th>
            </tr>
          </thead>
          <tbody>
            {modes.map((mode) => {
              const d = m.delivery_by_mode[mode];
              return (
                <tr key={mode} className="border-t border-slate-100">
                  <td className="py-1.5 font-medium text-slate-700">{MODE_LABEL[mode]}</td>
                  <td>{d.attempts}</td>
                  <td>{d.delivered}</td>
                  <td>{d.unique_leads_delivered}</td>
                  <td>{d.failed}</td>
                  <td>{d.outcome_unknown}</td>
                  <td>{d.pending}</td>
                </tr>
              );
            })}
          </tbody>
        </table></div>
      </div>
      <p className="mt-3 text-xs text-slate-500">
        Slack recorded {m.real_messages_delivered} real handoffs and {m.mock_messages_delivered} simulations.
        &ldquo;Not recorded&rdquo; covers rows from before these fields existed.
      </p>
    </Card>
  );
}

