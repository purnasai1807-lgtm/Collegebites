import React, { useEffect, useState } from "react";
import { CheckCircle2, KeyRound, Mail, RefreshCw } from "lucide-react";
import { api, getApiError } from "../../api/client";
import { Badge, Button, Input, useToast } from "../ui/Primitives";

export interface EmailOtpStatus {
  configured: boolean;
  provider: string | null;
  backup_providers_count?: number;
  expiry_minutes: number;
  max_attempts: number;
  resend_cooldown_seconds: number;
}

export const useEmailOtpStatus = (): EmailOtpStatus | null => {
  const [status, setStatus] = useState<EmailOtpStatus | null>(null);
  useEffect(() => {
    let active = true;
    api
      .get<EmailOtpStatus>("/auth/email-otp/status")
      .then((res) => {
        if (active) setStatus(res.data);
      })
      .catch(() => {
        if (active) setStatus(null);
      });
    return () => {
      active = false;
    };
  }, []);
  return status;
};

const isValidEmail = (value: string): boolean => /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value.trim());

interface RegisterEmailOtpBoxProps {
  email: string;
  otpStatus: EmailOtpStatus | null;
  verifiedToken: string | null;
  onVerified: (token: string, verifiedEmail: string) => void;
  onResetVerification: () => void;
}

