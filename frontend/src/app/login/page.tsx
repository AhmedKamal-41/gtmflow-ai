"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useRef, useState } from "react";

import { useAuth } from "@/components/AuthProvider";
import { Button } from "@/components/Button";
import { Card } from "@/components/Card";
import { Icon } from "@/components/Icon";
import {
  APIError,
  type AuthOptions,
  continueAsGuest,
  forgotPassword,
  getAuthOptions,
  login,
  register,
  resendCode,
  resetPassword,
  type SessionInfo,
  verifyEmail,
} from "@/lib/api";

type Mode = "signin" | "signup" | "verify" | "forgot" | "reset";

const RESEND_SECONDS = 60;
const INPUT = "mt-1 w-full rounded-md border border-slate-300 px-3 py-2 text-base sm:text-sm";
const ACTION = "min-h-10 text-sm font-medium text-brand-700 hover:underline disabled:text-slate-500 disabled:no-underline";

function safeNext(value: string | null): string {
  // Only same-site paths: never redirect to another origin after sign-in.
  if (!value || !value.startsWith("/") || value.startsWith("//") || /[\\\u0000- ]/.test(value)) return "/";
  const target = new URL(value, window.location.origin);
  return target.origin === window.location.origin ? target.pathname + target.search + target.hash : "/";
}

function message(error: unknown, fallback: string): string {
  return error instanceof APIError ? (error.detail ?? error.message) : fallback;
}

