"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { getDueReminders, localTime, type Reminder } from "@/lib/activity";
import type { Page } from "@/types/api";

import { Button } from "./Button";
import { Card } from "./Card";

export function DueReminders() {
  const [page, setPage] = useState<Page<Reminder> | null>(null);
  const [offset, setOffset] = useState(0);
  const [retry, setRetry] = useState(0);
  const [failed, setFailed] = useState(false);
  const [now, setNow] = useState(Date.now);

  useEffect(() => {
    let active = true;
    async function refresh() {
      try {
        const result = await getDueReminders(offset);
        if (!active) return;
        if (!result.items.length && offset) setOffset(0);
        else setPage(result);
        setNow(Date.now());
        setFailed(false);
      } catch {
        if (active) setFailed(true);
      }
    }
    void refresh();
    const timer = window.setInterval(refresh, 60000);
    return () => { active = false; window.clearInterval(timer); };
  }, [offset, retry]);

  if (!failed && !page?.total) return null;
  return (
    <Card title="Follow-up reminders" subtitle="Overdue and due today, in your local time.">
      {failed && <div className="flex flex-wrap items-center gap-2 text-sm text-amber-900">
        Couldn’t refresh reminders.
        <Button variant="secondary" size="sm" onClick={() => setRetry((n) => n + 1)}>Retry reminders</Button>
      </div>}
      {page && <>
        <ul className="divide-y divide-slate-100 text-sm">
          {page.items.map((row) => (
            <li key={row.lead_id} className="flex flex-wrap items-center justify-between gap-2 py-2">
              <Link href={`/leads/${row.lead_id}`} className="break-words font-semibold text-brand-700 hover:underline">
                {row.company_name}{row.contact_name && ` · ${row.contact_name}`}
              </Link>
              <time dateTime={row.due_at} className="text-slate-700">
                {Date.parse(row.due_at) < now && <span className="font-medium text-amber-900">Overdue · </span>}
                {localTime(row.due_at)}
              </time>
            </li>
          ))}
        </ul>
        {page.total > page.limit && <div className="mt-3 flex flex-wrap items-center gap-3 text-sm">
          {page.offset + 1}–{page.offset + page.items.length} of {page.total}
          <Button variant="secondary" size="sm" disabled={!page.offset} onClick={() => setOffset(page.offset - page.limit)}>Earlier reminders</Button>
          <Button variant="secondary" size="sm" disabled={!page.has_more} onClick={() => setOffset(page.offset + page.limit)}>Later reminders</Button>
        </div>}
      </>}
    </Card>
  );
}
