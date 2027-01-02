import type { IntegrationPush } from "@/types/api";

import { Card } from "./Card";

const STATUS_STYLES: Record<string, string> = {
  success: "bg-emerald-50 text-emerald-700 ring-emerald-600/20",
  mock_success: "bg-brand-50 text-brand-700 ring-brand-600/20",
  failed: "bg-red-50 text-red-700 ring-red-600/20",
  unknown: "bg-amber-50 text-amber-800 ring-amber-600/30",
  pending: "bg-slate-100 text-slate-700 ring-slate-500/20",
};

type Resolution = "confirmed_delivered" | "confirmed_not_delivered";

const FALLBACK = "bg-slate-100 text-slate-600 ring-slate-500/20";

export function PushHistory({
  pushes,
  currentDraftId,
  onResolve,
}: {
  pushes: IntegrationPush[];
  currentDraftId?: string;
  // Phase 11: when given, an unknown-outcome delivery offers the operator's
  // two findings. Nothing is resent from here.
  onResolve?: (pushId: string, resolution: Resolution) => void;
}) {
  return (
    <Card padding="none">
      <ul className="divide-y divide-slate-100">
        {pushes.map((p) => {
          const style = STATUS_STYLES[p.status] ?? FALLBACK;
          return (
            <li key={p.id} className="space-y-2 px-5 py-4">
              <div className="flex flex-wrap items-center justify-between">
                <div className="text-sm font-semibold capitalize text-slate-900">
                  {p.integration_type}
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <span
                    className={`rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${style}`}
                  >
                    {p.status === "unknown" ? "outcome unknown" : p.status === "mock_success" ? "Simulated" : p.status === "success" ? "Delivered" : p.status.replace(/_/g, " ")}
                  </span>
                  {p.delivery_mode && (
                    <span className="text-xs text-slate-500">
                      {p.approved_output_id && p.approved_output_id === currentDraftId ? "Current approval" : "Earlier attempt"}{p.attempt ? ` · attempt ${p.attempt}` : ""}
                    </span>
                  )}
                  <span className="text-xs text-slate-400">
                    {new Date(p.created_at).toLocaleString()}
                  </span>
                </div>
              </div>
              {typeof p.payload.text === "string" && (
                <pre className="overflow-x-auto whitespace-pre-wrap [overflow-wrap:anywhere] rounded-lg border border-slate-200 bg-slate-50 p-3 font-sans text-sm text-slate-700">
                  {p.payload.text}
                </pre>
              )}
              {p.response_text && (
                <details className="break-words text-xs text-slate-600"><summary>Response details</summary>{p.response_text}</details>
              )}
              {p.resolution && (
                <div className="text-xs text-slate-500">
                  Resolved: {p.resolution.replace(/_/g, " ")}
                  {p.resolution_note ? ` (${p.resolution_note})` : ""}
                </div>
              )}
              {p.status === "unknown" && (
                <div
                  aria-label="Unknown delivery outcome"
                  className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900"
                >
                  This message may or may not have reached Slack, so it is not resent
                  automatically. Check the channel, then record what you found.
                  {onResolve && (
                    <div className="mt-2 flex flex-wrap gap-2">
                      <button
                        type="button"
                        className="rounded-md bg-white px-2 py-1 font-medium ring-1 ring-amber-300"
                        onClick={() => onResolve(p.id, "confirmed_delivered")}
                      >
                        It arrived
                      </button>
                      <button
                        type="button"
                        className="rounded-md bg-white px-2 py-1 font-medium ring-1 ring-amber-300"
                        onClick={() => onResolve(p.id, "confirmed_not_delivered")}
                      >
                        It did not arrive
                      </button>
                    </div>
                  )}
                </div>
              )}
            </li>
          );
        })}
      </ul>
    </Card>
  );
}