function LoginForm() {
  const router = useRouter();
  const params = useSearchParams();
  const { signedIn } = useAuth();
  const [options, setOptions] = useState<AuthOptions | null>(null);
  const [optionsFailed, setOptionsFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [mode, setMode] = useState<Mode>("signin");
  const [username, setUsername] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState<"form" | "guest" | "resend" | null>(null);
  const [resendIn, setResendIn] = useState(0);
  const [resendFor, setResendFor] = useState("");
  const emailInput = useRef<HTMLInputElement>(null);
  const codeInput = useRef<HTMLInputElement>(null);
  const signInInput = useRef<HTMLInputElement>(null);
  const previousMode = useRef(mode);
  const codeStep = mode === "verify" || mode === "reset";
  const recovery = mode === "forgot" || mode === "reset";
  const address = email.trim();
  const cooldownKey = `${recovery ? "reset" : "verify"}:${address.toLowerCase()}`;
  const wait = cooldownKey === resendFor ? resendIn : 0;
  const canSignUp = options?.self_signup && options.email_delivery !== "disabled";
  const canRecover = options?.password_recovery && options.email_delivery !== "disabled";
  const simulated = options?.email_delivery === "mock";

  useEffect(() => {
    let active = true;
    setOptionsFailed(false);
    getAuthOptions()
      .then((value) => { if (active) setOptions(value); })
      .catch(() => { if (active) setOptionsFailed(true); });
    return () => { active = false; };
  }, [attempt]);

  useEffect(() => {
    if (resendIn <= 0) return;
    const timer = window.setTimeout(() => setResendIn((s) => s - 1), 1000);
    return () => window.clearTimeout(timer);
  }, [resendIn]);

  useEffect(() => {
    if (previousMode.current === mode) return;
    previousMode.current = mode;
    const first = mode === "signin" ? signInInput : emailInput;
    const target = emailInput.current?.value && codeInput.current ? codeInput : first;
    target.current?.focus();
  }, [mode]);

  function switchTo(next: Mode) {
    if (mode === "signin" && username.includes("@")) setEmail(username.trim());
    if (next === "signin" && address) setUsername(address);
    setMode(next);
    setError(null);
    setNotice(null);
    setPassword("");
    setCode("");
  }

  function finish(info: SessionInfo) {
    setPassword("");
    setCode("");
    signedIn(info);
    // Each new demo has its own lead IDs. A previous session's deep link
    // would point into a different workspace.
    router.replace(info.role === "guest" ? "/" : safeNext(params?.get("next") ?? null));
  }

  async function run(kind: "form" | "guest" | "resend", action: () => Promise<void>, fallback: string) {
    if (busy) return;
    setBusy(kind);
    setError(null);
    setNotice(null);
    try {
      await action();
    } catch (e) {
      setError(message(e, fallback));
    } finally {
      setBusy(null);
    }
  }

  function submitSignIn(event: React.FormEvent) {
    event.preventDefault();
    void run("form", async () => finish(await login(username, password)), "Sign-in failed.");
  }

  function codeSent(sent: { message: string }) {
    setCode("");
    setNotice(simulated ? null : sent.message);
    setResendFor(cooldownKey);
    setResendIn(RESEND_SECONDS);
    codeInput.current?.focus();
  }

  function submitAccount(event: React.FormEvent) {
    event.preventDefault();
    if (mode === "signup" || mode === "forgot") {
      void run("form", async () => {
        const sent = recovery ? await forgotPassword(address) : await register(address, password);
        switchTo(recovery ? "reset" : "verify");
        codeSent(sent);
      }, "We couldn’t send a code. Please try again.");
    } else if (mode === "reset") {
      void run("form", async () => {
        await resetPassword(address, code, password);
        switchTo("signin");
        setNotice("Password reset. Sign in with your new password.");
      }, "We couldn’t reset your password. Please try again.");
    } else {
      void run("form", async () => finish(await verifyEmail(address, code)), "Verification failed. Please try again.");
    }
  }

  function resend() {
    if (!emailInput.current?.reportValidity()) return;
    void run("resend", async () => {
      codeSent(recovery ? await forgotPassword(address) : await resendCode(address));
    }, "We couldn’t resend the code. Please try again.");
  }

  function guest() {
    void run("guest", async () => finish(await continueAsGuest()), "Guest access failed.");
  }

  const alerts = (
    <>
      {notice && <p role="status" className="rounded-md bg-brand-50 px-3 py-2 text-sm text-brand-800">{notice}</p>}
      {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
    </>
  );

  const showDemo = mode === "signin" && options?.guest_access;
  const accountSteps = {
    signup: {
      title: "Create an account", submit: "Create account",
      subtitle: "Confirm your email with a 6-digit code to open a private workspace.",
    },
    verify: {
      title: simulated ? "Verify your email" : "Check your email", submit: "Verify and continue",
      subtitle: "Enter the latest 6-digit code to finish creating your account.",
    },
    forgot: {
      title: "Forgot your password?", submit: "Send reset code",
      subtitle: "Enter the email you used to create your account.",
    },
    reset: {
      title: "Choose a new password", submit: "Reset password",
      subtitle: "Enter your latest 6-digit reset code and a new password.",
    },
  };
  const step = mode === "signin" ? null : accountSteps[mode];
  return (
    <div className={showDemo ? "mx-auto grid max-w-4xl gap-5 md:grid-cols-2" : "mx-auto max-w-sm space-y-4"}>
      {showDemo && (
        <section aria-labelledby="demo-title" className="flex flex-col rounded-2xl bg-slate-900 p-6 text-white shadow-card sm:p-8">
          <div className="mb-4 flex items-center gap-2 text-sm font-medium text-brand-200">
            <Icon name="sparkles" className="h-4 w-4" />
            Interactive demo
          </div>
          <h1 id="demo-title" className="text-2xl font-semibold leading-tight tracking-tight sm:text-3xl">
            Find your best leads and draft the first email.
          </h1>
          <p className="mb-6 mt-3 text-sm leading-6 text-slate-200">
            {options.guest_can_edit
              ? "Explore 10 fictional companies. See why a lead ranks highly, review a draft and try a simulated Slack handoff."
              : "Explore 10 fictional companies and see how the rankings work. Guests can look around but cannot change data on this server."}
          </p>
          <div className="mt-auto space-y-3">
            <Button icon="play" size="lg" onClick={guest} loading={busy === "guest"} disabled={busy !== null} fullWidth>
              {busy === "guest" ? "Preparing your workspace…" : "Try the demo"}
            </Button>
            <p className="text-center text-xs leading-5 text-slate-300">No account needed. No messages leave the demo.</p>
          </div>
        </section>
      )}
      {optionsFailed && (
        <div role="alert" className="rounded-lg border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900">
          We couldn’t load all sign-in options.{" "}
          <button type="button" className="font-semibold underline" onClick={() => setAttempt((n) => n + 1)}>Try again</button>
        </div>
      )}
      {mode === "signin" && (
        <Card title="Sign in" subtitle="Return to your private workspace.">
          <form onSubmit={submitSignIn} className="space-y-3" aria-label="Sign in">
            <label className="block text-sm">
              <span className="text-slate-700">Email or username</span>
              <input ref={signInInput} className={INPUT} autoComplete="username" autoCapitalize="none" value={username}
                onChange={(e) => setUsername(e.target.value)} required />
            </label>
            <label className="block text-sm">
              <span className="text-slate-700">Password</span>
              <input className={INPUT} type="password" autoComplete="current-password" value={password}
                onChange={(e) => setPassword(e.target.value)} required />
            </label>
            {alerts}
            <Button type="submit" variant={showDemo ? "secondary" : "primary"} disabled={busy !== null} loading={busy === "form"} fullWidth>Sign in</Button>
          </form>
          {options && (
            <div className="mt-3 space-y-2 text-center text-sm text-slate-600">
              {canRecover ? (
                <button type="button" disabled={busy !== null} className={ACTION} onClick={() => switchTo("forgot")}>
                  Forgot password?
                </button>
              ) : (
                <p>Password recovery is unavailable.</p>
              )}
              <div className="border-t border-slate-100 pt-2">
                {canSignUp ? (
                  <>
                    <p>
                      New here?{" "}
                      <button type="button" disabled={busy !== null} className={ACTION} onClick={() => switchTo("signup")}>
                        Create an account
                      </button>
                    </p>
                    <button type="button" disabled={busy !== null} className={ACTION} onClick={() => switchTo("verify")}>
                      I have a verification code
                    </button>
                  </>
                ) : (
                  <p>New accounts are unavailable.{showDemo && " You can still try the demo without an account."}</p>
                )}
              </div>
            </div>
          )}
        </Card>
      )}

      {step && (
        <Card title={step.title} subtitle={step.subtitle}>
          <form onSubmit={submitAccount} className="space-y-3" aria-label={mode === "verify" ? "Verify your email" : step.title}>
            {simulated && (
              <p className="rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-900">
                Email is simulated here. No code will arrive in your inbox.
              </p>
            )}
            <label className="block text-sm text-slate-700">
              Email
              <input ref={emailInput} className={INPUT} type="email" autoComplete="email" autoCapitalize="none"
                value={email} readOnly={busy !== null} onChange={(e) => {
                  setEmail(e.target.value);
                  setCode("");
                  setError(null);
                  setNotice(null);
                }} required />
            </label>
            {codeStep && (
              <label className="block text-sm text-slate-700">
                {recovery ? "Reset code" : "Verification code"}
                <input ref={codeInput} className={`${INPUT} tracking-[0.4em]`} inputMode="numeric" autoComplete="one-time-code"
                  pattern="[0-9]{6}" value={code} readOnly={busy !== null}
                  onChange={(e) => setCode(e.target.value.replace(/\D/g, "").slice(0, 6))} required />
              </label>
            )}
            {(mode === "signup" || mode === "reset") && (
              <div>
                <label className="block text-sm text-slate-700">
                  {recovery ? "New password" : "Password"}
                  <input className={INPUT} type="password" autoComplete="new-password" minLength={12} maxLength={256}
                    value={password} readOnly={busy !== null} aria-describedby="password-hint"
                    onChange={(e) => setPassword(e.target.value)} required />
                </label>
                <p id="password-hint" className="mt-1 text-xs text-slate-600">At least 12 characters.</p>
              </div>
            )}
            {alerts}
            <Button type="submit" disabled={busy !== null || (codeStep && code.length !== 6)} loading={busy === "form"} fullWidth>
              {step.submit}
            </Button>
          </form>
          <div className="mt-3 flex flex-wrap items-center justify-between gap-x-3 text-sm">
            {codeStep && (
              <button type="button" className={ACTION}
                onClick={resend} disabled={wait > 0 || busy !== null || !address}>
                {wait > 0 ? `Resend code in ${wait}s` : busy === "resend" ? "Sending…" : "Resend code"}
              </button>
            )}
            {mode === "forgot" && (
              <button type="button" className={ACTION} disabled={busy !== null} onClick={() => switchTo("reset")}>
                I have a reset code
              </button>
            )}
            <button type="button" className={ACTION} disabled={busy !== null} onClick={() => switchTo("signin")}>
              Back to sign in
            </button>
          </div>
          {options?.guest_access && (
            <div className="mt-3 border-t border-slate-100 pt-4">
              <Button variant="secondary" icon="play" onClick={guest} loading={busy === "guest"} disabled={busy !== null} fullWidth>
                Try the demo
              </Button>
            </div>
          )}
        </Card>
      )}
    </div>
  );
}

export default function LoginPage() {
  return (
    <Suspense fallback={null}>
      <LoginForm />
    </Suspense>
  );
}
