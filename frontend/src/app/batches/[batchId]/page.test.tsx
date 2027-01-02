import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import BatchDetailPage from "./page";

/**
 * The batch page shows each lead's ranking against the active seller
 * profile, evidence coverage and missing data, current readiness gaps and
 * eligibility reasons -- loaded with ONE bounded request per page per kind
 * of data, never one request per lead. No legacy score is shown.
 */

const { useParamsMock } = vi.hoisted(() => ({ useParamsMock: vi.fn() }));
vi.mock("next/navigation", () => ({ useParams: useParamsMock }));

const fixtures = vi.hoisted(() => {
  const leads = ["a", "b", "c"].map((k) => ({
    id: `lead-${k}`, batch_id: "batch-1", company_name: `Company ${k.toUpperCase()}`,
    website: null, industry: "Real Estate", contact_name: null, contact_email: null,
    contact_title: null, company_size: null, location: null, source: "pdl_import",
    status: k === "c" ? "do_not_contact" : "new", cleaned_data: null,
    created_at: "2026-01-01T00:00:00Z", updated_at: "2026-01-01T00:00:00Z",
    company_identity_id: null, source_snapshot_id: null, import_run_id: null,
    source_record_id: null, source_raw_data: null,
  }));
  const ready = (excluded: boolean, reasons: string[]) => ({
    readiness: {
      outbound_email: {
        status: "not_ready",
        gaps: ["no_seller_profile_configured", "missing_contact_email", "no_outreach_draft"],
        gap_explanations: {},
      },
      internal_slack_handoff: { status: excluded ? "not_ready" : "ready", gaps: [], gap_explanations: {} },
    },
    eligibility: { excluded, reasons, checked_at: "2026-09-22T00:00:00Z" },
  });
  return {
    batch: { status: "uploaded" },
    leads,
    ready,
  };
});

function pageOf<T>(items: T[], total = 3) {
  return { items, total, limit: 50, offset: 0, has_more: false };
}

vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  const { leads, ready } = fixtures;
  return {
    ...actual,
    getBatch: vi.fn((id: string) =>
      Promise.resolve({
        id, name: id === "batch-1" ? "Real cohort" : "Other cohort", source: "pdl", total_leads: 3,
        processed_leads: 3, status: fixtures.batch.status, created_at: "2026-01-01T00:00:00Z",
      }),
    ),
    getLeads: vi.fn(() => Promise.resolve(pageOf(leads))),
    getBatchFitSummary: vi.fn(() =>
      Promise.resolve({
        batch_id: "batch-1", ranking_state: "ready", profile_id: "p", profile_version: "4", targeting_hash: "h",
        total_leads: 3, scored_leads: 2, unscored_leads: 1, outdated_leads: 1,
        score_rows: 5, strong_match: 1, partial_match: 0, weak_match: 0,
        insufficient_evidence: 1, hot: 1, warm: 0, cold: 0, average_fit_score: 60,
      }),
    ),
    getRankingStatus: vi.fn(() => Promise.resolve({ state: "ready", outdated_rankings: 0, never_ranked: 0, profile: { version: "4" } })),
    getBatchFitScores: vi.fn(() =>
      Promise.resolve(
        pageOf(
          ["lead-a", "lead-c"].map((id) => ({
            id: `${id}-fit`, lead_id: id, scorer_version: "fit-scorer-v2",
            profile_id: "p", profile_version: "4", seller_profile_id: "p", targeting_hash: "h",
            normalization_version: "fit-norm-v2", input_fingerprint: "f",
            fit_score: id === "lead-a" ? 100 : 20, max_fit_score: 100,
            evidence_coverage_pct: id === "lead-a" ? 100 : 35,
            band: id === "lead-a" ? "strong_match" : "insufficient_evidence",
            priority: id === "lead-a" ? "Hot" : null, is_current: true,
            explanation: id === "lead-a" ? "Target-customer fit: matches industry." : "Not enough information to rank confidently.",
            summary: { matched: ["Industry"], partial: [], mismatched: [],
              missing: id === "lead-a" ? [] : ["Company size", "Location"], not_configured: [] },
            criteria: [],
            ...ready(id === "lead-c", id === "lead-c" ? ["lead status 'do_not_contact' blocks outreach delivery"] : []),
            readiness_is_current: true, at_scoring: null,
            computed_at: "2026-09-22T00:00:00Z", computation_ms: 0.1,
          })),
        ),
      ),
    ),
    getBatchReadiness: vi.fn(() =>
      Promise.resolve(
        pageOf(
          leads.map((lead) => ({
            lead_id: lead.id,
            ...ready(
              lead.status === "do_not_contact",
              lead.status === "do_not_contact"
                ? ["lead status 'do_not_contact' blocks outreach delivery"]
                : [],
            ),
          })),
        ),
      ),
    ),
    getLeadFitScore: vi.fn(() => Promise.reject(new Error("per-lead request not expected"))),
    listBatchJobs: vi.fn(() => Promise.resolve(pageOf([], 0))),
    getDraftEligibility: vi.fn(() => Promise.resolve({ total: 3, eligible_count: 2, existing_drafts: 0, blocked: 1, incomplete: false })),
    scoreBatchFit: vi.fn(),
    pushHotLeads: vi.fn(() => Promise.resolve({ pushed: 0, hot_leads_found: 0, skipped: 0, failed: 0 })),
  };
});

