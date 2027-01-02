"use client";

import { useEffect, useRef, useState } from "react";

import { APIError } from "@/lib/api";
import { getActivity, localTime, logActivity, type Action, type Activity, type Outcome } from "@/lib/activity";

import { useAuth } from "./AuthProvider";
import { Button } from "./Button";
import { Card } from "./Card";

const outcomes: Outcome[] = ["contacted", "replied", "converted"];
const labels: Record<Action, string> = {
  contacted: "Contacted", replied: "Replied", converted: "Converted",
  set_reminder: "Reminder set", clear_reminder: "Reminder cleared",
};

function localInput(value: string) {
  const date = new Date(value);
  return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

export function LeadsActivity({ leadId, blocked = false }: { leadId: string; blocked?: boolean }) {
  const { session } = useAuth();
  const [data, setData] = useState<Activity | null>(null);
  const [editing, setEditing] = useState(false);
  const [time, setTime] = useState("");
  const [busy, setBusy] = useState<Action | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reload, setReload] = useState(0);
  const generation = useRef(0);
  const readOnly = session?.role === "viewer";
  const hold = blocked || data?.blocked;

  useEffect(() => {
    const current = ++generation.current;
    setData(null);
    setEditing(false);
    setBusy(null);
    setError(null);
    getActivity(leadId)
      .then((value) => { if (generation.current === current) setData(value); })
      .catch(() => { if (generation.current === current) setError("Couldn’t load activity."); });
    return () => { generation.current += 1; };
  }, [leadId, reload]);

  async function record(action: Action) {
    if (busy || readOnly) return;
    const current = generation.current;
    const due = action === "set_reminder" ? new Date(time) : null;
    if (due && (!Number.isFinite(due.getTime()) || due.getTime() <= Date.now() || localInput(due.toISOString()) !== time)) {
      setError("Choose a valid future date and time in your local time zone.");
      return;
    }
    setBusy(action);
    setError(null);
    try {
      const value = await logActivity(leadId, action, due?.toISOString());
      if (generation.current !== current) return;
      setData(value);
      setEditing(false);
    } catch (e) {
      if (generation.current === current) setError(e instanceof APIError && e.detail || "Couldn’t save this activity. Try again.");
    } finally {
      if (generation.current === current) setBusy(null);
    }
  }

  return (
    <Card title="Contact and follow-up" subtitle={session?.role === "guest"
      ? "Practice logging outcomes in this temporary demo. Nothing is sent."
      : "Record what happened outside GTMFlow. Copying a draft or using Slack never marks a lead contacted."}>
      {error && <div className="mb-3 flex flex-wrap items-center gap-2 text-sm text-red-700">
        <p role={data ? "alert" : undefined}>{error}</p>
        {!data && <Button size="sm" variant="secondary" onClick={() => setReload((n) => n + 1)}>Retry activity</Button>}
      </div>}
      {!data && !error && <p className="text-sm text-slate-500">Loading activity…</p>}
      {data?.lead_id === leadId && <div className="space-y-4 text-sm text-slate-700">
        <div className="flex flex-wrap items-center gap-3" aria-live="polite">
          {outcomes.map((action) => {
            const recorded = data[`${action}_at` as const];
            return recorded ? (
              <span key={action} className="rounded-lg bg-emerald-50 px-3 py-2 text-emerald-900">
                {labels[action]} · <time dateTime={recorded}>{localTime(recorded)}</time>
              </span>
            ) : !readOnly && (
              <Button key={action} size="sm" variant="secondary" disabled={!!busy || !!hold && action === "contacted"}
                loading={busy === action} onClick={() => void record(action)}>Mark {action}</Button>
            );
          })}
        </div>
        {hold && <p className="text-amber-900">This lead is on a contact hold. Follow-up reminders are paused.</p>}
        <div className="space-y-3 border-t border-slate-100 pt-3">
          {data.reminder_at && <p aria-live="polite" className="font-medium">
            Reminder · <time dateTime={data.reminder_at}>{localTime(data.reminder_at)}</time>
          </p>}
          {!readOnly && (editing && !hold ? (
            <form className="flex flex-wrap items-end gap-3" onSubmit={(event) => { event.preventDefault(); void record("set_reminder"); }}>
              <label className="min-w-0 max-w-full font-medium">Reminder date and time
                <input type="datetime-local" className="mt-1 block min-w-0 max-w-full rounded-lg border border-slate-300 p-2 text-base"
                  required disabled={!!busy} value={time} onChange={(event) => setTime(event.target.value)} />
              </label>
              <Button type="submit" disabled={!!busy || !time} loading={busy === "set_reminder"}>Save reminder</Button>
              <Button variant="ghost" disabled={!!busy} onClick={() => { setEditing(false); setError(null); }}>Cancel</Button>
              <p className="w-full text-xs text-slate-600">Local time · {Intl.DateTimeFormat().resolvedOptions().timeZone}. This reminder appears on Today. No email or notification is sent.</p>
            </form>
          ) : (
            <div className="flex flex-wrap gap-2">
              {!hold && <Button size="sm" variant="secondary" disabled={!!busy} onClick={() => {
                setEditing(true);
                setTime(data.reminder_at ? localInput(data.reminder_at) : "");
              }}>{data.reminder_at ? "Reschedule reminder" : "Set reminder"}</Button>}
              {data.reminder_at && <Button size="sm" variant="ghost" disabled={!!busy} onClick={() => void record("clear_reminder")}>Clear reminder</Button>}
            </div>
          ))}
        </div>
        {data.history.length > 0 && (
          <details>
            <summary className="cursor-pointer font-medium text-brand-700">Recent activity</summary>
            <ol className="mt-2 divide-y divide-slate-100">
              {data.history.map((entry, i) => (
                <li className="py-2" key={i}>
                  {labels[entry.action]}{entry.due_at && ` for ${localTime(entry.due_at)}`} · <time dateTime={entry.created_at}>{localTime(entry.created_at)}</time>
                </li>
              ))}
            </ol>
          </details>
        )}
      </div>}
    </Card>
  );
}
