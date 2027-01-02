import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import MetricsPage from "@/app/metrics/page";
import ImportsPage from "@/app/imports/page";
import LeadsPage from "@/app/leads/page";
import TodayPage from "@/app/page";
import SellerProfilePage from "@/app/seller-profile/page";
import SettingsPage from "@/app/settings/page";
import { AppShell } from "@/components/AppShell";
import type { AIStatus, InboxItem, InboxPage } from "@/lib/api";

/** The rep's workspace: Today, Leads, Imports, Settings and the sidebar. */

const nav = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn(), pathname: "/", search: new URLSearchParams() }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: nav.push, replace: nav.replace }),
  usePathname: () => nav.pathname,
  useSearchParams: () => nav.search,
}));

const state = vi.hoisted(() => ({
  session: { username: "sam@example.com", role: "operator", expires_at: "", csrf_token: "c" } as Record<string, string>,
  status: null as unknown,
}));
vi.mock("@/components/AuthProvider", () => ({ useAuth: () => ({ session: state.session, signOut: vi.fn(), signOutError: null }) }));
vi.mock("@/components/AIStatusProvider", async () => {
  const actual = await vi.importActual<typeof import("@/components/AIStatusProvider")>("@/components/AIStatusProvider");
  return { ...actual, useAIStatus: () => ({ status: state.status, refresh: vi.fn() }) };
});

const api = vi.hoisted(() => ({
  inbox: null as unknown,
  batches: { items: [], total: 0, limit: 25, offset: 0, has_more: false },
  ranking: null as unknown,
  rankError: null as unknown,
}));
vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return {
    ...actual,
    getInbox: vi.fn(() => Promise.resolve(api.inbox)),
    getBatches: vi.fn(() => Promise.resolve(api.batches)),
    getMetricsDashboard: vi.fn(() => Promise.resolve({ total_leads_uploaded: 0 })),
    previewBatch: vi.fn(() => Promise.resolve(preview)),

    resetDemo: vi.fn(() => Promise.resolve({ total_leads: 10 })),
    uploadBatch: vi.fn(() => Promise.resolve(upload)),
    scoreBatchFit: vi.fn(() => (api.rankError ? Promise.reject(api.rankError) : Promise.resolve({
      newly_scored: 2, skipped_unchanged: 0, failed: 0,
    }))),
    getRankingStatus: vi.fn(() => Promise.resolve(api.ranking)),
    recalculateRankings: vi.fn(() => Promise.resolve({ batch_id: null, profile_id: "p", profile_version: "2",
      targeting_hash: "h", attempted: 3, newly_scored: 3, skipped_unchanged: 0, failed: 0 })),
    getDraftEligibility: vi.fn((_id: string, ids: string[]) => Promise.resolve({ total: ids.length, eligible_count: ids.length,
      existing_drafts: 0, blocked: 0, incomplete: false, eligible_ids: ids, existing_ids: [], blocked_ids: [] })),
    createBatchJob: vi.fn((batchId: string, job_type: string, params: { lead_ids: string[] }) => Promise.resolve({
      id: `job-${batchId}`, batch_id: batchId, job_type, params, status: "completed", done_items: params.lead_ids.length,
      total_items: params.lead_ids.length, counts: { succeeded: params.lead_ids.length }, progress_pct: 100,
    })),
    getJob: vi.fn(), listJobItems: vi.fn(),
    getSellerProfileStatus: vi.fn(() => Promise.resolve({ state: "missing", latest_version: null, activation_sequence: 0,
      last_activation: null, active_profile: null, latest_is_active: false })),
  };
});

import { APIError, createBatchJob, getBatches, getDraftEligibility, getInbox, getJob, listJobItems, previewBatch, recalculateRankings, resetDemo, scoreBatchFit, uploadBatch } from "@/lib/api";
import type { ImportPreview, Job, RankingStatus, UploadResponse } from "@/types/api";

const counts = { total_rows: 3, valid_rows: 2, invalid_rows: 1, duplicate_rows: 0,
  errors: [{ row_number: 3, field: "company_name", message: "required" }] };
const preview: ImportPreview = { headers: ["Company", "Notes"], mapping: { Company: "company_name", Notes: "notes" },
  sample_rows: [{ Company: "Acme", Notes: "Check" }], ...counts };
const upload: UploadResponse = { batch_id: "b1", batch_name: "Q4", inserted_rows: 2, skipped_rows: 0, merged_rows: 0, ...counts };


const FINE_TUNED: AIStatus = { mode: "fine_tuned", label: "GTMFlow fine-tuned model (Qwen3-4B + LoRA)",
  detail: "Drafts are written by the fine-tuned model.", fine_tuned_selected: true, fine_tuned_connected: true,
  fallback_enabled: true, base_model: "Qwen/Qwen3-4B-Instruct-2507", adapter: "phase8-qwen3-4b-lora-v1/epoch3" };
const MOCK: AIStatus = { ...FINE_TUNED, mode: "mock", label: "Demo generator (no AI model)", fine_tuned_selected: false,
  fine_tuned_connected: false, fallback_enabled: false, detail: "Drafts come from a built-in demo generator." };

