import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { JobsPanel } from "./JobsPanel";

/** Phase 10: queueing background jobs and following their progress. Only
 * @/lib/api is faked. */

const fake = vi.hoisted(() => ({ pages: [] as unknown[][], created: [] as unknown[], hold: null as null | ((v: unknown) => void) }));

function job(overrides: Record<string, unknown> = {}) {
  return {
    id: "job-1", job_type: "fit_score", batch_id: "batch-1", params: {}, status: "running", attempts: 1,
    max_attempts: 3, max_item_attempts: 3, total_items: 4, counts: { pending: 2, succeeded: 2 },
    result: null, last_error: null, cancel_requested: false, lease_expires_at: null, heartbeat_at: null,
    created_at: "2026-09-26T00:00:00Z", started_at: null, finished_at: null, deduplicated: false,
    done_items: 2, progress_pct: 50, ...overrides,
  };
}

vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  const page = (items: unknown[]) => ({ items, total: items.length, limit: 10, offset: 0, has_more: false });
  return {
    ...actual,
    getDraftEligibility: vi.fn(() => Promise.resolve({ total: 4, eligible_count: 1, existing_drafts: 2,
      blocked: 1, incomplete: false })),
    listBatchJobs: vi.fn((batchId: string) => {
      if (fake.hold && batchId === "slow") return new Promise((resolve) => { fake.hold = resolve; });
      return Promise.resolve(page(fake.pages.length > 1 ? fake.pages.shift()! : fake.pages[0] ?? []));
    }),
    createBatchJob: vi.fn((_b: string, type: string) => Promise.resolve(fake.created.shift() ?? job({ job_type: type }))),
    cancelJob: vi.fn(() => Promise.resolve(job({ cancel_requested: true }))),
  };
});

const api = await import("@/lib/api");

beforeEach(() => {
  vi.clearAllMocks();
  fake.pages = [[]];
  fake.created = [];
  fake.hold = null;
});
afterEach(() => vi.useRealTimers());

describe("JobsPanel", () => {
  it("queues a job and reports a deduplicated request honestly", async () => {
    fake.created = [job({ status: "queued" }), job({ deduplicated: true })];
    render(<JobsPanel batchId="batch-1" />);
    await screen.findByText("No jobs for this import yet.");
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Rank all leads" })));
    expect(api.createBatchJob).toHaveBeenLastCalledWith("batch-1", "fit_score");
    expect(screen.getByRole("status")).toHaveTextContent("Rank all leads queued.");
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Rank all leads" })));
    expect(screen.getByRole("status")).toHaveTextContent("already queued or running");
  });

  it("shows eligibility and requires confirmation before regenerating only existing drafts", async () => {
    render(<JobsPanel batchId="batch-1" />);
    expect(await screen.findByText("1 eligible for new drafts · 2 existing drafts · 1 blocked")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Regenerate existing drafts (2)" }));
    expect(screen.getByText(/fresh review and approval/)).toBeInTheDocument();
    expect(api.createBatchJob).not.toHaveBeenCalled();
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Confirm regeneration" })));
    expect(api.createBatchJob).toHaveBeenCalledWith("batch-1", "generate_outreach", { regenerate: true });
  });

  it("blocks an empty drafting queue and allows retry of a failed eligibility check", async () => {
    vi.mocked(api.getDraftEligibility).mockRejectedValueOnce(new Error("offline"))
      .mockResolvedValueOnce({ total: 3, eligible_count: 0, existing_drafts: 3, blocked: 0, incomplete: false });
    render(<JobsPanel batchId="batch-1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Retry eligibility check" }));
    await screen.findByText(/0 eligible for new drafts/);
    expect(screen.getByRole("button", { name: "Generate outreach drafts" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Regenerate existing drafts (3)" })).toBeEnabled();
  });

  it("polls while a job is active and stops once it finishes", async () => {
    vi.useFakeTimers();
    fake.pages = [
      [job()],
      [job({ counts: { pending: 0, succeeded: 3, blocked: 1 }, done_items: 4, progress_pct: 100 })],
      [job({ status: "completed", counts: { pending: 0, succeeded: 3, blocked: 1 }, done_items: 4, progress_pct: 100 })],
    ];
    const onComplete = vi.fn();
    render(<JobsPanel batchId="batch-1" pollMs={1000} onComplete={onComplete} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "50");
    await act(async () => { await vi.advanceTimersByTimeAsync(1000); });
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "100");
    await act(async () => { await vi.advanceTimersByTimeAsync(1000); });
    expect(screen.getByLabelText("Job Rank all leads")).toHaveTextContent("completed · 4/4");
    expect(screen.getByLabelText("Job Rank all leads")).toHaveTextContent("3 succeeded · 0 skipped · 1 blocked · 0 failed");
    expect(onComplete).toHaveBeenCalledOnce();
    const calls = vi.mocked(api.listBatchJobs).mock.calls.length;
    await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
    expect(vi.mocked(api.listBatchJobs).mock.calls.length).toBe(calls); // no polling when idle
  });

  it("cancels an active job", async () => {
    fake.pages = [[job()]];
    render(<JobsPanel batchId="batch-1" />);
    const cancel = await screen.findByRole("button", { name: "Cancel" });
    await act(async () => fireEvent.click(cancel));
    expect(api.cancelJob).toHaveBeenCalledWith("job-1");
    expect(screen.getByRole("status")).toHaveTextContent("Cancellation requested.");
  });

  it("offers no bulk Slack job and pauses work on incomplete imports", async () => {
    render(<JobsPanel batchId="batch-1" batchIncomplete />);
    expect(await screen.findByRole("button", { name: "Generate summaries" })).toBeDisabled();
    expect(screen.queryByRole("button", { name: /Push approved Hot leads/ })).not.toBeInTheDocument();
  });

  it("ignores a late response for a batch it no longer shows", async () => {
    fake.hold = () => undefined;
    const { rerender } = render(<JobsPanel batchId="slow" />);
    fake.pages = [[job({ job_type: "generate_summary", batch_id: "batch-2" })]];
    rerender(<JobsPanel batchId="batch-2" />);
    await screen.findByLabelText("Job Generate summaries");
    await act(async () => { fake.hold?.({ items: [job({ job_type: "push_hot" })], total: 1, limit: 10, offset: 0, has_more: false }); });
    expect(screen.queryByLabelText("Job Previous Slack handoff")).not.toBeInTheDocument();
    expect(screen.getByLabelText("Job Generate summaries")).toBeInTheDocument();
  });
});
