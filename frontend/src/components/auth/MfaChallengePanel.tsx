import React, { useEffect, useState } from "react";
import { QRCodeSVG } from "qrcode.react";
import { CheckCircle2, Copy, KeyRound, ShieldCheck } from "lucide-react";
import { api, getApiError } from "../../api/client";
import type { User } from "../../types";
import { Button, Input, useToast } from "../ui/Primitives";

export interface MfaAuthSuccessPayload {
  access_token: string;
  refresh_token: string;
  user: User;
  recovery_codes?: string[] | null;
}

interface MfaChallengePanelProps {
  challengeToken: string;
  setupRequired: boolean;
  darkSurface?: boolean;
  onSuccess: (payload: MfaAuthSuccessPayload) => void;
  onCancel: () => void;
}

export const MfaChallengePanel: React.FC<MfaChallengePanelProps> = ({
  challengeToken,
  setupRequired,
  darkSurface = false,
  onSuccess,
  onCancel,
}) => {
  const { pushToast } = useToast();
  const [secret, setSecret] = useState("");
  const [otpauthUri, setOtpauthUri] = useState("");
  const [accountEmail, setAccountEmail] = useState("");
  const [code, setCode] = useState("");
  const [recoveryCode, setRecoveryCode] = useState("");
  const [useRecovery, setUseRecovery] = useState(false);
  const [busy, setBusy] = useState(false);
  const [enrolling, setEnrolling] = useState(false);
  const [recoveryCodesShown, setRecoveryCodesShown] = useState<string[] | null>(null);
  const [pendingSuccess, setPendingSuccess] = useState<MfaAuthSuccessPayload | null>(null);

  useEffect(() => {
    if (!setupRequired) return;
    let active = true;
    setEnrolling(true);
    api
      .post("/auth/mfa/enroll", { mfa_challenge_token: challengeToken })
      .then((res) => {
        if (!active) return;
        setSecret(res.data.secret);
        setOtpauthUri(res.data.otpauth_uri);
        setAccountEmail(res.data.account_email);
      })
      .catch((err) => {
        if (active) pushToast(getApiError(err, "Unable to initialize authenticator setup"), "error");
      })
      .finally(() => {
        if (active) setEnrolling(false);
      });
    return () => {
      active = false;
    };
  }, [challengeToken, setupRequired, pushToast]);

  const handleConfirmEnrollment = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    try {
      const res = await api.post<MfaAuthSuccessPayload>("/auth/mfa/enroll/confirm", {
        mfa_challenge_token: challengeToken,
        code: code.trim(),
      });
      if (res.data.recovery_codes && res.data.recovery_codes.length > 0) {
        setRecoveryCodesShown(res.data.recovery_codes);
        setPendingSuccess(res.data);
      } else {
        onSuccess(res.data);
      }
    } catch (err) {
      pushToast(getApiError(err, "Invalid authenticator code"), "error");
    } finally {
      setBusy(false);
    }
  };

  const handleVerify = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    try {
      const body = useRecovery
        ? { mfa_challenge_token: challengeToken, recovery_code: recoveryCode.trim() }
        : { mfa_challenge_token: challengeToken, code: code.trim() };
      const res = await api.post<MfaAuthSuccessPayload>("/auth/mfa/verify", body);
      onSuccess(res.data);
    } catch (err) {
      pushToast(getApiError(err, "Verification failed. Check your code."), "error");
    } finally {
      setBusy(false);
    }
  };

  const copyText = (text: string, label: string) => {
    try {
      void navigator.clipboard.writeText(text);
      pushToast(`${label} copied`, "info");
    } catch {
      pushToast("Copy unavailable in this browser", "error");
    }
  };

  const textMuted = darkSurface ? "text-slate-300" : "text-slate-600";
  const textStrong = darkSurface ? "text-white" : "text-slate-900";
  const boxCls = darkSurface
    ? "rounded-xl border border-white/15 bg-white/5 p-3.5"
    : "rounded-xl border border-slate-200 bg-slate-50 p-3.5";

  if (recoveryCodesShown && pendingSuccess) {
    return (
      <div className="space-y-4 text-xs">
        <div className="rounded-xl border border-emerald-300 bg-emerald-50 p-3 text-emerald-950 flex items-start gap-2">
          <CheckCircle2 className="h-4 w-4 text-emerald-600 shrink-0 mt-0.5" />
          <div>
            <strong>MFA Activated!</strong> Save these 8 single-use recovery codes in a safe place. They will{" "}
            <strong>never be shown again</strong>.
          </div>
        </div>
        <div className="grid grid-cols-2 gap-2 rounded-xl border border-slate-200 bg-white p-3 font-mono text-xs font-bold text-slate-900">
          {recoveryCodesShown.map((rc) => (
            <div key={rc} className="rounded bg-slate-100 px-2.5 py-1.5 text-center">
              {rc}
            </div>
          ))}
        </div>
        <div className="flex flex-wrap gap-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => copyText(recoveryCodesShown.join("\n"), "Recovery codes")}
          >
            <Copy className="h-3.5 w-3.5 mr-1" /> Copy All Codes
          </Button>
          <Button
            type="button"
            variant="primary"
            size="sm"
            className="flex-1"
            onClick={() => onSuccess(pendingSuccess)}
          >
            I Saved These Codes — Continue
          </Button>
        </div>
      </div>
    );
  }

  return (
    <div className="space-y-4 text-xs">
      <div className={`flex items-start gap-2.5 ${boxCls}`}>
        <ShieldCheck className="h-5 w-5 text-emerald-500 shrink-0 mt-0.5" />
        <div>
          <div className={`font-extrabold text-sm ${textStrong}`}>
            {setupRequired ? "Enable Multi-Factor Authentication (Required)" : "Two-Step Verification Required"}
          </div>
          <p className={`mt-0.5 ${textMuted}`}>
            {setupRequired
              ? "Scan the QR code below with Google Authenticator, Authy, or Microsoft Authenticator and enter the 6-digit code."
              : "Enter the 6-digit code from your authenticator app to complete privileged sign-in."}
          </p>
        </div>
      </div>

      {setupRequired ? (
        <form onSubmit={handleConfirmEnrollment} className="space-y-3">
          {enrolling ? (
            <div className={`py-6 text-center ${textMuted}`}>Generating secure TOTP authenticator secret...</div>
          ) : (
            otpauthUri && (
              <div className="flex flex-col items-center gap-2 rounded-xl border border-slate-200 bg-white p-4">
                <QRCodeSVG value={otpauthUri} size={168} includeMargin level="M" />
                <a
                  href={otpauthUri}
                  className="inline-flex w-full sm:w-auto items-center justify-center gap-1.5 rounded-lg bg-[#76010d] px-3.5 py-2 text-xs font-bold text-white transition hover:bg-[#5d010a]"
                >
                  <KeyRound className="h-3.5 w-3.5" /> Open in Authenticator App
                </a>
                <div className="text-[11px] text-slate-600 font-semibold text-center break-all">{accountEmail}</div>
                <div className="flex max-w-full flex-wrap items-center justify-center gap-2 rounded-lg bg-slate-100 px-3 py-1 font-mono text-[11px] text-slate-800">
                  <span className="break-all text-center">{secret}</span>
                  <button
                    type="button"
                    onClick={() => copyText(secret, "Setup key")}
                    className="shrink-0 text-[#76010d] hover:underline font-sans font-bold"
                  >
                    Copy
                  </button>
                </div>
              </div>
            )
          )}
          <div>
            <label htmlFor="mfa-enroll-code" className={`mb-1 block font-bold ${textStrong}`}>
              6-Digit Authenticator Code
            </label>
            <Input
              id="mfa-enroll-code"
              inputMode="numeric"
              autoComplete="one-time-code"
              required
              value={code}
              onChange={(e) => setCode(e.target.value)}
              placeholder="123456"
              className="font-mono tracking-widest text-center text-base"
            />
          </div>
          <div className="flex gap-2">
            <Button type="button" variant="outline" size="sm" onClick={onCancel} disabled={busy}>
              Back
            </Button>
            <Button type="submit" variant="primary" size="sm" className="flex-1" disabled={busy || enrolling || code.trim().length < 6}>
              <KeyRound className="h-3.5 w-3.5 mr-1" />
              {busy ? "Verifying..." : "Activate MFA & Sign In"}
            </Button>
          </div>
        </form>
      ) : (
        <form onSubmit={handleVerify} className="space-y-3">
          {!useRecovery ? (
            <div>
              <label htmlFor="mfa-verify-code" className={`mb-1 block font-bold ${textStrong}`}>
                6-Digit Authenticator Code
              </label>
              <Input
                id="mfa-verify-code"
                inputMode="numeric"
                autoComplete="one-time-code"
                required
                value={code}
                onChange={(e) => setCode(e.target.value)}
                placeholder="123456"
                className="font-mono tracking-widest text-center text-base"
              />
            </div>
          ) : (
            <div>
              <label htmlFor="mfa-recovery-code" className={`mb-1 block font-bold ${textStrong}`}>
                Single-Use Recovery Code
              </label>
              <Input
                id="mfa-recovery-code"
                required
                value={recoveryCode}
                onChange={(e) => setRecoveryCode(e.target.value)}
                placeholder="ABCD-1234"
                className="font-mono tracking-wider text-center"
              />
            </div>
          )}
          <div className="flex items-center justify-between">
            <button
              type="button"
              onClick={() => setUseRecovery((v) => !v)}
              className="font-bold text-[#76010d] hover:underline"
            >
              {useRecovery ? "Use authenticator code instead" : "Use a recovery code"}
            </button>
          </div>
          <div className="flex gap-2">
            <Button type="button" variant="outline" size="sm" onClick={onCancel} disabled={busy}>
              Back
            </Button>
            <Button type="submit" variant="primary" size="sm" className="flex-1" disabled={busy}>
              {busy ? "Verifying..." : "Verify & Sign In"}
            </Button>
          </div>
        </form>
      )}
    </div>
  );
};