function item(overrides: Partial<InboxItem>): InboxItem {
  return { id: "l1", company_name: "Cascade Modular Homes", contact_name: "Sarah Chen", contact_title: "VP Operations",
    industry: "Housing", batch_id: "b1", batch_name: "Q4", priority: "Hot", score: 94, band: "strong_match",
    evidence_coverage_pct: 100, ranking_reason: "Target-customer fit: matches industry, company size.",
    ranking_outdated: false, stage: "to_review",
    delivery_unknown: false, draft_model: "qwen3-4b-lora-v1", blocked: false, updated_at: "2026-10-02T00:00:00Z", ...overrides };
}

function ranking(overrides: Partial<RankingStatus> = {}): RankingStatus {
  return { state: "ready", message: "Leads are ranked.", profile: { source: "active_revision", profile_id: "p",
    seller_profile_id: "p", version: "2", profile_kind: "seller", targeting: { industries: ["Housing"], locations: [],
      company_sizes: [], contact_roles: [], keywords: [] }, targeting_hash: "h", configured_criteria: ["industry"] },
    scorer_version: "fit-scorer-v2", normalization_version: "fit-norm-v2", weights: {}, labels: {}, hot_min: 75,
    warm_min: 45, coverage_min_pct: 50, partial_credit: 0.5, total_leads: 3, current_rankings: 3,
    outdated_rankings: 0, never_ranked: 0, ...overrides };
}

function page(items: InboxItem[], counts: Partial<InboxPage["counts"]> = {}): InboxPage {
  return { items, total: items.length, limit: 50, offset: 0, counts: { needs_score: 0, needs_draft: 0, to_review: 0,
    outdated: 0, rejected: 0, approved: 0, simulated: 0, sent: 0, all: items.length, hot: 0, needs_data: 0, ranking_outdated: 0,
    delivery_unknown: 0, ...counts }, ranking: { state: "ready", profile_version: "2", profile_kind: "seller" } };
}

beforeEach(() => {
  vi.clearAllMocks();
  sessionStorage.clear();
  nav.pathname = "/";
  nav.search = new URLSearchParams();
  state.session = { username: "sam@example.com", role: "operator", expires_at: "", csrf_token: "c" };
  state.status = FINE_TUNED;
  api.inbox = page([]);
  api.ranking = ranking();
  api.rankError = null;
});

