import { request } from "./api";
import type { Page } from "@/types/api";

export type Outcome = "contacted" | "replied" | "converted";
export type Action = Outcome | "set_reminder" | "clear_reminder";

export type Activity = {
  lead_id: string;
  blocked: boolean;
  contacted_at: string | null;
  replied_at: string | null;
  converted_at: string | null;
  reminder_at: string | null;
  history: { action: Action; created_at: string; due_at: string | null }[];
};

export type Reminder = { lead_id: string; company_name: string; contact_name: string | null; due_at: string };

export async function getActivity(leadId: string) {
  return request<Activity>(`/api/leads/${leadId}/activity`);
}

export async function logActivity(leadId: string, action: Action, dueAt?: string) {
  return request<Activity>(`/api/leads/${leadId}/activity`, {
    method: "POST", body: JSON.stringify({ action, due_at: dueAt }),
  });
}

export async function getDueReminders(offset: number) {
  const end = new Date();
  end.setHours(23, 59, 59, 999);
  const params = new URLSearchParams({ until: end.toISOString(), limit: "5", offset: String(offset) });
  return request<Page<Reminder>>(`/api/reminders/due?${params}`);
}

export function localTime(value: string) {
  return new Date(value).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}
