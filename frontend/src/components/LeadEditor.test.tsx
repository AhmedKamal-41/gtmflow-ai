import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { LeadEditor } from "./LeadEditor";
import { APIError, archiveContact, deleteContact, saveContact } from "@/lib/api";

const state = vi.hoisted(() => ({ replace: vi.fn(), role: "operator" }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ replace: state.replace }) }));
vi.mock("@/components/AuthProvider", () => ({ useAuth: () => ({ session: { role: state.role } }) }));
vi.mock("@/lib/api", async () => ({
  ...await vi.importActual<typeof import("@/lib/api")>("@/lib/api"),
  getLead: vi.fn(async () => ({ id: "a", company_name: "Sample Co", status: "do_not_contact", cleaned_data: { notes: "Example" } })),
  saveContact: vi.fn(async () => ({ id: "a" })), archiveContact: vi.fn(), deleteContact: vi.fn(),
}));
beforeEach(() => { vi.clearAllMocks(); state.role = "operator"; });

it("keeps input after a duplicate conflict and saves corrected details", async () => {
  vi.mocked(saveContact).mockRejectedValueOnce(new APIError(409, "Duplicate", "This contact already exists."));
  render(<LeadEditor />);
  const name = screen.getByLabelText(/Company name/);
  fireEvent.change(name, { target: { value: "  Sample Co  " } });
  fireEvent.change(screen.getByLabelText("Contact preference"), { target: { value: "unsubscribed" } });
  await act(async () => fireEvent.click(screen.getByText("Save lead")));
  expect(screen.getByText("This contact already exists.")).toBeVisible();
  expect(name).toHaveValue("  Sample Co  ");
  fireEvent.change(screen.getByLabelText("Contact email"), { target: { value: "someone@example.org" } });
  await act(async () => fireEvent.click(screen.getByText("Save lead")));
  expect(saveContact).toHaveBeenLastCalledWith(expect.objectContaining({
    company_name: "Sample Co", contact_email: "someone@example.org", status: "unsubscribed",
  }), undefined);
  expect(state.replace).toHaveBeenCalledWith("/leads/a");
});

it("preserves opt-outs and extra fields on edit", async () => {
  render(<LeadEditor id="a" />);
  expect(await screen.findByLabelText("Notes")).toHaveValue("Example");
  expect(screen.queryByLabelText("Contact preference")).toBeNull();
  await act(async () => fireEvent.click(screen.getByText("Save changes")));
  expect(saveContact).toHaveBeenCalledWith(expect.objectContaining({ notes: "Example" }), "a");
  expect(vi.mocked(saveContact).mock.calls[0][0]).not.toHaveProperty("status");
});

it.each(["Archive", "Delete"])("requires confirmation before %s", async verb => {
  render(<LeadEditor id="a" />);
  await screen.findByText(verb + " lead");
  fireEvent.click(screen.getByText(verb + " lead"));
  fireEvent.click(screen.getByText("Keep lead"));
  expect(deleteContact).not.toHaveBeenCalled();
  expect(archiveContact).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText(verb + " lead"));
  await act(async () => fireEvent.click(screen.getByText(verb === "Archive" ? "Confirm archive" : "Confirm deletion")));
  expect(verb === "Archive" ? archiveContact : deleteContact).toHaveBeenCalledWith("a");
  expect(state.replace).toHaveBeenCalledWith("/leads");
});

it("does not offer guest uploads", () => {
  state.role = "guest";
  render(<LeadEditor />);
  expect(screen.queryByText("Save lead")).toBeNull();
});
