import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { getActivity, getDueReminders, logActivity, type Activity } from "@/lib/activity";

import { DueReminders } from "./DueReminders";
import { LeadsActivity } from "./LeadsActivity";

const state = vi.hoisted(() => ({ role: "operator" }));
vi.mock("./AuthProvider", () => ({ useAuth: () => ({ session: { role: state.role } }) }));
vi.mock("@/lib/activity", async (original) => ({
  ...await original<typeof import("@/lib/activity")>(),
  getActivity: vi.fn(), getDueReminders: vi.fn(), logActivity: vi.fn(),
}));

const empty: Activity = { lead_id: "l1", blocked: false, contacted_at: null, replied_at: null,
  converted_at: null, reminder_at: null, history: [] };
const when = "2098-06-01T12:00";
const due = new Date(when).toISOString();
const click = async (name: string) => act(async () => fireEvent.click(screen.getByRole("button", { name })));

beforeEach(() => {
  vi.resetAllMocks();
  state.role = "operator";
  vi.mocked(getActivity).mockResolvedValue(empty);
});

describe("lead activity", () => {
  it("records manual milestones independently of reminders", async () => {
    vi.mocked(logActivity).mockResolvedValue({ ...empty, contacted_at: due,
      history: [{ action: "contacted", created_at: due, due_at: null }] });
    render(<LeadsActivity leadId="l1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Mark contacted" }));
    expect(await screen.findByText("Recent activity")).toBeInTheDocument();
    expect(logActivity).toHaveBeenCalledWith("l1", "contacted", undefined);
    expect(screen.queryByText("Mark contacted")).not.toBeInTheDocument();
    expect(screen.getByText("Mark replied")).toBeEnabled();
    expect(screen.getByText("Mark converted")).toBeEnabled();
  });

  it("validates local date and time, saves UTC and clears reminders", async () => {
    vi.mocked(logActivity).mockResolvedValueOnce({ ...empty, reminder_at: due }).mockResolvedValueOnce(empty);
    render(<LeadsActivity leadId="l1" />);
    fireEvent.click(await screen.findByText("Set reminder"));
    const input = screen.getByLabelText("Reminder date and time");
    fireEvent.change(input, { target: { value: "2020-01-01T12:00" } });
    await click("Save reminder");
    expect(screen.getByRole("alert")).toHaveTextContent("future");
    expect(logActivity).not.toHaveBeenCalled();
    fireEvent.change(input, { target: { value: when } });
    await click("Save reminder");
    expect(logActivity).toHaveBeenCalledWith("l1", "set_reminder", due);
    expect(screen.getByText("Reschedule reminder")).toBeInTheDocument();
    await click("Clear reminder");
    expect(logActivity).toHaveBeenLastCalledWith("l1", "clear_reminder", undefined);
    expect(screen.getByText("Set reminder")).toBeInTheDocument();
  });

  it("keeps hold and viewer restrictions visible", async () => {
    const view = render(<LeadsActivity leadId="l1" blocked />);
    expect(await screen.findByText("Mark contacted")).toBeDisabled();
    expect(screen.queryByText("Set reminder")).not.toBeInTheDocument();
    state.role = "viewer";
    view.rerender(<LeadsActivity leadId="l1" />);
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("links overdue reminders on Today to the matching lead and retries a failed request", async () => {
    vi.mocked(getDueReminders).mockRejectedValueOnce(new Error("offline")).mockResolvedValueOnce({
      items: [{ lead_id: "l1", company_name: "Example Co", contact_name: "Sam", due_at: "2020-01-01T12:00:00Z" }],
      limit: 5, offset: 0, total: 1, has_more: false,
    });
    render(<DueReminders />);
    fireEvent.click(await screen.findByText("Retry reminders"));
    expect(await screen.findByRole("link", { name: "Example Co · Sam" })).toHaveAttribute("href", "/leads/l1");
    expect(screen.getByText(/Overdue ·/)).toBeInTheDocument();
  });
});
