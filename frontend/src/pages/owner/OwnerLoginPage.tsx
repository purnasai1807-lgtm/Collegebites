import React, { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { ArrowLeft, Building2, Eye, EyeOff, Lock, ShieldCheck } from "lucide-react";
import { getApiError, ownerApi } from "../../api/client";
import { BrandLogo } from "../../components/branding/BrandLogo";
import { MfaChallengePanel, type MfaAuthSuccessPayload } from "../../components/auth/MfaChallengePanel";
import { Button, Card, Input, useToast } from "../../components/ui/Primitives";
import { useAppStore } from "../../store/useAppStore";
import { isCollegeOwnerUser } from "./OwnerFormatters";

export const OwnerLoginPage: React.FC = () => {
  const navigate = useNavigate();
  const { pushToast } = useToast();
  const { user, setAuth } = useAppStore();

  const [identifier, setIdentifier] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [loading, setLoading] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [mfaChallenge, setMfaChallenge] = useState<{ token: string; setupRequired: boolean } | null>(null);

  useEffect(() => {
    if (isCollegeOwnerUser(user)) {
      navigate("/owner", { replace: true });
    }
  }, [user, navigate]);

  const finishOwnerLogin = (data: MfaAuthSuccessPayload) => {
    setAuth(data.access_token, data.refresh_token, data.user);
    setMfaChallenge(null);
    pushToast(`Welcome, ${data.user.full_name}`, "success");
    navigate("/owner", { replace: true });
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setErrorMsg(null);
    setLoading(true);
    try {
      const res = await ownerApi.post("/auth/login", {
        identifier: identifier.trim(),
        password: password.trim(),
        portal: "owner",
        device_info: typeof navigator !== "undefined" ? `OwnerPortal:${navigator.userAgent.slice(0, 120)}` : "OwnerPortal",
      });
      if (res.data.mfa_required && res.data.mfa_challenge_token) {
        setMfaChallenge({
          token: res.data.mfa_challenge_token,
          setupRequired: Boolean(res.data.mfa_setup_required),
        });
        return;
      }
      finishOwnerLogin(res.data);
    } catch (err) {
      const msg = getApiError(err, "Unable to sign in. Please verify your owner credentials.");
      setErrorMsg(msg);
      pushToast(msg, "error");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="min-h-screen w-full overflow-x-hidden bg-[#fdf8f0] flex flex-col justify-between px-4 py-6 sm:py-10">
      <div className="mx-auto w-full max-w-md my-auto">
        <div className="mb-4">
          <Link
            to="/login"
            className="inline-flex items-center gap-1.5 rounded-lg px-2 py-1.5 text-xs font-bold text-slate-600 transition hover:bg-white hover:text-[#76010d]"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            Back to Standard Sign In
          </Link>
        </div>

        <Card className="overflow-hidden border-[#76010d]/15 shadow-lg">
          <div className="bg-gradient-to-br from-[#380106] via-[#5d010a] to-[#76010d] px-6 py-6 text-white">
            <div className="flex items-center gap-3.5">
              <BrandLogo size="md" variant="dark" />
              <div className="min-w-0">
                <div className="inline-flex items-center gap-1 rounded-full bg-white/15 px-2.5 py-0.5 text-[10px] font-bold uppercase tracking-wider text-[#fdedce]">
                  <Building2 className="h-3 w-3" /> College Management
                </div>
                <h1 className="mt-1 text-xl font-extrabold tracking-tight text-white">
                  College Owner Login
                </h1>
              </div>
            </div>
            <p className="mt-3 text-xs leading-relaxed text-[#fdedce]/90">
              Sign in to view verified cafeteria sales, order trends, item performance, and payment summaries in real time.
            </p>
          </div>

          <div className="p-6 sm:p-7">
            {mfaChallenge ? (
              <MfaChallengePanel
                challengeToken={mfaChallenge.token}
                setupRequired={mfaChallenge.setupRequired}
                onSuccess={finishOwnerLogin}
                onCancel={() => {
                  setMfaChallenge(null);
                  setPassword("");
                }}
              />
            ) : (
            <form onSubmit={handleSubmit} className="space-y-4">
              <div>
                <label htmlFor="owner-identifier" className="mb-1.5 block text-xs font-bold text-slate-700">
                  Owner Email or Mobile Number
                </label>
                <Input
                  id="owner-identifier"
                  type="text"
                  autoComplete="username"
                  required
                  value={identifier}
                  onChange={(e) => setIdentifier(e.target.value)}
                  placeholder="owner@college.edu"
                  className="h-11 text-sm"
                />
              </div>

              <div>
                <label htmlFor="owner-password" className="mb-1.5 block text-xs font-bold text-slate-700">
                  Password
                </label>
                <div className="relative">
                  <Input
                    id="owner-password"
                    type={showPassword ? "text" : "password"}
                    autoComplete="current-password"
                    required
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder="Enter your password"
                    className="h-11 pr-11 text-sm"
                  />
                  <button
                    type="button"
                    onClick={() => setShowPassword((v) => !v)}
                    aria-label={showPassword ? "Hide password" : "Show password"}
                    className="absolute right-2 top-1/2 -translate-y-1/2 inline-flex h-8 w-8 items-center justify-center rounded-lg text-slate-400 hover:bg-slate-100 hover:text-slate-700"
                  >
                    {showPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                  </button>
                </div>
              </div>

              {errorMsg && (
                <div
                  role="alert"
                  className="rounded-xl border border-red-200 bg-red-50 px-3.5 py-2.5 text-xs font-semibold text-red-700"
                >
                  {errorMsg}
                </div>
              )}

              <Button
                type="submit"
                variant="primary"
                disabled={loading}
                className="h-12 w-full text-sm font-extrabold shadow-sm"
              >
                <Lock className="h-4 w-4" />
                {loading ? "Signing In..." : "Sign In to Owner Dashboard"}
              </Button>
            </form>
            )}

            <div className="mt-5 flex items-start gap-2.5 rounded-xl border border-slate-200 bg-slate-50 px-3.5 py-3 text-[11px] leading-relaxed text-slate-600">
              <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-[#76010d]" />
              <div>
                <strong className="text-slate-800">Restricted Read-Only Access.</strong> College Owner accounts are created and managed exclusively by the Super Admin. Public registration is disabled.
              </div>
            </div>
          </div>
        </Card>
      </div>

      <div className="mt-6 text-center text-[11px] font-medium text-slate-400">
        CollegeBites Executive Analytics • Asia/Kolkata (IST)
      </div>
    </div>
  );
};