describe("Today", () => {
  it("offers a CSV template or individual entry when there are no leads", async () => {
    render(<TodayPage />);
    expect(await screen.findByRole("heading", { name: "Set up your seller profile" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Set up seller profile" }));
    expect(nav.push).toHaveBeenCalledWith("/seller-profile");
    expect(screen.getByRole("button", { name: "Import leads" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Try with sample data" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Add one lead" })).toHaveAttribute("href", "/leads/new");
    expect(screen.getByText("Download the CSV template")).toHaveAttribute("href", "/sample-leads.csv");
  });

  it("keeps the Insights template downloadable without seeding private accounts", async () => {
    render(<MetricsPage />);
    expect(await screen.findByText("Download the CSV template")).toHaveAttribute("href", "/sample-leads.csv");
    expect(screen.getByRole("link", { name: "Add one lead" })).toHaveAttribute("href", "/leads/new");
    expect(screen.queryByRole("button", { name: "Try with sample data" })).not.toBeInTheDocument();
    expect(uploadBatch).not.toHaveBeenCalled();
  });

  it("shows what needs attention, Hot first, and the drafting model", async () => {
    api.inbox = page([item({}), item({ id: "l2", company_name: "Sent Co", stage: "sent" }),
      item({ id: "l3", company_name: "Blocked Co", stage: "needs_draft", blocked: true })],
      { to_review: 1, sent: 1, needs_draft: 1, delivery_unknown: 1 });
    render(<TodayPage />);
    expect(await screen.findByText("Next up")).toBeInTheDocument();
    expect(screen.getByText("Cascade Modular Homes")).toBeInTheDocument();
    expect(screen.queryByText("Sent Co")).not.toBeInTheDocument(); // nothing to do
    expect(screen.queryByText("Blocked Co")).not.toBeInTheDocument(); // do-not-contact
    expect(screen.getByText("Drafts to review").closest("a")).toHaveAttribute("href", "/leads?stage=to_review");
    expect(screen.getByRole("alert")).toHaveTextContent("unknown outcome");
    expect(screen.getByText(FINE_TUNED.label)).toBeInTheDocument();
    expect(screen.getByText(/Good (morning|afternoon|evening), sam/)).toBeInTheDocument();
    expect(await screen.findByRole("link", { name: "Set up seller profile" })).toHaveAttribute("href", "/seller-profile");
  });
});

describe("Private guest demo", () => {
  beforeEach(() => {
    state.session = { username: "guest-1", role: "guest", expires_at: "2027-01-02T15:00:00Z", csrf_token: "g" };
    state.status = MOCK;
    api.inbox = page([
      item({ id: "ready", company_name: "Ready for review" }),
      item({ id: "blocked", stage: "needs_draft", blocked: true }),
      item({ id: "draft", stage: "needs_draft", company_name: "Demo Software", draft_model: null }),
    ], { hot: 2, to_review: 1, needs_draft: 1 });
  });

  it("explains the best eligible undrafted lead and links directly to drafting", async () => {
    render(<TodayPage />);
    const pick = within(await screen.findByRole("region", { name: "Recommended lead" }));
    expect(pick.getByText("Demo Software")).toBeInTheDocument();
    expect(pick.getByText(/matches industry, company size/)).toBeInTheDocument();
    expect(pick.getByRole("link", { name: "Draft email" })).toHaveAttribute("href", "/leads/draft?draft=1");
    expect(screen.getByText("Ready for review")).toBeInTheDocument();
    expect(screen.getByText("Simulated handoffs")).toBeInTheDocument();
    expect(screen.queryByText("Set up seller profile")).not.toBeInTheDocument();
    expect(screen.queryByText("Sent to Slack")).not.toBeInTheDocument();
  });

  it("switches to review after the Hot leads have drafts", async () => {
    api.inbox = page([item({ id: "ready" })], { hot: 1, to_review: 1 });
    render(<TodayPage />);
    expect(await screen.findByRole("link", { name: "Review draft" })).toHaveAttribute("href", "/leads/ready");
    expect(screen.queryByText("Draft email")).not.toBeInTheDocument();
  });

  it("offers sample data in place of CSV uploads and seller editing", async () => {
    const view = render(<ImportsPage />);
    expect(await screen.findByRole("link", { name: "Explore sample leads" })).toHaveAttribute("href", "/leads");
    expect(screen.queryByLabelText("CSV file")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Paste CSV" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Add one lead" })).not.toBeInTheDocument();
    view.rerender(<LeadsPage />);
    await screen.findByText("Demo Software");
    expect(screen.queryByText("Import leads")).not.toBeInTheDocument();
    view.rerender(<SettingsPage />);
    expect(await screen.findByText("View sample seller")).toBeInTheDocument();
    expect(screen.queryByText("Edit seller profile")).not.toBeInTheDocument();
    view.rerender(<SellerProfilePage />);
    expect(await screen.findByText(/restore the sample seller/)).toBeInTheDocument();
    expect(screen.queryByText("Save draft")).not.toBeInTheDocument();
    expect(screen.queryByText("Deactivate")).not.toBeInTheDocument();
    expect(uploadBatch).not.toHaveBeenCalled();
  });

  it("shows expiry, allows cancellation and reloads Today with fresh lead IDs after reset", async () => {
    render(<AppShell><TodayPage /></AppShell>);
    const banner = screen.getByRole("region", { name: "Demo session" });
    expect(banner.querySelector("time")).toHaveAttribute("datetime", state.session.expires_at);
    await screen.findByText("Draft email");
    fireEvent.click(screen.getByRole("button", { name: "Reset demo" }));
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(resetDemo).not.toHaveBeenCalled();
    api.inbox = page([item({ id: "fresh", stage: "needs_draft" })], { hot: 1, needs_draft: 1 });
    fireEvent.click(screen.getByRole("button", { name: "Reset demo" }));
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Confirm reset" })));
    expect(resetDemo).toHaveBeenCalledOnce();
    expect(await screen.findByRole("link", { name: "Draft email" })).toHaveAttribute("href", "/leads/fresh?draft=1");
  });

  it("keeps the user on the current lead if reset fails and returns to Today after retry", async () => {
    nav.pathname = "/leads/draft";
    vi.mocked(resetDemo).mockRejectedValueOnce(new APIError(409, "Conflict"));
    render(<AppShell><p>Current lead</p></AppShell>);
    fireEvent.click(screen.getByRole("button", { name: "Reset demo" }));
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Confirm reset" })));
    expect(screen.getByText(/background job is still running/)).toBeInTheDocument();
    expect(nav.replace).not.toHaveBeenCalled();
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Confirm reset" })));
    expect(nav.replace).toHaveBeenCalledWith("/");
  });
});

describe("Leads", () => {
  it("filters by the stage in the URL and links each lead", async () => {
    nav.search = new URLSearchParams("stage=approved&priority=Hot");
    api.inbox = page([item({ stage: "approved" })], { approved: 1 });
    render(<LeadsPage />);
    expect(await screen.findByRole("link", { name: "Cascade Modular Homes" })).toHaveAttribute("href", "/leads/l1?returnTo=%2Fleads%3Fstage%3Dapproved%26priority%3DHot");
    expect(getInbox).toHaveBeenCalledWith(expect.objectContaining({ stage: "approved", priority: "Hot" }));
    expect(screen.getByRole("tab", { name: /Ready to send/ })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByText("Fine-tuned model")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: /All/ }));
    expect(nav.replace).toHaveBeenCalledWith("/leads?priority=Hot", { scroll: false });
  });

  it("moves between stage tabs with the keyboard and exposes a labelled results panel", async () => {
    render(<LeadsPage />);
    const tab = screen.getByRole("tab", { name: /All/ });
    await act(async () => fireEvent.keyDown(tab, { key: "ArrowRight" }));
    const review = screen.getByRole("tab", { name: /To review/ });
    expect(review).toHaveFocus();
    expect(review).toHaveAttribute("tabindex", "0");
    expect(screen.getByRole("tabpanel")).toHaveAttribute("aria-labelledby", review.id);
    await act(async () => fireEvent.keyDown(review, { key: "Home" }));
    expect(tab).toHaveFocus();
  });

  it("searches after a short pause", async () => {
    api.inbox = page([item({})]);
    render(<LeadsPage />);
    await screen.findByRole("link", { name: "Cascade Modular Homes" });
    fireEvent.change(screen.getByLabelText("Search companies or contacts"), { target: { value: "casc" } });
    await waitFor(() => expect(getInbox).toHaveBeenLastCalledWith(expect.objectContaining({ q: "casc" })));
  });

  it("keeps search, priority, stage and action filters in the URL and reports matching counts", async () => {
    nav.search = new URLSearchParams("stage=needs_draft&priority=Hot&q=Jo%26Co&actionable=true&page=2");
    api.inbox = { ...page([item({ stage: "needs_draft" })], { all: 240, needs_draft: 120 }), total: 51, offset: 50 };
    render(<LeadsPage />);
    const link = await screen.findByRole("link", { name: "Cascade Modular Homes" });
    expect(getInbox).toHaveBeenCalledWith({ stage: "needs_draft", priority: "Hot", q: "Jo&Co", actionable: true, limit: 50, offset: 50 });
    expect(screen.getByLabelText("Search companies or contacts")).toHaveValue("Jo&Co");
    expect(screen.getByRole("checkbox", { name: "Actionable only" })).toBeChecked();
    expect(screen.getByText("Showing 51–51 of 51 matching leads · 240 total")).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: /Needs a draft/ })).toHaveTextContent("51");
    expect(new URL(link.getAttribute("href")!, "https://app.example").searchParams.get("returnTo")).toBe("/leads?" + nav.search);
    await act(async () => fireEvent.click(screen.getByRole("checkbox", { name: "Actionable only" })));
    expect(nav.replace).toHaveBeenCalledWith("/leads?stage=needs_draft&priority=Hot&q=Jo%26Co", { scroll: false });
    expect(getInbox).toHaveBeenLastCalledWith(expect.objectContaining({ offset: 0, q: "Jo&Co", actionable: undefined }));
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Clear filters" })));
    expect(nav.replace).toHaveBeenCalledWith("/leads", { scroll: false });
    expect(screen.getByLabelText("Search companies or contacts")).toHaveValue("");
  });

  it("preserves choices across pages, detail navigation and searches, without exposing company names in storage", async () => {
    const first = { ...page([item({ id: "a1", company_name: "Alpha", batch_id: "b1" })], { all: 51 }), total: 51 };
    const second = { ...page([item({ id: "a2", company_name: "Beta", batch_id: "b2" })], { all: 51 }), total: 51, offset: 50 };
    api.inbox = first;
    const view = render(<LeadsPage />);
    fireEvent.click(await screen.findByRole("checkbox", { name: "Select Alpha" }));
    api.inbox = second;
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Next" })));
    expect(nav.push).toHaveBeenCalledWith("/leads?page=2");
    expect(screen.getByRole("link", { name: "Beta" })).toHaveAttribute("href", "/leads/a2?returnTo=%2Fleads%3Fpage%3D2");
    expect(screen.getByText(/1 outside this page/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("checkbox", { name: "Select Beta" }));
    expect(JSON.stringify(sessionStorage)).not.toContain("Alpha");
    view.unmount();
    nav.search = new URLSearchParams("page=2");
    const back = render(<LeadsPage />);
    expect(await screen.findByRole("checkbox", { name: "Select Beta" })).toBeChecked();
    expect(screen.getByText("2 selected")).toBeInTheDocument();
    api.inbox = first;
    nav.search = new URLSearchParams("q=Alpha");
    back.rerender(<LeadsPage />);
    expect(await screen.findByRole("checkbox", { name: "Select Alpha" })).toBeChecked();
    expect(screen.getByLabelText("Search companies or contacts")).toHaveValue("Alpha");
    await waitFor(() => expect(screen.getByRole("button", { name: "Draft outreach for selected" })).toBeEnabled());
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Draft outreach for selected" })));
    expect(createBatchJob).toHaveBeenCalledWith("b1", "selected_outreach", { lead_ids: ["a1"] });
    expect(createBatchJob).toHaveBeenCalledWith("b2", "selected_outreach", { lead_ids: ["a2"] });
    expect(screen.queryByText("2 selected")).not.toBeInTheDocument();
  });

  it("does not reuse selections across different accounts or expired sessions", async () => {
    api.inbox = page([item({})]);
    const first = render(<LeadsPage />);
    fireEvent.click(await screen.findByRole("checkbox", { name: "Select Cascade Modular Homes" }));
    first.unmount();
    state.session = { ...state.session, username: "other@example.com" };
    render(<LeadsPage />);
    expect(await screen.findByRole("checkbox", { name: "Select Cascade Modular Homes" })).not.toBeChecked();
    expect(screen.queryByRole("button", { name: "Draft outreach for selected" })).not.toBeInTheDocument();
  });

  it("uses import dates, simulated status, strongest matches and missing fields, including on narrow screens", async () => {
    const firstDate = "2026-11-11T09:00:00Z";
    const secondDate = "2026-12-12T09:00:00Z";
    api.inbox = page([
      item({ stage: "simulated", delivery_mode: "mock", strongest_match: "Industry matches Housing",
        batch_created_at: firstDate, missing_fields: ["Company size", "Contact role"] }),
      item({ id: "l2", company_name: "Second", batch_id: "b2", batch_created_at: secondDate, priority: "Cold",
        score: 10, band: "weak_match" }),
      item({ id: "l3", company_name: "Unranked", band: null, priority: null, score: null, ranking_reason: null }),
    ]);
    render(<LeadsPage />);
    const table = within(await screen.findByRole("table"));
    expect(table.getByText("Simulated")).toBeInTheDocument();
    expect(table.getByText("Industry matches Housing")).toBeInTheDocument();
    expect(table.getByText("Missing Company size, Contact role")).toBeInTheDocument();
    expect(table.getByText("Cold")).toBeInTheDocument();
    expect(table.getByText("Not ranked")).toBeInTheDocument();
    const imports = table.getAllByRole("link", { name: /Q4/ });
    expect(imports[0].querySelector("time")).toHaveAttribute("datetime", firstDate);
    expect(imports[1].querySelector("time")).toHaveAttribute("datetime", secondDate);
    expect(imports[0].textContent).not.toEqual(imports[1].textContent);
  });

  it("retries a failed inbox request without losing active filters", async () => {
    nav.search = new URLSearchParams("actionable=true&q=homes");
    vi.mocked(getInbox).mockRejectedValueOnce(new Error("offline"));
    api.inbox = page([item({})]);
    render(<LeadsPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Retry loading leads" }));
    expect(await screen.findByText("Cascade Modular Homes")).toBeInTheDocument();
    expect(getInbox).toHaveBeenLastCalledWith(expect.objectContaining({ actionable: true, q: "homes" }));
  });

  it("explains an empty workspace", async () => {
    render(<LeadsPage />);
    expect(await screen.findByText(/No leads yet/)).toBeInTheDocument();
  });

  it("shows each ranking with its reason, and needs data separately from Cold", async () => {
    api.inbox = page([item({}), item({ id: "l2", company_name: "Sparse Co", priority: null, score: 20, band: "insufficient_evidence",
      ranking_reason: "Not enough information to rank confidently: no data for company size." }),
    item({ id: "l3", company_name: "Old Co", priority: null, score: null, band: null, ranking_reason: null, ranking_outdated: true })]);
    render(<LeadsPage />);
    await screen.findByRole("link", { name: "Cascade Modular Homes" });
    const table = within(screen.getByRole("table"));
    expect(table.getByText("Needs data")).toBeInTheDocument();
    expect(table.getByText("Outdated")).toBeInTheDocument();
    expect(screen.getByText("Target-customer fit: matches industry, company size.")).toBeInTheDocument();
    fireEvent.change(screen.getByRole("combobox"), { target: { value: "needs_data" } });
    expect(nav.replace).toHaveBeenCalledWith("/leads?priority=needs_data", { scroll: false });
  });

  it("asks for target customers instead of ranking with a fallback", async () => {
    api.ranking = ranking({ state: "setup_required", profile: null,
      message: "The active seller profile has no target customers." });
    render(<LeadsPage />);
    const banner = await screen.findByRole("region", { name: "Ranking setup" });
    expect(banner).toHaveTextContent("no target customers");
    expect(screen.getByRole("link", { name: "Open the seller profile" })).toHaveAttribute("href", "/seller-profile");
  });

  it("offers to recalculate outdated rankings and reloads the list", async () => {
    api.ranking = ranking({ outdated_rankings: 2, current_rankings: 1 });
    api.inbox = page([item({})]);
    render(<LeadsPage />);
    const button = await screen.findByRole("button", { name: "Recalculate rankings" });
    expect(screen.getByRole("region", { name: "Ranking status" })).toHaveTextContent("2 leads were ranked against earlier target customers");
    const before = vi.mocked(getInbox).mock.calls.length;
    await act(async () => fireEvent.click(button));
    expect(recalculateRankings).toHaveBeenCalledTimes(1);
    expect(await screen.findByText(/Ranked 3 leads against seller profile version 2/)).toBeInTheDocument();
    expect(vi.mocked(getInbox).mock.calls.length).toBeGreaterThan(before);
  });

  it("separates new drafting from a confirmed revision of an existing draft", async () => {
    api.inbox = page([item({ id: "a1", company_name: "Alpha" })]);
    vi.mocked(getDraftEligibility).mockResolvedValueOnce({ total: 1, eligible_count: 0, existing_drafts: 1, blocked: 0,
      incomplete: false, eligible_ids: [], existing_ids: ["a1"] });
    render(<LeadsPage />);
    fireEvent.click(await screen.findByRole("checkbox", { name: "Select Alpha" }));
    fireEvent.click(await screen.findByRole("button", { name: "Regenerate existing drafts (1)" }));
    expect(screen.getByRole("button", { name: "Draft outreach for selected" })).toBeDisabled();
    expect(createBatchJob).not.toHaveBeenCalled();
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Confirm regeneration" })));
    expect(createBatchJob).toHaveBeenCalledWith("b1", "selected_outreach", { lead_ids: ["a1"], regenerate: true });
  });

  it("polls a queued selection, reloads leads and retains only failed items", async () => {
    api.inbox = page([item({ id: "a1", company_name: "Alpha" }), item({ id: "a2", company_name: "Beta" })]);
    const job = { id: "j1", batch_id: "b1", job_type: "selected_outreach", status: "queued", total_items: 2,
      done_items: 0, counts: {}, progress_pct: 0 } as Job;
    vi.mocked(createBatchJob).mockResolvedValueOnce(job);
    vi.mocked(getJob).mockResolvedValueOnce({ ...job, status: "completed", done_items: 2, counts: { succeeded: 1, failed: 1 }, progress_pct: 100 });
    vi.mocked(listJobItems).mockResolvedValueOnce({ total: 2, offset: 0, limit: 200, has_more: false, items: [
      { lead_id: "a1", status: "succeeded", outcome: null, error: null },
      { lead_id: "a2", status: "failed", outcome: null, error: "generation failed" },
    ] });
    render(<LeadsPage />);
    fireEvent.click(await screen.findByRole("checkbox", { name: "Select Alpha" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "Select Beta" }));
    await screen.findByText(/2 eligible for new drafts/);
    vi.useFakeTimers();
    try {
      await act(async () => fireEvent.click(screen.getByRole("button", { name: "Draft outreach for selected" })));
      expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "0");
      await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
      expect(screen.getByText("1 generated · 0 skipped · 0 blocked · 1 failed")).toBeInTheDocument();
      expect(screen.getByRole("checkbox", { name: "Select Alpha" })).not.toBeChecked();
      expect(screen.getByRole("checkbox", { name: "Select Beta" })).toBeChecked();
      expect(getInbox).toHaveBeenCalledTimes(2);
    } finally {
      vi.useRealTimers();
    }
  });

  it("retains only the unqueued selection if one import fails", async () => {
    api.inbox = page([item({ id: "a1", company_name: "Alpha", batch_id: "b1" }), item({ id: "a2", company_name: "Beta", batch_id: "b2" })]);
    vi.mocked(createBatchJob).mockRejectedValueOnce(new APIError(409, "Conflict", "Import is busy."));
    render(<LeadsPage />);
    fireEvent.click(await screen.findByRole("checkbox", { name: "Select Alpha" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "Select Beta" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Draft outreach for selected" })).toBeEnabled());
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Draft outreach for selected" })));
    expect(screen.getByRole("checkbox", { name: "Select Alpha" })).toBeChecked();
    expect(screen.getByRole("checkbox", { name: "Select Beta" })).not.toBeChecked();
    expect(screen.getByRole("alert")).toHaveTextContent("Import is busy");
    await waitFor(() => expect(screen.getByRole("button", { name: "Draft outreach for selected" })).toBeEnabled());
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Draft outreach for selected" })));
    expect(createBatchJob).toHaveBeenCalledTimes(3);
    expect(createBatchJob).toHaveBeenLastCalledWith("b1", "selected_outreach", { lead_ids: ["a1"] });
  });

  it("drafts selected ranked leads per import and never selects blocked or unranked leads", async () => {
    api.inbox = page([
      item({ id: "a1", company_name: "Alpha", batch_id: "b1" }),
      item({ id: "a2", company_name: "Beta", batch_id: "b2", priority: "Warm", score: 60, band: "partial_match" }),
      item({ id: "a3", company_name: "Blocked Co", blocked: true }),
      item({ id: "a4", company_name: "Unranked Co", priority: null, score: null, band: null }),
    ]);
    render(<LeadsPage />);
    await screen.findByRole("link", { name: "Alpha" });
    expect(screen.getByRole("checkbox", { name: "Select Blocked Co" })).toBeDisabled();
    expect(screen.getByRole("checkbox", { name: "Select Unranked Co" })).toBeDisabled();
    fireEvent.click(screen.getByRole("checkbox", { name: "Select Alpha" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "Select Beta" }));
    expect(screen.getByText("2 selected")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("button", { name: "Draft outreach for selected" })).toBeEnabled());
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Draft outreach for selected" })));
    expect(createBatchJob).toHaveBeenCalledWith("b1", "selected_outreach", { lead_ids: ["a1"] });
    expect(createBatchJob).toHaveBeenCalledWith("b2", "selected_outreach", { lead_ids: ["a2"] });
    expect(screen.getByRole("status")).toHaveTextContent(/nothing is approved or sent automatically/i);
  });
});

describe("Imports", () => {
  const id = "11111111-2222-4333-8444-555555555555";
  const csv = "Company,Notes\nAcme,Check\n,Empty\nBeta,Call";
  const click = async (name: string) => act(async () => fireEvent.click(screen.getByRole("button", { name })));

  async function previewFile() {
    const file = new File([csv], "leads.csv", { type: "text/csv" });
    fireEvent.change(screen.getByLabelText("CSV file"), { target: { files: [file] } });
    await click("Preview import");
    return file;
  }

  it("previews, saves valid rows and ranks only after confirmation", async () => {
    render(<ImportsPage />);
    expect(screen.getByRole("link", { name: "Add one lead" })).toHaveAttribute("href", "/leads/new");
    expect(screen.getByText("Download the CSV template")).toHaveAttribute("download");
    expect(screen.queryByText("Try with sample data")).not.toBeInTheDocument();
    const file = await previewFile();
    expect(previewBatch).toHaveBeenCalledWith(file, undefined);
    expect(uploadBatch).not.toHaveBeenCalled();
    expect(screen.getByText(/Row 3, company_name: required/)).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "Skip duplicates" })).toBeChecked();
    fireEvent.change(screen.getByPlaceholderText("Q4 target accounts"), { target: { value: "Q4" } });
    await click("Import and rank");
    expect(uploadBatch).toHaveBeenCalledWith(file, "Q4", { mapping: preview.mapping, duplicatePolicy: "skip" });
    expect(scoreBatchFit).toHaveBeenCalledWith("b1");
    expect(screen.getByRole("status")).toHaveTextContent("2 saved out of 3 rows");
    expect(screen.getByRole("status")).toHaveTextContent("1 rejected");
    expect(screen.getByRole("status")).toHaveTextContent("2 ranked in this import");
    expect(screen.getByRole("button", { name: "Download error report" })).toBeEnabled();
    await click("Import another CSV");
    expect(screen.getByRole("button", { name: "Preview import" })).toBeDisabled();
  });

  it("rechecks pasted CSV after mapping and ranks merged leads in their original imports", async () => {
    const mapping = { Company: "company_name", Notes: "" };
    vi.mocked(previewBatch).mockResolvedValueOnce({ ...preview, mapping: { Company: "", Notes: "notes" }, valid_rows: 0 })
      .mockResolvedValueOnce({ ...preview, mapping, duplicate_rows: 1 });
    vi.mocked(uploadBatch).mockResolvedValueOnce({ ...upload, inserted_rows: 1, merged_rows: 1, duplicate_rows: 1 });
    render(<ImportsPage />);
    await click("Paste CSV");
    fireEvent.change(screen.getByLabelText("CSV text"), { target: { value: csv } });
    await click("Preview import");
    expect(screen.getByText("Map one column to Company name.")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Map Company"), { target: { value: "company_name" } });
    fireEvent.change(screen.getByLabelText("Map Notes"), { target: { value: "company_name" } });
    expect(screen.getByRole("button", { name: "Refresh preview" })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Map Notes"), { target: { value: "" } });
    await click("Refresh preview");
    expect(previewBatch).toHaveBeenLastCalledWith(expect.objectContaining({ name: "pasted-leads.csv" }), mapping);
    fireEvent.click(screen.getByRole("radio", { name: "Merge duplicates" }));
    await click("Import and rank");
    expect(uploadBatch).toHaveBeenCalledWith(expect.any(File), undefined, { mapping, duplicatePolicy: "merge" });
    expect(recalculateRankings).toHaveBeenCalledOnce();
    expect(scoreBatchFit).not.toHaveBeenCalled();
    expect(screen.getByRole("status")).toHaveTextContent("1 added · 1 merged");
    expect(screen.getByRole("status")).toHaveTextContent("3 ranked across your workspace");
  });

  it("blocks an invalid import and makes the error report downloadable", async () => {
    vi.mocked(previewBatch).mockResolvedValueOnce({ ...preview, valid_rows: 0, invalid_rows: 3 });
    render(<ImportsPage />);
    await previewFile();
    expect(screen.getByRole("button", { name: "Import and rank" })).toBeDisabled();
    expect(screen.getByRole("alert")).toHaveTextContent("No valid rows");
    const url = vi.fn(() => "blob:report");
    const link = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    vi.stubGlobal("URL", { createObjectURL: url, revokeObjectURL: vi.fn() });
    try {
      await click("Download error report");
      expect(url).toHaveBeenCalledWith(expect.any(Blob));
      expect(link.mock.instances[0]).toHaveAttribute("download", "import-errors.csv");
    } finally {
      vi.unstubAllGlobals();
      link.mockRestore();
    }
    expect(uploadBatch).not.toHaveBeenCalled();
    expect(scoreBatchFit).not.toHaveBeenCalled();
  });

  it("never reports success or runs ranking after saving zero rows", async () => {
    vi.mocked(uploadBatch).mockResolvedValueOnce({ ...upload, inserted_rows: 0, skipped_rows: 2, duplicate_rows: 2 });
    render(<ImportsPage />);
    await previewFile();
    await click("Import and rank");
    expect(screen.getByRole("alert")).toHaveTextContent("No leads were added or merged");
    expect(screen.queryByText("Import summary")).not.toBeInTheDocument();
    expect(scoreBatchFit).not.toHaveBeenCalled();
  });

  it("retains the file and import ID after a partial upload", async () => {
    vi.mocked(uploadBatch).mockRejectedValueOnce(new APIError(422, "partial", `Use resume_batch_id=${id}.`));
    render(<ImportsPage />);
    const file = await previewFile();
    await click("Import and rank");
    expect(screen.getByLabelText("Import ID")).toHaveValue(id);
    expect(scoreBatchFit).not.toHaveBeenCalled();
    await click("Resume import");
    expect(uploadBatch).toHaveBeenLastCalledWith(file, undefined, { mapping: preview.mapping, duplicatePolicy: "skip", resumeBatchId: id });
    expect(scoreBatchFit).toHaveBeenCalledOnce();
  });

  it("keeps saved counts, then retries ranking without importing again", async () => {
    api.rankError = new APIError(409, "Conflict", "The active seller profile has no target customers.");
    render(<ImportsPage />);
    await previewFile();
    await click("Import and rank");
    expect(screen.getByRole("status")).toHaveTextContent("2 saved out of 3 rows");
    expect(screen.getByRole("status")).toHaveTextContent("The active seller profile has no target customers.");
    expect(screen.getByRole("link", { name: "Set up target customers" })).toHaveAttribute("href", "/seller-profile");
    api.rankError = new Error("offline");
    await click("Retry ranking");
    expect(screen.getByRole("status")).toHaveTextContent(/Ranking was interrupted/);
    api.rankError = null;
    await click("Retry ranking");
    expect(screen.getByRole("status")).toHaveTextContent("2 ranked in this import");
    expect(uploadBatch).toHaveBeenCalledOnce();
    expect(scoreBatchFit).toHaveBeenCalledTimes(3);
  });

  it("pages through history and can resume from an incomplete entry", async () => {
    const date = "2026-12-01T10:00:00Z";
    const batch = { id, name: "Incomplete", status: "partial", source: "csv", created_at: date, updated_at: date,
      total_leads: 1000, processed_leads: 500 };
    vi.mocked(getBatches).mockResolvedValueOnce({ ...api.batches, total: 26, has_more: true, items: [{ ...batch, status: "uploaded" }] })
      .mockResolvedValueOnce({ ...api.batches, total: 26, offset: 25, items: [batch] });
    render(<ImportsPage />);
    await screen.findByText("Next");
    await click("Next");
    expect(getBatches).toHaveBeenLastCalledWith({ limit: 25, offset: 25 });
    expect(screen.getByText("26–26 of 26 imports")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Next" })).toBeDisabled();
    await click("Resume");
    expect(screen.getByLabelText("Import ID")).toHaveValue(id);
    expect(screen.getByRole("button", { name: "Preview import" })).toBeDisabled();
  });
});

describe("Settings and the sidebar", () => {
  it("explains the drafting model and how to connect the fine-tuned one", async () => {
    state.status = MOCK;
    render(<SettingsPage />);
    expect(screen.getByText(MOCK.label)).toBeInTheDocument();
    expect(screen.getByText("How to connect the fine-tuned model")).toBeInTheDocument();
    expect(screen.getByText("Technical details").closest("details")).not.toHaveAttribute("open");
    expect(await screen.findByText(/No seller profile is active/)).toBeInTheDocument();
  });

  it("hides connection instructions from guests", () => {
    state.status = MOCK;
    state.session = { username: "guest-1", role: "guest", expires_at: "", csrf_token: "g" };
    render(<SettingsPage />);
    expect(screen.queryByText("How to connect the fine-tuned model")).not.toBeInTheDocument();
    expect(screen.getByText("Guest (temporary)")).toBeInTheDocument();
  });

  it("marks the current section and shows the model and a guest badge", () => {
    nav.pathname = "/batches/b1";
    state.session = { username: "guest-1", role: "guest", expires_at: "", csrf_token: "g" };
    render(<AppShell><p>content</p></AppShell>);
    const main = screen.getAllByRole("navigation", { name: "Main" })[0];
    expect(main.querySelector('[aria-current="page"]')).toHaveTextContent("Sample data");
    expect(screen.getByText("Fine-tuned model")).toBeInTheDocument();
    expect(screen.getByText("Guest")).toBeInTheDocument();
    expect(screen.queryByText("guest-1")).not.toBeInTheDocument();
  });

  it("links directly to main content and restores keyboard focus after closing mobile navigation", () => {
    render(<AppShell><p>content</p></AppShell>);
    expect(screen.getByRole("link", { name: "Skip to content" })).toHaveAttribute("href", "#main-content");
    expect(screen.getByRole("main")).toHaveAttribute("tabindex", "-1");
    const open = screen.getByRole("button", { name: "Open menu" });
    fireEvent.click(open);
    expect(open).toHaveAttribute("aria-expanded", "true");
    fireEvent.keyDown(document, { key: "Escape" });
    expect(open).toHaveFocus();
    expect(open).toHaveAttribute("aria-expanded", "false");
  });

  it("shows only the logo around the sign-in page", () => {
    nav.pathname = "/login";
    render(<AppShell><p>sign-in form</p></AppShell>);
    expect(screen.queryByRole("navigation", { name: "Main" })).not.toBeInTheDocument();
    expect(screen.getByText("sign-in form")).toBeInTheDocument();
  });
});
