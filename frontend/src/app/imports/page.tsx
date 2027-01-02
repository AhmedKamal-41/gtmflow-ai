"use client";
import { importDate } from "@/lib/leadNavigation";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";

import { useAuth } from "@/components/AuthProvider";
import { Button } from "@/components/Button";
import { ErrorMessage } from "@/components/ErrorMessage";
import { LoadingState } from "@/components/LoadingState";
import { PageHeader } from "@/components/PageHeader";
import { StatusBadge } from "@/components/StatusBadge";
import { APIError, getBatches } from "@/lib/api";
import type { LeadBatch, Page } from "@/types/api";

import { ImportForm } from "./ImportForm";

const PAGE_SIZE = 25;

export default function ImportsPage() {
  const role = useAuth().session?.role;
  const guest = role === "guest";
  const operator = role === "operator";
  const [batches, setBatches] = useState<Page<LeadBatch> | null>(null);
  const [listError, setListError] = useState<string | null>(null);
  const [offset, setOffset] = useState(0);
  const [reload, setReload] = useState(0);
  const [resume, setResume] = useState({ id: "", key: 0 });
  const form = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let active = true;
    setListError(null);
    setBatches(null);
    getBatches({ limit: PAGE_SIZE, offset })
      .then((page) => {
        if (!active) return;
        if (!page.items.length && offset) setOffset(Math.max(0, offset - PAGE_SIZE));
        else setBatches(page);
      })
      .catch((e) => {
        if (active) setListError(e instanceof APIError ? (e.detail ?? e.message) : "Could not load imports.");
      });
    return () => { active = false; };
  }, [offset, reload]);

  function refresh() {
    setOffset(0);
    setReload((value) => value + 1);
  }

  function resumeImport(id: string) {
    setResume((prev) => ({ id, key: prev.key + 1 }));
    form.current?.focus();
  }

  return (
    <div className="min-w-0 space-y-6">
      <PageHeader
        title={guest ? "Sample data" : "Imports"}
        description={guest ? "Your demo includes 10 fictional companies and a sample seller profile. Sign in to a personal account to import your own CSV."
          : operator ? "Preview your CSV, check for duplicates and rank leads against your target customers." : "Review previously imported leads."}
        actions={operator && (
          <Link href="/leads/new" className="rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-800 hover:bg-slate-50">
            Add one lead
          </Link>
        )}
      />

      {guest && (
        <div className="flex flex-wrap items-center gap-4 text-sm font-medium">
          <Link href="/leads" className="rounded-lg bg-brand-600 px-4 py-2 text-white hover:bg-brand-700">Explore sample leads</Link>
          <Link href="/seller-profile" className="text-brand-700 hover:underline">View sample seller</Link>
        </div>
      )}
      {operator && (
        <div tabIndex={-1} ref={form}>
          <ImportForm key={resume.key} initialResume={resume.id} onSaved={refresh} />
        </div>
      )}

      <section className="space-y-3">
        <h2 className="text-lg font-semibold text-slate-900">{guest ? "Sample list" : "Past imports"}</h2>
        {listError && <>
          <ErrorMessage>{listError}</ErrorMessage>
          <Button variant="secondary" onClick={() => setReload((n) => n + 1)}>Retry loading imports</Button>
        </>}
        {!batches && !listError && <LoadingState />}
        {batches && !batches.items.length && (
          <p className="rounded-xl border border-dashed border-slate-300 bg-white p-6 text-center text-sm text-slate-600">No imports yet.</p>
        )}
        {batches && batches.items.length > 0 && (
          <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-card">
            <div className="overflow-x-auto">
              <table className="w-full divide-y divide-slate-200 text-sm">
                <thead className="bg-slate-50 text-left text-xs font-semibold uppercase tracking-wide text-slate-500">
                  <tr>
                    <th className="px-3 py-3">Import</th>
                    <th className="px-3 py-3">Status</th>
                    <th className="px-3 py-3 text-right">Leads</th>
                    <th className="hidden px-3 py-3 sm:table-cell">Imported</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {batches.items.map((batch) => {
                    const date = importDate(batch.created_at);
                    return (
                      <tr key={batch.id} className="hover:bg-slate-50">
                        <td className="max-w-xs px-3 py-3">
                          <Link href={`/batches/${batch.id}`} className="break-words font-medium text-slate-900 hover:text-brand-700">
                            {batch.name || "Unnamed import"}
                          </Link>
                          <span className="mt-1 block text-xs text-slate-500 sm:hidden">{date}</span>
                        </td>
                        <td className="px-3 py-3">
                          <StatusBadge status={batch.status} />
                          {operator && ["partial", "uploading"].includes(batch.status) && (
                            <button className="block py-1 font-medium text-brand-700 hover:underline" onClick={() => resumeImport(batch.id)}>Resume</button>
                          )}
                        </td>
                        <td className="tabular px-3 py-3 text-right text-slate-700">{batch.total_leads}</td>
                        <td className="hidden px-3 py-3 text-slate-500 sm:table-cell">{date}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            {batches.total > PAGE_SIZE && (
              <nav aria-label="Past imports" className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 px-3 py-3 text-sm text-slate-700">
                <span>{offset + 1}–{offset + batches.items.length} of {batches.total} imports</span>
                <div className="flex gap-2">
                  <Button variant="secondary" disabled={!offset} onClick={() => setOffset(offset - PAGE_SIZE)}>Previous</Button>
                  <Button variant="secondary" disabled={!batches.has_more} onClick={() => setOffset(offset + PAGE_SIZE)}>Next</Button>
                </div>
              </nav>
            )}
          </div>
        )}
      </section>
    </div>
  );
}
