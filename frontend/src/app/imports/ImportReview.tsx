import type { CSVMapping, ImportPreview, UploadResponseError } from "@/types/api";

const FIELDS = {
  company_name: "Company name", website: "Website", industry: "Industry", company_size: "Company size",
  contact_name: "Contact name", contact_email: "Contact email", contact_title: "Job title",
  location: "Location", locality: "City", region: "Region", country: "Country",
  source: "Source", status: "Status", notes: "Notes", description: "Description", pain_points: "Pain points",
};

function reportCell(value: string) {
  // Keep user-controlled column names and error details as text in spreadsheets.
  const safe = /^\s*[=+@-]/.test(value) ? "'" + value : value;
  return '"' + safe.replaceAll('"', '""') + '"';
}

function downloadReport(errors: UploadResponseError[]) {
  const lines = errors.map(({ row_number, field, message }) =>
    [row_number, reportCell(field), reportCell(message)].join(","));
  const report = new Blob(["\uFEFFRow,Field,Problem\r\n", lines.join("\r\n")], { type: "text/csv;charset=utf-8" });
  const url = URL.createObjectURL(report);
  const link = document.createElement("a");
  link.href = url;
  link.download = "import-errors.csv";
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function RowErrors({ errors }: { errors: UploadResponseError[] }) {
  if (!errors.length) return null;
  return (
    <div className="space-y-2 rounded-lg bg-amber-50 px-4 py-3 text-sm text-amber-950">
      <p className="font-medium">Check these rows</p>
      <ul className="list-inside list-disc space-y-1 break-words">
        {errors.slice(0, 5).map((err, i) => (
          <li key={i}>Row {err.row_number}, {err.field}: {err.message}</li>
        ))}
      </ul>
      <button type="button" onClick={() => downloadReport(errors)} className="font-semibold underline">
        Download error report
      </button>
      <span className="ml-2 text-xs">CSV · {errors.length} {errors.length === 1 ? "issue" : "issues"}</span>
    </div>
  );
}

type Props = {
  preview: ImportPreview;
  mapping: CSVMapping;
  onMap: (mapping: CSVMapping) => void;
  changed: boolean;
};

export function ImportReview({ preview, mapping, onMap, changed }: Props) {
  const { headers, sample_rows, total_rows, duplicate_rows, invalid_rows, valid_rows } = preview;
  return (
    <section aria-label="Import preview" className="space-y-4 border-t border-slate-200 pt-4 text-sm">
      <div>
        <h2 className="font-semibold text-slate-900">Match your columns</h2>
        <p className="mt-1 text-slate-600">Company name is required. Ignore any columns you don’t want to import.</p>
      </div>
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
        {headers.map((header) => (
          <label key={header} className="min-w-0 rounded-lg border border-slate-200 p-3">
            <span className="block break-all font-semibold text-slate-800">{header}</span>
            <span className="block truncate text-xs leading-6 text-slate-500">
              {sample_rows.find((row) => row[header])?.[header] || "No sample value"}
            </span>
            <select aria-label={`Map ${header}`} className="mt-1 w-full rounded-md border border-slate-300 bg-white p-2 text-base sm:text-sm"
              value={mapping[header] || ""} onChange={(e) => onMap({ ...mapping, [header]: e.target.value })}>
              <option value="">Ignore column</option>
              {Object.entries(FIELDS).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
            </select>
          </label>
        ))}
      </div>
      {sample_rows.length > 0 && (
        <details>
          <summary className="cursor-pointer font-medium text-brand-700">View sample rows ({sample_rows.length})</summary>
          <div tabIndex={0} role="region" aria-label="Sample rows" className="mt-2 overflow-auto rounded-lg border border-slate-200">
            <table className="min-w-full divide-y divide-slate-200 text-left">
              <thead className="bg-slate-50"><tr>{headers.map((h) => <th key={h} scope="col" className="break-words p-2">{h}</th>)}</tr></thead>
              <tbody className="divide-y divide-slate-100">
                {sample_rows.map((row, index) => (
                  <tr key={index}>{headers.map((h) => <td key={h} className="min-w-28 max-w-xs break-words p-2">{row[h]}</td>)}</tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      )}
      {changed ? <p role="status" className="font-medium text-brand-700">Refresh the preview to check your new column choices.</p> : (
        <>
          <div className="grid grid-cols-2 gap-2 rounded-lg bg-slate-50 p-3 sm:grid-cols-4" role="status">
            {[[total_rows, "Total rows"], [valid_rows, "Valid"], [duplicate_rows, "Duplicates"], [invalid_rows, "Rejected"]].map(([value, label]) => (
              <div key={label}><strong className="block text-lg tabular-nums text-slate-900">{value}</strong>{label}</div>
            ))}
          </div>
          {!valid_rows && <p role="alert" className="text-red-700">No valid rows. Check the column mapping or correct the CSV before importing.</p>}
          <RowErrors errors={preview.errors} />
        </>
      )}
    </section>
  );
}
