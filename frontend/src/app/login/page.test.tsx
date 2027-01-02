import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import LoginPage from "./page";

/** Sign-in page: sign-up with an emailed code and the guest button appear
 * only when the server enables them. */

const nav = vi.hoisted(() => ({ replace: vi.fn(), search: new URLSearchParams() }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: nav.replace, push: vi.fn() }),
  usePathname: () => "/login",
  useSearchParams: () => nav.search,
}));

const auth = vi.hoisted(() => ({ signedIn: vi.fn() }));
vi.mock("@/components/AuthProvider", () => ({ useAuth: () => ({ signedIn: auth.signedIn }) }));

const fake = vi.hoisted(() => ({
  options: { self_signup: true, password_recovery: true, guest_access: true, email_delivery: "smtp", guest_can_edit: true },
}));
const GUEST = { username: "guest-ab12cd34ef", role: "guest", expires_at: "2026-10-02T12:00:00Z", csrf_token: "g" };
const MEMBER = { username: "sam@example.com", role: "operator", expires_at: "2026-10-02T12:00:00Z", csrf_token: "m" };
vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return {
    ...actual,
    getAuthOptions: vi.fn(() => Promise.resolve(fake.options)),
    login: vi.fn(() => Promise.resolve(MEMBER)),
    forgotPassword: vi.fn(() => Promise.resolve({ message: "If this email has a verified account, a six-digit reset code is on its way." })),
    resetPassword: vi.fn((email: string, code: string) => code === "012345" ? Promise.resolve({ message: "Password updated." })
      : Promise.reject(new actual.APIError(400, "Bad Request", "That code is wrong or has expired. Request a new one."))),
    register: vi.fn(() => Promise.resolve({ message: "If this address can be registered, a 6-digit code is on its way." })),
    resendCode: vi.fn(() => Promise.resolve({ message: "Code re-sent." })),
    verifyEmail: vi.fn((email: string, code: string) => code === "123456" ? Promise.resolve(MEMBER)
      : Promise.reject(new actual.APIError(400, "Bad Request", "That code is wrong or has expired. Request a new one."))),
    continueAsGuest: vi.fn(() => Promise.resolve(GUEST)),
  };
});

import { continueAsGuest, forgotPassword, getAuthOptions, login, register, resendCode, resetPassword, verifyEmail } from "@/lib/api";

beforeEach(() => {
  vi.clearAllMocks();
  nav.search = new URLSearchParams();
  fake.options = { self_signup: true, password_recovery: true, guest_access: true, email_delivery: "smtp", guest_can_edit: true };
});

