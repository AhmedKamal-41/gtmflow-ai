import { expect, it } from "vitest";
import { importDate, leadsReturnPath } from "./leadNavigation";

it("returns only to an internal leads search and retains its page and filters", () => {
  const path = "/leads?q=New+York&stage=needs_draft&priority=Hot&page=2";
  expect(leadsReturnPath("?returnTo=" + encodeURIComponent(path))).toBe(path);
  for (const value of ["//external.example", "/leads/../login", "/leads/r", "https://external.example"]) {
    expect(leadsReturnPath("?returnTo=" + encodeURIComponent(value))).toBe("/leads");
  }
});

it("shows a short import date and omits bad or missing dates", () => {
  expect(importDate("2026-04-15T12:00:00Z")).toContain("2026");
  expect(importDate("bad")).toBe("");
  expect(importDate()).toBe("");
});
