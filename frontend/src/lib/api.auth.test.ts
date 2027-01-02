import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import * as api from "./api";

/** Phase 12: the fetch wrapper sends cookies, attaches the CSRF token only to
 * state-changing requests, and reports 401s so the app can ask for sign-in. */

type Call = { url: string; init: RequestInit };
let calls: Call[] = [];
let nextStatus = 200;

beforeEach(() => {
  calls = [];
  nextStatus = 200;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit) => {
    calls.push({ url, init });
    return new Response(nextStatus === 204 ? null : JSON.stringify(nextStatus === 200 ? {
      username: "ada", role: "operator", expires_at: "2026-09-26T12:00:00Z", csrf_token: "csrf-123",
    } : { detail: "Sign in required." }), { status: nextStatus, headers: { "Content-Type": "application/json" } });
  }));
});
afterEach(() => {
  vi.unstubAllGlobals();
  api.setCsrfToken(null);
  api.setUnauthorizedHandler(null);
});

const header = (c: Call, name: string) => (c.init.headers as Record<string, string>)[name];

describe("session-aware requests", () => {
  it("checks only the proposed lead IDs and requests regeneration explicitly", async () => {
    await api.getDraftEligibility("b1", ["l1", "l2"], "assistant_outreach");
    await api.createBatchJob("b1", "selected_outreach", { regenerate: true, lead_ids: ["l1"] });
    await api.listJobItems("j1");
    const [check, job, items] = calls;
    const url = new URL(check.url, "https://app.example");
    expect(url.pathname).toBe("/api/batches/b1/eligibility");
    expect(url.searchParams.getAll("lead_id")).toEqual(["l1", "l2"]);
    expect(url.searchParams.get("job_type")).toBe("assistant_outreach");
    expect(JSON.parse(String(job.init.body))).toEqual({
      job_type: "selected_outreach", params: { regenerate: true, lead_ids: ["l1"] },
    });
    expect(items.url).toMatch(/\/api\/jobs\/j1\/items\?limit=200$/);
  });

  it("sends a CSRF-protected CSV preview and preserves its column choices when resuming", async () => {
    api.setCsrfToken("session");
    const file = new File(["Company,Name\nAcme,Jo"], "leads.csv", { type: "text/csv" });
    const mapping = { Company: "company_name", Name: "" };
    await api.previewBatch(file, mapping);
    await api.uploadBatch(file, "April", { mapping, duplicatePolicy: "merge", resumeBatchId: "b1" });
    const [preview, upload] = calls;
    expect(preview.url).toMatch(/\/api\/batches\/preview$/);
    expect(upload.url).toMatch(/\/api\/batches\/upload$/);
    for (const request of calls) {
      expect(request.init.method).toBe("POST");
      expect(header(request, "X-CSRF-Token")).toBe("session");
      expect(header(request, "Content-Type")).toBeUndefined();
      const form = request.init.body as FormData;
      expect(form.get("file")).toBe(file);
      expect(form.get("mapping")).toBe(JSON.stringify(mapping));
    }
    const body = upload.init.body as FormData;
    expect(body.get("batch_name")).toBe("April");
    expect(body.get("duplicate_policy")).toBe("merge");
    expect(body.get("resume_batch_id")).toBe("b1");
    expect((preview.init.body as FormData).has("resume_batch_id")).toBe(false);
  });

  it("requests and redeems a reset code without putting credentials in URLs or signing in", async () => {
    const email = "sam@example.com";
    nextStatus = 202;
    await api.forgotPassword(email);
    nextStatus = 200;
    await api.resetPassword(email, "012345", "new-password-1");
    await api.resetDemo();
    const [request, reset, next] = calls;
    expect(request.url).toMatch(/\/api\/auth\/forgot-password$/);
    expect(request.init.method).toBe("POST");
    expect(JSON.parse(String(request.init.body))).toEqual({ email });
    expect(reset.url).toMatch(/\/api\/auth\/reset-password$/);
    expect(reset.init.method).toBe("POST");
    expect(JSON.parse(String(reset.init.body))).toEqual({ email, code: "012345", password: "new-password-1" });
    expect(header(next, "X-CSRF-Token")).toBeUndefined();
  });

  it("uses the guest session token to reset only the current demo", async () => {
    await api.continueAsGuest();
    await api.resetDemo();
    const reset = calls[1];
    expect(reset.url).toMatch(/\/api\/demo\/reset$/);
    expect(reset.init.method).toBe("POST");
    expect(header(reset, "X-CSRF-Token")).toBe("csrf-123");
    expect(reset.init.body).toBeUndefined();
  });

  it("sends cookies always and the CSRF token only on writes", async () => {
    await api.login("ada", "pw");
    await api.getLeads();
    await api.runDemo().catch(() => undefined);
    const [loginCall, getCall, postCall] = calls;
    expect(loginCall.init.credentials).toBe("include");
    expect(header(getCall, "X-CSRF-Token")).toBeUndefined();
    expect(header(postCall, "X-CSRF-Token")).toBe("csrf-123");
  });

  it("asks for sign-in on 401, except for the auth endpoints themselves", async () => {
    const handler = vi.fn();
    api.setUnauthorizedHandler(handler);
    nextStatus = 401;
    await expect(api.getLeads()).rejects.toBeInstanceOf(api.APIError);
    expect(handler).toHaveBeenCalledTimes(1);
    await expect(api.login("ada", "wrong")).rejects.toBeInstanceOf(api.APIError);
    expect(handler).toHaveBeenCalledTimes(1);
  });

  it("forgets the CSRF token at logout", async () => {
    await api.login("ada", "pw");
    nextStatus = 204;
    await api.logout();
    nextStatus = 200;
    await api.runDemo().catch(() => undefined);
    expect(header(calls[calls.length - 1], "X-CSRF-Token")).toBeUndefined();
  });

  it("retains the token when sign-out fails, but clears it for an expired session", async () => {
    await api.login("ada", "pw");
    nextStatus = 503;
    await expect(api.logout()).rejects.toBeInstanceOf(api.APIError);
    nextStatus = 200;
    await api.runDemo();
    expect(header(calls[calls.length - 1], "X-CSRF-Token")).toBe("csrf-123");
    nextStatus = 401;
    await api.logout();
    nextStatus = 200;
    await api.runDemo();
    expect(header(calls[calls.length - 1], "X-CSRF-Token")).toBeUndefined();
  });
});
