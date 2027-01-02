"use client";

import { useState } from "react";
import { Button } from "@/components/Button";
import type { AIOutput } from "@/types/api";

export function DraftActions({ output, company }: { output: AIOutput; company: string }) {
  const [notice, setNotice] = useState("");
  const [manual, setManual] = useState("");
  const { subject, email_body } = output.content as Record<string, unknown>;
  if (typeof subject !== "string" || typeof email_body !== "string") return null;

  async function copy(field: string, value: string) {
    try {
      await navigator.clipboard.writeText(value);
      setManual("");
      setNotice(field + " copied. No message was sent.");
    } catch {
      setManual(value);
      setNotice("Clipboard access is unavailable. Select and copy the text below.");
    }
  }
  const text = "Subject: " + subject + "\n\n" + email_body + "\n";
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <Button onClick={() => void copy("Subject", subject)}>Copy subject</Button>
        <Button variant="secondary" onClick={() => void copy("Body", email_body)}>Copy body</Button>
        <a className="rounded-lg border bg-white px-3 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-50"
           download={(company.replace(/[^a-zA-Z0-9_-]+/g, "-").slice(0, 80) || "outreach") + "-draft.txt"}
           href={"data:text/plain;charset=utf-8," + encodeURIComponent(text)}>Export draft</a>
      </div>
      {notice && <p role="status" className="text-sm text-slate-700">{notice}</p>}
      {manual && <textarea aria-label="Text to copy" className="w-full rounded-lg border p-3" rows={5} readOnly
        value={manual} onFocus={e => e.target.select()} />}
    </div>
  );
}
