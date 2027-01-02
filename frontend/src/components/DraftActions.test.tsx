import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { AIOutput } from "@/types/api";
import { DraftActions } from "./DraftActions";

const draft = { id: "reviewed", content: { subject: "Quick question?", email_body: "Hi Sam,\n\nThanks,\nAva" } } as unknown as AIOutput;
afterEach(() => vi.unstubAllGlobals());

it("copies the two fields individually and exports an exact text file", async () => {
  const writeText = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal("navigator", { clipboard: { writeText } });
  render(<DraftActions output={draft} company="One / Two" />);
  fireEvent.click(screen.getByText("Copy subject"));
  expect(await screen.findByRole("status")).toHaveTextContent("Subject copied");
  fireEvent.click(screen.getByText("Copy body"));
  expect(await screen.findByText(/Body copied/)).toHaveTextContent("No message was sent");
  expect(writeText.mock.calls).toEqual([["Quick question?"], ["Hi Sam,\n\nThanks,\nAva"]]);
  const link = screen.getByRole("link", { name: "Export draft" });
  expect(link).toHaveAttribute("download", "One-Two-draft.txt");
  expect(decodeURIComponent(link.getAttribute("href")!)).toContain("Subject: Quick question?\n\nHi Sam,\n\nThanks,\nAva\n");
});

it("offers manual copying when the browser refuses clipboard access", async () => {
  vi.stubGlobal("navigator", { clipboard: { writeText: vi.fn().mockRejectedValue(new Error("Denied")) } });
  render(<DraftActions output={draft} company="One" />);
  fireEvent.click(screen.getByText("Copy subject"));
  expect(await screen.findByLabelText("Text to copy")).toHaveValue("Quick question?");
});
