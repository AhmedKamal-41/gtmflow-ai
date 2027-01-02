import Link from "next/link";

import type { CurrentReadiness, Lead, LeadFitScore } from "@/types/api";

import { Card } from "./Card";
import { Icon } from "./Icon";
import { RankingBadge } from "./PriorityBadge";
import { StatusBadge } from "./StatusBadge";

type Props = {
  leads: Lead[];
  fitScores?: Record<string, LeadFitScore | undefined>;
  readiness?: Record<string, CurrentReadiness | undefined>;
  showDetails?: boolean;
};

const GAP_LABEL: Record<string, string> = {
  no_seller_profile_configured: "no seller profile",
  missing_contact_email: "no contact email",
  no_outreach_draft: "no draft",
  draft_not_reviewed: "draft not reviewed",
  draft_rejected: "draft rejected",
  lead_excluded_from_routing: "excluded",
  seller_profile_is_demonstration: "demo seller profile",
};

function RankingDetails({ fit, review }: { fit?: LeadFitScore; review?: CurrentReadiness }) {
  const email = review?.readiness.outbound_email;
  return (
    <div className="space-y-1 text-xs leading-5 text-slate-700">
      {fit && (
        <>
          <p>{fit.explanation}</p>
          <p>Evidence coverage {fit.evidence_coverage_pct.toFixed(0)}%</p>
          {fit.summary.missing.length > 0 && <p>Missing {fit.summary.missing.join(", ").toLowerCase()}</p>}
        </>
      )}
      {review?.eligibility.excluded && (
        <p className="text-red-800">Excluded · {review.eligibility.reasons.map((reason) => reason.replaceAll("_", " ")).join(", ")}</p>
      )}
      {email && (email.status === "ready" ? (
        <p className="text-emerald-800">Ready for email</p>
      ) : (
        <p className="text-amber-900">Email needs attention · {email.gaps.map((g) => GAP_LABEL[g] ?? g.replaceAll("_", " ")).join(", ")}</p>
      ))}
      {!review && !fit && <p>No ranking details yet.</p>}
    </div>
  );
}

export function LeadTable({ leads, fitScores = {}, readiness = {}, showDetails = false }: Props) {
  if (!leads.length) return <Card><p className="text-sm text-slate-600">No leads in this import.</p></Card>;

  return (
    <Card padding="none" className="overflow-hidden">
      <table className="block w-full text-sm md:table md:table-fixed" aria-label="Imported leads">
        <thead className="hidden border-b border-slate-200 bg-slate-50 text-left text-xs font-semibold uppercase tracking-wide text-slate-600 md:table-header-group">
          <tr>
            <th scope="col" className="px-4 py-3">Company</th>
            <th scope="col" className="px-4 py-3">Status</th>
            <th scope="col" className="px-4 py-3">Ranking</th>
            {showDetails && <th scope="col" className="w-1/3 px-4 py-3">Evidence and readiness</th>}
          </tr>
        </thead>
        <tbody className="block divide-y divide-slate-100 md:table-row-group">
          {leads.map((lead) => {
            const fit = fitScores[lead.id];
            return (
              <tr key={lead.id} className="grid grid-cols-2 gap-3 p-4 hover:bg-brand-50/40 md:table-row md:p-0">
                <td className="col-span-2 min-w-0 md:px-4 md:py-3">
                  <Link href={`/leads/${lead.id}`} className="inline-flex max-w-full items-center gap-2 font-semibold text-brand-700 hover:underline">
                    <span className="min-w-0 break-words">{lead.company_name}</span>
                    <Icon name="arrow-right" className="h-4 w-4 shrink-0" />
                  </Link>
                  <p className="mt-1 text-xs text-slate-600">{[lead.contact_name, lead.industry].filter(Boolean).join(" · ")}</p>
                </td>
                <td className="md:px-4 md:py-3">
                  <span className="mb-1 block text-xs text-slate-600 md:hidden">Status</span>
                  <StatusBadge status={lead.status} />
                </td>
                <td className="md:px-4 md:py-3">
                  <span className="mb-1 block text-xs text-slate-600 md:hidden">Ranking</span>
                  <div className="flex flex-wrap items-center gap-2">
                    <RankingBadge priority={fit?.priority} band={fit?.band} />
                    {fit?.priority && <span className="tabular text-xs text-slate-600">{fit.fit_score}/100</span>}
                  </div>
                </td>
                {showDetails && <td className="col-span-2 md:px-4 md:py-3"><RankingDetails fit={fit} review={readiness[lead.id]} /></td>}
              </tr>
            );
          })}
        </tbody>
      </table>
    </Card>
  );
}