export const RegisterEmailOtpBox: React.FC<RegisterEmailOtpBoxProps> = ({
  email,
  otpStatus,
  verifiedToken,
  onVerified,
  onResetVerification,
}) => {
  const { pushToast } = useToast();
  const [otpSent, setOtpSent] = useState(false);
  const [otpCode, setOtpCode] = useState("");
  const [cooldown, setCooldown] = useState(0);
  const [sending, setSending] = useState(false);
  const [verifying, setVerifying] = useState(false);
  const [feedback, setFeedback] = useState<{ kind: "info" | "error" | "success"; text: string } | null>(null);
  const [sentEmail, setSentEmail] = useState("");

  useEffect(() => {
    if (cooldown <= 0) return;
    const timer = window.setInterval(() => {
      setCooldown((prev) => (prev <= 1 ? 0 : prev - 1));
    }, 1000);
    return () => window.clearInterval(timer);
  }, [cooldown]);

  useEffect(() => {
    const norm = email.trim().toLowerCase();
    if (sentEmail && norm !== sentEmail) {
      setOtpSent(false);
      setOtpCode("");
      setFeedback(null);
      setSentEmail("");
      onResetVerification();
    }
  }, [email, sentEmail, onResetVerification]);

  const trimmedEmail = email.trim();
  if (!trimmedEmail) return null;

  if (otpStatus && !otpStatus.configured) {
    return (
      <div className="rounded-xl border border-amber-200 bg-amber-50/70 px-3 py-2 text-[11px] text-amber-900 flex items-start gap-2">
        <Mail className="h-3.5 w-3.5 shrink-0 mt-0.5 text-amber-700" />
        <span>Email verification OTP is pending Brevo API configuration on this server. You can still create your account.</span>
      </div>
    );
  }

  if (verifiedToken) {
    return (
      <div className="rounded-xl border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-900 flex items-center justify-between gap-2">
        <span className="inline-flex items-center gap-1.5 font-bold">
          <CheckCircle2 className="h-4 w-4 text-emerald-600 shrink-0" />
          Email verified ({trimmedEmail})
        </span>
        <Badge tone="green">Verified</Badge>
      </div>
    );
  }

  const handleSend = async () => {
    if (!isValidEmail(trimmedEmail)) {
      setFeedback({ kind: "error", text: "Enter a valid email address before requesting an OTP." });
      return;
    }
    setSending(true);
    setFeedback(null);
    try {
      const res = await api.post("/auth/email-otp/send", {
        email: trimmedEmail,
        purpose: "register_verify",
      });
      if (res.data.configured === false) {
        setFeedback({ kind: "info", text: res.data.message || "Email OTP delivery is pending server configuration." });
        return;
      }
      setSentEmail(trimmedEmail.toLowerCase());
      setOtpSent(true);
      setCooldown(Number(res.data.resend_cooldown_seconds || otpStatus?.resend_cooldown_seconds || 60));
      setFeedback({
        kind: "success",
        text: `6-digit code sent. Valid for ${res.data.expires_in_minutes || 5} minutes.`,
      });
      pushToast("Verification OTP sent to your email.", "success");
    } catch (err) {
      const msg = getApiError(err, "Unable to send verification code.");
      setFeedback({ kind: "error", text: msg });
      const waitMatch = msg.match(/wait\s+(\d+)\s+second/i);
      if (waitMatch) setCooldown(Number(waitMatch[1]));
    } finally {
      setSending(false);
    }
  };

  const handleVerify = async () => {
    const clean = otpCode.replace(/\D/g, "").slice(0, 6);
    if (clean.length !== 6) {
      setFeedback({ kind: "error", text: "Please enter the 6-digit code from your email." });
      return;
    }
    setVerifying(true);
    setFeedback(null);
    try {
      const res = await api.post("/auth/email-otp/verify", {
        email: trimmedEmail,
        purpose: "register_verify",
        otp_code: clean,
      });
      if (res.data.verified && res.data.verification_token) {
        onVerified(res.data.verification_token, trimmedEmail.toLowerCase());
        setFeedback({ kind: "success", text: "Email verified successfully!" });
        pushToast("Email verified!", "success");
      }
    } catch (err) {
      setFeedback({ kind: "error", text: getApiError(err, "Invalid verification code.") });
    } finally {
      setVerifying(false);
    }
  };

  return (
    <div className="rounded-xl border border-[#76010d]/20 bg-[#fdf8f0] p-3 space-y-2.5 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="font-bold text-[#380106] inline-flex items-center gap-1.5">
          <Mail className="h-3.5 w-3.5 text-[#76010d]" />
          Verify Email with OTP (Optional)
        </span>
        <Button
          type="button"
          size="sm"
          variant={otpSent ? "outline" : "primary"}
          disabled={sending || cooldown > 0 || !isValidEmail(trimmedEmail)}
          onClick={handleSend}
        >
          {sending ? (
            "Sending..."
          ) : cooldown > 0 ? (
            `Resend in ${cooldown}s`
          ) : otpSent ? (
            <>
              <RefreshCw className="h-3 w-3" /> Resend OTP
            </>
          ) : (
            "Send OTP"
          )}
        </Button>
      </div>

      {otpSent && (
        <div className="flex flex-col sm:flex-row gap-2">
          <Input
            aria-label="6-digit email verification code"
            inputMode="numeric"
            autoComplete="one-time-code"
            maxLength={6}
            value={otpCode}
            onChange={(e) => setOtpCode(e.target.value.replace(/\D/g, "").slice(0, 6))}
            placeholder="000000"
            className="font-mono tracking-[0.35em] text-center bg-white"
          />
          <Button
            type="button"
            size="sm"
            variant="success"
            disabled={verifying || otpCode.length !== 6}
            onClick={handleVerify}
            className="sm:w-auto w-full shrink-0"
          >
            {verifying ? "Verifying..." : "Verify OTP"}
          </Button>
        </div>
      )}

      {feedback && (
        <div
          className={`rounded-lg px-2.5 py-1.5 text-[11px] font-medium ${
            feedback.kind === "error"
              ? /limit reached/i.test(feedback.text)
                ? "bg-amber-50 text-amber-900 border border-amber-200"
                : "bg-red-50 text-red-700 border border-red-200"
              : feedback.kind === "success"
                ? "bg-emerald-50 text-emerald-800 border border-emerald-200"
                : "bg-white text-slate-700 border border-slate-200"
          }`}
        >
          {feedback.text}
        </div>
      )}
    </div>
  );
};

interface PasswordResetOtpPanelProps {
  initialEmail: string;
  otpStatus: EmailOtpStatus | null;
  onSuccess: () => void;
}

export const PasswordResetOtpPanel: React.FC<PasswordResetOtpPanelProps> = ({
  initialEmail,
  otpStatus,
  onSuccess,
}) => {
  const { pushToast } = useToast();
  const [email, setEmail] = useState(initialEmail);
  const [otpCode, setOtpCode] = useState("");
  const [verificationToken, setVerificationToken] = useState<string | null>(null);
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [step, setStep] = useState<"request" | "verify" | "reset">("request");
  const [cooldown, setCooldown] = useState(0);
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<{ kind: "info" | "error" | "success"; text: string } | null>(null);

  useEffect(() => {
    if (cooldown <= 0) return;
    const timer = window.setInterval(() => {
      setCooldown((prev) => (prev <= 1 ? 0 : prev - 1));
    }, 1000);
    return () => window.clearInterval(timer);
  }, [cooldown]);

  const trimmedEmail = email.trim();

  const handleSendOtp = async () => {
    if (!isValidEmail(trimmedEmail)) {
      setFeedback({ kind: "error", text: "Please enter a valid registered email address." });
      return;
    }
    setBusy(true);
    setFeedback(null);
    try {
      const res = await api.post("/auth/email-otp/send", {
        email: trimmedEmail,
        purpose: "password_reset",
      });
      if (res.data.configured === false) {
        setFeedback({
          kind: "info",
          text: res.data.message || "Email OTP delivery is not configured yet. Please use a reset link token or contact admin.",
        });
        return;
      }
      setStep("verify");
      setVerificationToken(null);
      setCooldown(Number(res.data.resend_cooldown_seconds || otpStatus?.resend_cooldown_seconds || 60));
      setFeedback({
        kind: "success",
        text: res.data.message || "If an active account matches this email, a 6-digit code has been sent.",
      });
      pushToast("If registered, a verification code was sent to your email.", "info");
    } catch (err) {
      const msg = getApiError(err, "Unable to send reset code.");
      setFeedback({ kind: "error", text: msg });
      const waitMatch = msg.match(/wait\s+(\d+)\s+second/i);
      if (waitMatch) setCooldown(Number(waitMatch[1]));
    } finally {
      setBusy(false);
    }
  };

  const handleVerifyOtp = async () => {
    const clean = otpCode.replace(/\D/g, "").slice(0, 6);
    if (clean.length !== 6) {
      setFeedback({ kind: "error", text: "Enter the 6-digit code sent to your email." });
      return;
    }
    setBusy(true);
    setFeedback(null);
    try {
      const res = await api.post("/auth/email-otp/verify", {
        email: trimmedEmail,
        purpose: "password_reset",
        otp_code: clean,
      });
      if (res.data.verified && res.data.verification_token) {
        setVerificationToken(res.data.verification_token);
        setStep("reset");
        setFeedback({ kind: "success", text: "Code verified! Enter your new password below." });
      }
    } catch (err) {
      setFeedback({ kind: "error", text: getApiError(err, "Invalid or expired verification code.") });
    } finally {
      setBusy(false);
    }
  };

  const handleConfirmReset = async () => {
    if (newPassword.length < 8) {
      setFeedback({ kind: "error", text: "Password must be at least 8 characters long." });
      return;
    }
    if (newPassword !== confirmPassword) {
      setFeedback({ kind: "error", text: "Passwords do not match." });
      return;
    }
    setBusy(true);
    setFeedback(null);
    try {
      await api.post("/auth/email-otp/password-reset/confirm", {
        email: trimmedEmail,
        verification_token: verificationToken,
        new_password: newPassword,
      });
      pushToast("Password updated! Sign in with your new password.", "success");
      setStep("request");
      setOtpCode("");
      setVerificationToken(null);
      setNewPassword("");
      setConfirmPassword("");
      onSuccess();
    } catch (err) {
      setFeedback({ kind: "error", text: getApiError(err, "Unable to reset password.") });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-2.5">
      {otpStatus && !otpStatus.configured && (
        <div className="rounded-lg border border-amber-200 bg-amber-50 px-2.5 py-2 text-[11px] text-amber-900">
          Email OTP delivery is pending server email configuration. You can still use a signed reset link token below or contact a campus administrator.
        </div>
      )}

      <div className="flex flex-col sm:flex-row gap-2">
        <Input
          aria-label="Registered email for OTP password reset"
          type="email"
          value={email}
          disabled={step === "reset"}
          onChange={(e) => {
            setEmail(e.target.value);
            if (step !== "request") {
              setStep("request");
              setVerificationToken(null);
            }
          }}
          placeholder="Registered email address"
          className="bg-white"
        />
        <Button
          type="button"
          size="sm"
          variant={step === "request" ? "primary" : "outline"}
          disabled={busy || cooldown > 0 || !isValidEmail(trimmedEmail) || step === "reset"}
          onClick={handleSendOtp}
          className="sm:w-auto w-full shrink-0"
        >
          {busy && step === "request"
            ? "Sending..."
            : cooldown > 0
              ? `Resend in ${cooldown}s`
              : step === "verify"
                ? "Resend OTP"
                : "Send OTP"}
        </Button>
      </div>

      {step === "verify" && (
        <div className="space-y-2">
          <div className="flex flex-col sm:flex-row gap-2">
            <Input
              aria-label="6-digit password reset code"
              inputMode="numeric"
              autoComplete="one-time-code"
              maxLength={6}
              value={otpCode}
              onChange={(e) => setOtpCode(e.target.value.replace(/\D/g, "").slice(0, 6))}
              placeholder="Enter 6-digit OTP"
              className="font-mono tracking-[0.3em] text-center bg-white"
            />
            <Button
              type="button"
              size="sm"
              variant="primary"
              disabled={busy || otpCode.length !== 6}
              onClick={handleVerifyOtp}
              className="sm:w-auto w-full shrink-0"
            >
              {busy ? "Checking..." : "Verify Code"}
            </Button>
          </div>
          <p className="text-[11px] text-slate-500">
            Codes expire in {otpStatus?.expiry_minutes || 5} minutes (max {otpStatus?.max_attempts || 5} attempts).
          </p>
        </div>
      )}

      {step === "reset" && (
        <div className="space-y-2">
          <div className="inline-flex items-center gap-1.5 text-[11px] font-bold text-emerald-700">
            <CheckCircle2 className="h-3.5 w-3.5" /> OTP Verified — set a new password
          </div>
          <Input
            aria-label="New password via OTP"
            type="password"
            minLength={8}
            value={newPassword}
            onChange={(e) => setNewPassword(e.target.value)}
            placeholder="New password (8+ chars)"
            className="bg-white"
          />
          <Input
            aria-label="Confirm new password via OTP"
            type="password"
            minLength={8}
            value={confirmPassword}
            onChange={(e) => setConfirmPassword(e.target.value)}
            placeholder="Confirm new password"
            className="bg-white"
          />
          <Button
            type="button"
            size="sm"
            variant="primary"
            className="w-full"
            disabled={busy || newPassword.length < 8 || confirmPassword.length < 8}
            onClick={handleConfirmReset}
          >
            <KeyRound className="h-3.5 w-3.5" />
            {busy ? "Resetting Password..." : "Reset Password"}
          </Button>
        </div>
      )}

      {feedback && (
        <div
          className={`rounded-lg px-2.5 py-1.5 text-[11px] font-medium ${
            feedback.kind === "error"
              ? /limit reached/i.test(feedback.text)
                ? "bg-amber-50 text-amber-900 border border-amber-200"
                : "bg-red-50 text-red-700 border border-red-200"
              : feedback.kind === "success"
                ? "bg-emerald-50 text-emerald-800 border border-emerald-200"
                : "bg-white text-slate-700 border border-slate-200"
          }`}
        >
          {feedback.text}
        </div>
      )}
    </div>
  );
};