beforeEach(async () => {
  fixtures.batch.status = "uploaded";
  vi.clearAllMocks();
  useParamsMock.mockReturnValue({ batchId: "batch-1" });
});

describe("BatchDetailPage", () => {
  it("offers one ranking action and directs Slack handoffs to individual leads", async () => {
    const api = await import("@/lib/api");
    render(<BatchDetailPage />);
    await screen.findByText("Company A");
    expect(screen.getAllByRole("button", { name: /^Rank / })).toHaveLength(1);
    expect(screen.queryByRole("button", { name: /push|send|handoff/i })).not.toBeInTheDocument();
    expect(screen.getByText(/Preview and confirm each Slack handoff/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Company A" })).toHaveAttribute("href", "/leads/lead-a");
    expect(api.pushHotLeads).not.toHaveBeenCalled();
    expect(api.scoreBatchFit).not.toHaveBeenCalled();
  });

  it("retries a failed import load", async () => {
    const api = await import("@/lib/api");
    vi.mocked(api.getBatch).mockRejectedValueOnce(new Error("offline"));
    render(<BatchDetailPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Retry loading import" }));
    expect(await screen.findByRole("heading", { name: "Real cohort" })).toBeInTheDocument();
  });

  it("ignores a late response for a different import", async () => {
    const api = await import("@/lib/api");
    let finish!: () => void;
    vi.mocked(api.getBatch).mockImplementationOnce(() => new Promise((resolve) => {
      finish = () => resolve({ id: "batch-1", name: "Real cohort", source: "csv", total_leads: 3,
        processed_leads: 3, status: "uploaded", created_at: "", updated_at: "" });
    }));
    const { rerender } = render(<BatchDetailPage />);
    useParamsMock.mockReturnValue({ batchId: "batch-2" });
    rerender(<BatchDetailPage />);
    await screen.findByRole("heading", { name: "Other cohort" });
    await act(async () => finish());
    expect(screen.getByRole("heading", { name: "Other cohort" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Real cohort" })).not.toBeInTheDocument();
  });

  it("loads each kind of per-lead data with one bounded request, never one per lead", async () => {
    const api = await import("@/lib/api");
    render(<BatchDetailPage />);
    await screen.findByText("Company A");

    expect(api.getBatchFitScores).toHaveBeenCalledTimes(1);
    expect(api.getBatchReadiness).toHaveBeenCalledTimes(1);
    expect(api.getBatchFitScores).toHaveBeenCalledWith("batch-1", { limit: 3, offset: 0 });
    expect(api.getLeadFitScore).not.toHaveBeenCalled();
  });

  it("shows each ranking, missing data, current readiness and eligibility -- and no legacy score", async () => {
    render(<BatchDetailPage />);
    await screen.findByText("Company A");
    expect(screen.queryByText(/Legacy/)).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "How well these leads fit" })).toBeInTheDocument();
    const table = within(screen.getByRole("table"));
    expect(table.getByText("Hot")).toBeInTheDocument(); // lead-a
    expect(table.getByText("Needs data")).toBeInTheDocument(); // lead-c: too little evidence, not "Cold"
    expect(table.getByText("Not ranked")).toBeInTheDocument(); // lead-b
    expect(screen.queryByText("Evidence coverage 100%")).not.toBeInTheDocument(); // details hidden for reps
    fireEvent.click(screen.getByRole("button", { name: "Show ranking details" }));
    expect(screen.getByText("Evidence coverage 100%")).toBeInTheDocument();
    expect(screen.getByText("Missing company size, location")).toBeInTheDocument();
    // Current eligibility reason and readiness gaps, for ranked AND unranked leads.
    expect(
      screen.getByText(/Excluded · lead status 'do not contact' blocks outreach delivery/),
    ).toBeInTheDocument();
    expect(screen.getAllByText(/Email needs attention · no seller profile, no contact email, no draft/)).toHaveLength(3);
    // Distinct-lead summary, with outdated rankings and history reported separately.
    expect(screen.getByText(/2 of 3 leads ranked. 1 lead needs a fresh ranking/)).toBeInTheDocument();
    expect(screen.getByText(/5 rankings including previous versions/)).toBeInTheDocument();
  });

  it("directs an interrupted import back to the resume controls", async () => {
    fixtures.batch.status = "uploading";
    render(<BatchDetailPage />);
    await screen.findByText("Company A");
    expect(screen.getByRole("link", { name: "Resume the import" })).toHaveAttribute("href", "/imports");
    expect(screen.getByRole("button", { name: "Rank all leads" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Generate outreach drafts" })).toBeDisabled();
  });
});
