import Link from "next/link";
import { type FormEvent, useEffect, useRef, useState } from "react";

import { Button } from "@/components/Button";
import { Card } from "@/components/Card";
import { ErrorMessage } from "@/components/ErrorMessage";
import { Icon } from "@/components/Icon";
import { APIError, previewBatch, recalculateRankings, scoreBatchFit, uploadBatch } from "@/lib/api";
import { SAMPLE_CSV_URL } from "@/lib/sampleData";
import type { CSVMapping, DuplicatePolicy, ImportPreview, UploadResponse } from "@/types/api";

import { ImportReview, RowErrors } from "./ImportReview";

const INPUT = "mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-base sm:text-sm";
const IMPORT_ID = /^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/i;
type Saved = { upload: UploadResponse; rank: string; retry: boolean; setup?: boolean };

function explain(error: unknown, fallback: string) {
  return error instanceof APIError && error.status !== 0 ? error.detail || error.message : fallback;
}

export function ImportForm({ initialResume, onSaved }: { initialResume: string; onSaved: () => void }) {
  const [paste, setPaste] = useState(false);
  const [text, setText] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [name, setName] = useState("");
  const [resuming, setResuming] = useState(Boolean(initialResume));
  const [resumeId, setResumeId] = useState(initialResume);
  const [preview, setPreview] = useState<ImportPreview | null>(null);
  const [mapping, setMapping] = useState<CSVMapping>({});
  const [policy, setPolicy] = useState<DuplicatePolicy>("skip");
  const [busy, setBusy] = useState<"preview" | "upload" | "rank" | null>(null);
  const [saved, setSaved] = useState<Saved | null>(null);
  const [error, setError] = useState<string | null>(null);
  const review = useRef<HTMLDivElement>(null);
  const result = useRef<HTMLDivElement>(null);
  const completed = Boolean(saved);
  useEffect(() => {
    if (completed) result.current?.focus();
    else if (preview) review.current?.focus();
  }, [completed, preview]);

  const changed = preview?.headers.some((header) => mapping[header] !== preview.mapping[header]) ?? false;
  const targets = Object.values(mapping).filter(Boolean);
  const conflict = preview && !targets.includes("company_name") ? "Map one column to Company name."
    : new Set(targets).size !== targets.length ? "Choose each field only once. Ignore duplicate columns." : null;
  const ready = preview !== null && !changed;
  const resume = resuming ? resumeId.trim() : undefined;

  function changeSource() {
    setPreview(null);
    setMapping({});
    setError(null);
    setPolicy("skip");
  }

  async function rank(upload: UploadResponse) {
    setBusy("rank");
    setSaved({ upload, rank: "Ranking leads…", retry: false });
    try {
      // Merged contacts retain their original import, so a single-batch score would miss them.
      const workspace = upload.merged_rows > 0;
      const run = workspace ? await recalculateRankings() : await scoreBatchFit(upload.batch_id);
      const count = run.newly_scored + run.skipped_unchanged;
      const scope = workspace ? "across your workspace" : "in this import";
      const rank = `${count} ranked ${scope}.${run.failed ? ` ${run.failed} failed to rank.` : ""}`;
      setSaved({ upload, rank, retry: run.failed > 0 || count === 0 });
    } catch (e) {
      const rank = explain(e, "Ranking was interrupted. Try again without uploading the CSV again.");
      setSaved({ upload, rank: `Ranking incomplete. ${rank}`, retry: true, setup: e instanceof APIError && e.status === 409 });
    } finally {
      setBusy(null);
    }
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy || conflict) return;
    const source = paste ? new File([text], "pasted-leads.csv", { type: "text/csv" }) : file;
    if (!source || !source.size) return setError("Choose a CSV file or paste your rows first.");
    setError(null);
    if (!preview || changed) {
      setBusy("preview");
      try {
        const checked = await previewBatch(source, preview ? mapping : undefined);
        setPreview(checked);
        setMapping(checked.mapping);
      } catch (e) {
        setError(explain(e, "We couldn’t check this CSV. Check your connection and try again."));
      } finally {
        setBusy(null);
      }
      return;
    }
    if (!preview.valid_rows) return;
    if (resuming && !IMPORT_ID.test(resumeId.trim())) return setError("Enter the full import ID from the interrupted upload.");
    setBusy("upload");
    try {
      const upload = await uploadBatch(source, name.trim() || undefined, {
        mapping, duplicatePolicy: policy, resumeBatchId: resume,
      });
      onSaved();
      if (upload.inserted_rows + upload.merged_rows === 0) {
        setError(`No leads were added or merged. ${upload.skipped_rows} skipped · ${upload.invalid_rows} rejected · 0 ranked. Check the CSV or duplicate choices.`);
        setBusy(null);
        return;
      }
      // Previews contain every row error. The upload response only includes examples.
      const errors = preview.errors.length > upload.errors.length && preview.invalid_rows === upload.invalid_rows
        ? preview.errors : upload.errors;
      setFile(null);
      setName("");
      setText("");
      setResuming(false);
      setResumeId("");
      changeSource();
      await rank({ ...upload, errors });
    } catch (e) {
      const message = explain(e, "We couldn’t confirm this upload. Check Past imports before trying again.");
      const partial = message.match(/resume_batch_id=([a-f0-9-]{36})/i)?.[1];
      if (partial) {
        setResumeId(partial);
        setResuming(true);
        setError("The import stopped after saving some rows. Resume with the same CSV and column choices to avoid duplicates.");
      } else {
        setError(message);
      }
      onSaved();
      setBusy(null);
    }
  }

  if (saved) {
    const { upload, rank: note, retry, setup } = saved;
    return (
      <Card title="Import summary" icon="file">
        <div className="space-y-4 text-sm">
          <div role="status" className="space-y-2" ref={result} tabIndex={-1}>
            <p className="text-lg font-semibold text-slate-900">
              {upload.inserted_rows + upload.merged_rows} saved out of {upload.total_rows} rows
            </p>
            <p>{upload.inserted_rows} added · {upload.merged_rows} merged · {upload.skipped_rows} skipped · {upload.invalid_rows} rejected</p>
            <p className={retry ? "text-amber-900" : "text-slate-700"}>{note}</p>
          </div>
          {retry && (
            <div className="flex flex-wrap items-center gap-3">
              <Button onClick={() => void rank(upload)} icon="refresh">Retry ranking</Button>
              {setup && <Link href="/seller-profile" className="font-medium text-brand-700 underline">Set up target customers</Link>}
            </div>
          )}
          <RowErrors errors={upload.errors} />
          <div className="flex flex-wrap items-center gap-4">
            <Link href="/leads" className="font-semibold text-brand-700 hover:underline">Go to leads →</Link>
            {upload.inserted_rows > 0 && <Link href={`/batches/${upload.batch_id}`} className="text-slate-700 hover:underline">Open this import</Link>}
            <Button variant="secondary" disabled={!!busy} onClick={() => setSaved(null)}>Import another CSV</Button>
          </div>
        </div>
      </Card>
    );
  }

  return (
    <Card title="Import a lead list" icon="upload" actions={
      <a href={SAMPLE_CSV_URL} download className="text-sm font-medium text-brand-700 hover:underline">Download the CSV template</a>
    }>
      <form onSubmit={submit} aria-label="Import a lead list" className="space-y-4">
        <fieldset disabled={!!busy} className="min-w-0 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="inline-flex gap-1 rounded-lg bg-slate-100 p-1">
              {["Upload CSV", "Paste CSV"].map((label, i) => (
                <button key={label} type="button" aria-pressed={paste === Boolean(i)}
                  className="rounded-md px-3 py-2 text-sm font-medium text-slate-600 aria-pressed:bg-white aria-pressed:text-slate-900 aria-pressed:shadow-sm"
                  onClick={() => { if (paste !== Boolean(i)) { setPaste(Boolean(i)); changeSource(); setFile(null); } }}>
                  {label}
                </button>
              ))}
            </div>
            <button type="button" className="text-sm font-medium text-brand-700 hover:underline" aria-expanded={resuming}
              onClick={() => { setResuming(!resuming); setError(null); }}>
              {resuming ? "Start a new import" : "Resume an import"}
            </button>
          </div>
          {resuming && (
            <div className="rounded-lg bg-amber-50 p-3 text-sm text-amber-950">
              <p>Use the original CSV, column choices and duplicate settings for this interrupted import.</p>
              <p className="mt-1 text-xs">Imports started before duplicate handling was available keep their original behavior. Leave the automatic mapping unchanged for those files.</p>
              <label className="mt-2 block font-medium">Import ID
                <input className={INPUT} value={resumeId} onChange={(e) => setResumeId(e.target.value)} required />
              </label>
            </div>
          )}
          {paste ? (
            <label className="block text-sm font-medium text-slate-700">CSV text
              <textarea rows={5} className={`${INPUT} font-mono`} spellCheck={false} value={text}
                placeholder={"company_name,industry,contact_name\nExample Co,Software,Alex"}
                onChange={(e) => { setText(e.target.value); changeSource(); }} />
            </label>
          ) : (
            <label className="flex cursor-pointer flex-col items-center gap-2 rounded-xl border-2 border-dashed border-slate-300 bg-slate-50 px-4 py-6 text-center hover:border-brand-400 focus-within:ring-2 focus-within:ring-brand-500">
              <Icon name="file" className="h-6 w-6 text-brand-600" />
              <span className="break-all text-sm font-medium text-slate-900">{file?.name ?? "Choose a CSV file"}</span>
              <span className="text-xs text-slate-600">Include a header row and a company name column. Up to 50,000 rows and 20 MB.</span>
              <input type="file" accept=".csv,text/csv" className="sr-only" aria-label="CSV file"
                onChange={(e) => { setFile(e.target.files?.[0] ?? null); changeSource(); }} />
            </label>
          )}
          {!resuming && (
            <label className="block text-sm font-medium text-slate-700">Name this import (optional)
              <input className={INPUT} placeholder="Q4 target accounts" value={name} onChange={(e) => setName(e.target.value)} maxLength={255} />
            </label>
          )}
          {preview && (
            <div ref={review} tabIndex={-1}>
              <ImportReview preview={preview} mapping={mapping} changed={changed}
                onMap={(value) => { setMapping(value); setError(null); }} />
            </div>
          )}
          {ready && preview.valid_rows > 0 && (
            <fieldset className="space-y-2 text-sm text-slate-700">
              <legend className="font-semibold text-slate-900">Duplicate handling</legend>
              <p>Matches use contact email or company and contact details. Opt-outs always apply.</p>
              <div className="flex flex-wrap gap-x-6 gap-y-2">
                {(["skip", "merge"] as const).map((choice) => (
                  <label key={choice} className="flex cursor-pointer items-center gap-2 py-1 font-medium">
                    <input type="radio" name="duplicates" checked={policy === choice} value={choice}
                      onChange={() => { setPolicy(choice); setError(null); }} />
                    {choice === "skip" ? "Skip duplicates" : "Merge duplicates"}
                  </label>
                ))}
              </div>
              {policy === "merge" && <p>Fill empty fields on matching leads. Existing details stay in their original imports. Ranking refreshes across your workspace.</p>}
              {!resuming && policy === "skip" && preview.valid_rows === preview.duplicate_rows && (
                <p className="text-amber-900">All valid rows are duplicates. Skipping them adds no leads.</p>
              )}
            </fieldset>
          )}
        </fieldset>
        {(conflict || error) && <ErrorMessage>{conflict || error}</ErrorMessage>}
        <div className="flex flex-wrap items-center gap-3">
          <Button type="submit" icon="upload" loading={!!busy}
            disabled={!!busy || !!conflict || (paste ? !text.trim() : !file) || (ready && !preview.valid_rows)}>
            {!preview ? "Preview import" : changed ? "Refresh preview" : resuming ? "Resume import" : "Import and rank"}
          </Button>
          <span className="text-xs text-slate-600">{ready ? "Only valid rows can be saved." : "Previewing saves no leads."}</span>
        </div>
      </form>
    </Card>
  );
}