describe("sign-in page", () => {
  it("hides sign-up and guest access when the server does not offer them", async () => {
    fake.options = { self_signup: false, password_recovery: false, guest_access: false, email_delivery: "disabled", guest_can_edit: true };
    render(<LoginPage />);
    expect(await screen.findByRole("button", { name: "Sign in" })).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole("button", { name: "Create an account" })).not.toBeInTheDocument());
    expect(screen.queryByRole("button", { name: "Try the demo" })).not.toBeInTheDocument();
  });

  it("explains disabled delivery and keeps the demo available", async () => {
    fake.options.email_delivery = "disabled";
    render(<LoginPage />);
    expect(await screen.findByText(/New accounts are unavailable/)).toBeInTheDocument();
    expect(screen.getByText(/Password recovery is unavailable/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Forgot password?" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Create an account" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "I have a verification code" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Try the demo" })).toBeEnabled();
  });

  it("keeps a demo path when email is simulated without promising real mail", async () => {
    fake.options.email_delivery = "mock";
    render(<LoginPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Create an account" }));
    expect(screen.getByText(/No code will arrive/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "sam@example.com" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "a-long-password-1" } });
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Create account" })));
    expect(screen.queryByText(/API server|terminal|on its way|Check your email/i)).not.toBeInTheDocument();
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Try the demo" })));
    expect(auth.signedIn).toHaveBeenCalledWith(GUEST);
  });

  it("starts the demo on Today even if a previous session expired on a private lead", async () => {
    nav.search = new URLSearchParams("next=/leads/old-id");
    render(<LoginPage />);

    const guestButton = await screen.findByRole("button", { name: "Try the demo" });
    expect(screen.getByText(/10 fictional companies/)).toBeInTheDocument();
    await act(async () => fireEvent.click(guestButton));
    expect(continueAsGuest).toHaveBeenCalledOnce();
    expect(auth.signedIn).toHaveBeenCalledWith(GUEST);
    expect(nav.replace).toHaveBeenCalledWith("/");
  });

  it("can recover from unavailable sign-in options without reloading", async () => {
    vi.mocked(getAuthOptions).mockRejectedValueOnce(new Error("offline"));
    render(<LoginPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("button", { name: "Try the demo" })).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("says when guests are read-only on this server", async () => {
    fake.options = { ...fake.options, guest_can_edit: false };
    render(<LoginPage />);
    expect(await screen.findByText(/cannot change data on this server/)).toBeInTheDocument();
  });

  it("creates an account, then signs in only after the emailed code", async () => {
    render(<LoginPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Create an account" }));
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "sam@example.com" } });
    fireEvent.change(screen.getByLabelText(/^Password/), { target: { value: "a-long-password-1" } });
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Create account" })));
    expect(register).toHaveBeenCalledWith("sam@example.com", "a-long-password-1");

    expect(screen.getByText("Check your email")).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("6-digit code");
    expect(screen.queryByText(/API server/)).not.toBeInTheDocument();
    expect(screen.getByLabelText("Verification code")).toHaveFocus();
    const verify = screen.getByRole("button", { name: "Verify and continue" });
    expect(verify).toBeDisabled();
    expect(screen.getByRole("button", { name: /Resend code in/ })).toBeDisabled();

    fireEvent.change(screen.getByLabelText("Verification code"), { target: { value: "99-99-99" } });
    expect(screen.getByLabelText("Verification code")).toHaveValue("999999");
    await act(async () => fireEvent.click(verify));
    expect(screen.getByRole("alert")).toHaveTextContent("wrong or has expired");
    expect(auth.signedIn).not.toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText("Verification code"), { target: { value: "123456" } });
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Verify and continue" })));
    expect(verifyEmail).toHaveBeenLastCalledWith("sam@example.com", "123456");
    expect(auth.signedIn).toHaveBeenCalledWith(MEMBER);
    expect(nav.replace).toHaveBeenCalledWith("/");
  });

  it("re-sends a code only after the countdown", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      render(<LoginPage />);
      fireEvent.click(await screen.findByRole("button", { name: "Create an account" }));
      fireEvent.change(screen.getByLabelText("Email"), { target: { value: "sam@example.com" } });
      fireEvent.change(screen.getByLabelText(/^Password/), { target: { value: "a-long-password-1" } });
      await act(async () => fireEvent.click(screen.getByRole("button", { name: "Create account" })));
      expect(screen.getByRole("button", { name: /Resend code in 60s/ })).toBeDisabled();
      for (let second = 0; second < 60; second += 1) {
        await act(async () => { await vi.advanceTimersByTimeAsync(1_000); });
      }
      await act(async () => fireEvent.click(screen.getByRole("button", { name: "Resend code" })));
      expect(resendCode).toHaveBeenCalledWith("sam@example.com");
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("password recovery", () => {
  it("works with signup closed and requires a fresh sign-in after resetting", async () => {
    fake.options.self_signup = false;
    render(<LoginPage />);
    fireEvent.change(screen.getByLabelText("Email or username"), { target: { value: MEMBER.username } });
    fireEvent.click(await screen.findByRole("button", { name: "Forgot password?" }));
    expect(screen.getByLabelText("Email")).toHaveValue(MEMBER.username);
    expect(screen.getByLabelText("Email")).toHaveFocus();
    expect(screen.getByRole("button", { name: "Try the demo" })).toBeEnabled();
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Send reset code" })));
    expect(forgotPassword).toHaveBeenCalledWith(MEMBER.username);
    expect(screen.getByRole("status")).toHaveTextContent(/If this email has a verified account/);
    expect(screen.getByLabelText("Reset code")).toHaveFocus();
    expect(screen.getByLabelText("New password")).toHaveAttribute("minlength", "12");
    expect(screen.getByRole("button", { name: /Resend code in/ })).toBeDisabled();
    const reset = screen.getByRole("button", { name: "Reset password" });
    expect(reset).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Reset code"), { target: { value: "012-345" } });
    fireEvent.change(screen.getByLabelText("New password"), { target: { value: "new-password-1" } });
    await act(async () => fireEvent.click(reset));
    expect(resetPassword).toHaveBeenCalledWith(MEMBER.username, "012345", "new-password-1");
    expect(screen.getByRole("status")).toHaveTextContent("Sign in with your new password");
    expect(auth.signedIn).not.toHaveBeenCalled();
    expect(login).not.toHaveBeenCalled();
    expect(screen.getByLabelText("Email or username")).toHaveValue(MEMBER.username);
    expect(screen.getByLabelText("Password")).toHaveValue("");
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "new-password-1" } });
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Sign in" })));
    expect(login).toHaveBeenCalledWith(MEMBER.username, "new-password-1");
    expect(auth.signedIn).toHaveBeenCalledWith(MEMBER);
  });

  it("lets someone with an expired code request a new reset code and return to sign-in", async () => {
    render(<LoginPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Forgot password?" }));
    fireEvent.click(screen.getByRole("button", { name: "I have a reset code" }));
    expect(screen.getByRole("button", { name: "Resend code" })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: MEMBER.username } });
    fireEvent.change(screen.getByLabelText("Reset code"), { target: { value: "999999" } });
    fireEvent.change(screen.getByLabelText("New password"), { target: { value: "new-password-1" } });
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Reset password" })));
    expect(screen.getByRole("alert")).toHaveTextContent("wrong or has expired");
    expect(auth.signedIn).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Try the demo" })).toBeEnabled();
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Resend code" })));
    expect(forgotPassword).toHaveBeenCalledWith(MEMBER.username);
    expect(resendCode).not.toHaveBeenCalled();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Resend code in/ })).toBeDisabled();
    expect(screen.getByLabelText("Reset code")).toHaveValue("");
    expect(screen.getByLabelText("New password")).toHaveValue("new-password-1");
    fireEvent.click(screen.getByRole("button", { name: "Back to sign in" }));
    expect(screen.getByLabelText("Password")).toHaveValue("");
    fireEvent.click(screen.getByRole("button", { name: "I have a verification code" }));
    expect(screen.getByRole("button", { name: "Resend code" })).toBeEnabled();
  });
});
