"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState, type FormEvent } from "react";

import { useAuth } from "@/components/AuthProvider";
import { Button } from "@/components/Button";
import { Card } from "@/components/Card";
import { ErrorMessage } from "@/components/ErrorMessage";
import { PageHeader } from "@/components/PageHeader";
import { StatusBadge } from "@/components/StatusBadge";
import { APIError, archiveContact, deleteContact, getLead, saveContact, type ContactFields } from "@/lib/api";
import type { Lead } from "@/types/api";

const FIELDS = [
  ["company_name", "Company name", 255], ["website", "Website", 255],
  ["industry", "Industry", 128], ["company_size", "Company size", 64],
  ["location", "Location", 255], ["source", "Source", 64],
  ["contact_name", "Contact name", 255], ["contact_title", "Job title", 255],
  ["contact_email", "Contact email", 255], ["notes", "Notes", 2000], ["pain_points", "Customer needs", 2000],
] as const;
const BLOCKED = ["unsubscribed", "do_not_contact", "disqualified", "needs_review"];
const input = "mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-brand-500 focus:ring-2 focus:ring-brand-500/30";

function explain(e: unknown) {
  if (e instanceof APIError && e.detail && !e.detail.startsWith("[")) return e.detail;
  if (e instanceof APIError && e.status === 422) return "Check the company name and email address, then try again.";
  return "We couldn't complete that action. Check your connection and try again.";
}

export function LeadEditor({ id }: { id?: string }) {
  const { session } = useAuth();
  const router = useRouter();
  const [row, setRow] = useState<Lead | null>(null);
  const [error, setError] = useState("");
  const [reload, setReload] = useState(0);
  const [busy, setBusy] = useState(false);
  const [action, setAction] = useState<"archive" | "delete" | null>(null);
  const confirm = useRef<HTMLDivElement>(null);
  const operator = session?.role === "operator";
  const back = id ? "/leads/" + id : "/leads";

  useEffect(() => {
    if (!id || !operator) return;
    let active = true;
    setError("");
    getLead(id).then(lead => { if (active) setRow(lead); })
      .catch(e => { if (active) setError(explain(e)); });
    return () => { active = false; };
  }, [id, operator, reload]);
  useEffect(() => { if (action) confirm.current?.focus(); }, [action]);

  if (!operator) return <Card title="Personal workspace required">
    <p className="text-sm">Use a private account to add or edit companies. <Link href="/leads" className="underline">Back to leads</Link></p>
  </Card>;
  if (id && !row) return error ? <div className="space-y-3"><ErrorMessage>{error}</ErrorMessage>
    <Button onClick={() => setReload(n => n + 1)}>Retry</Button> <Link href="/leads">All leads</Link></div>
    : <div role="status">Loading contact…</div>;

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || action) return;
    const data = new FormData(event.currentTarget);
    const fields: ContactFields = { company_name: String(data.get("company_name") ?? "").trim() };
    if (!fields.company_name) { setError("Enter a company name."); return; }
    for (const [key] of FIELDS) {
      if (key !== "company_name") fields[key] = String(data.get(key) ?? "").trim() || null;
    }
    const status = data.get("status");
    if (status) fields.status = String(status);
    setError(""); setBusy(true);
    try {
      const saved = await saveContact(fields, id);
      router.replace("/leads/" + saved.id);
    } catch (e) { setBusy(false); setError(explain(e)); }
  }

  async function remove() {
    if (!id || busy || !action) return;
    setBusy(true); setError("");
    try {
      if (action === "archive") await archiveContact(id);
      else await deleteContact(id);
      router.replace("/leads");
    } catch (e) { setError(explain(e)); setBusy(false); }
  }

  return <div className="mx-auto max-w-3xl space-y-5">
    <PageHeader title={row ? "Edit lead" : "Add one lead"} back={{ href: back, label: row ? row.company_name : "All leads" }}
      description={row ? "Changing contact details can affect the ranking and require a new draft review."
        : "Start with the company name. Add contact details to make the ranking and email more useful."} />
    <Card>
      <form onSubmit={save}>
        <fieldset disabled={busy || !!action} className="grid min-w-0 gap-4 sm:grid-cols-2">
          {FIELDS.map(([key, label, maxLength]) => {
            const extra = key === "notes" || key === "pain_points";
            const value = extra ? row?.cleaned_data?.[key] : row?.[key];
            const options = { name: key, maxLength, className: input, defaultValue: String(value ?? "") };
            return <label key={key} className="block min-w-0 text-sm font-medium text-slate-800">
              {label}{key === "company_name" && <span aria-hidden="true"> *</span>}
              {extra ? <textarea {...options} rows={3} /> :
                <input {...options} type={key === "contact_email" ? "email" : "text"} required={key === "company_name"} />}
            </label>;
          })}
          {row && BLOCKED.includes(row.status) ? (
            <p className="text-sm text-amber-900"><StatusBadge status={row.status} /> Outreach stays blocked after edits.</p>
          ) : <label className="text-sm font-medium text-slate-800">Contact preference
            <select name="status" className={input} defaultValue="">
              <option value="">{row ? "Keep existing preference" : "No opt-out recorded"}</option>
              <option value="do_not_contact">Do not contact</option>
              <option value="unsubscribed">Unsubscribed</option>
              <option value="needs_review">Hold for review</option>
            </select>
          </label>}
          <p className="self-center text-xs leading-relaxed text-slate-600">An opt-out blocks outreach to this contact, including on future imports.</p>
        </fieldset>
        {error && !action && <div className="mt-4"><ErrorMessage>{error}</ErrorMessage></div>}
        <div className="mt-6 flex flex-wrap items-center gap-4 border-t pt-4">
          <Button type="submit" loading={busy && !action} disabled={!!action}>{id ? "Save changes" : "Save lead"}</Button>
          <Link href={back} className="text-sm font-medium text-slate-700 hover:underline">Cancel</Link>
        </div>
      </form>
    </Card>
    {row && <Card title="Remove from active leads">
      {!action ? <div className="flex flex-wrap gap-3">
        <Button variant="secondary" disabled={busy} onClick={() => { setError(""); setAction("archive"); }}>Archive lead</Button>
        <Button variant="ghost" disabled={busy} onClick={() => { setError(""); setAction("delete"); }}>Delete lead</Button>
      </div> : <div ref={confirm} tabIndex={-1} role="group" aria-label="Confirm removal" className="space-y-3 rounded-lg bg-amber-50 p-4 text-sm">
        <p><strong>{action === "delete" ? "Delete" : "Archive"} {row.company_name}?</strong>{" "}
          {action === "delete" ? "This removes the lead from your workspace and cannot be undone here." : "This hides the lead from active lists and stops future work."}
          {" "}Opt-outs and historical activity remain on record.</p>
        {error && <ErrorMessage>{error}</ErrorMessage>}
        <div className="flex flex-wrap gap-3">
          <Button variant="danger" loading={busy} onClick={() => void remove()}>{action === "delete" ? "Confirm deletion" : "Confirm archive"}</Button>
          <Button variant="secondary" disabled={busy} onClick={() => { setAction(null); setError(""); }}>Keep lead</Button>
        </div>
      </div>}
    </Card>}
  </div>;
}
