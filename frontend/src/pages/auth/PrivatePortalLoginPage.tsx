import React, { useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { Lock, ShieldAlert, ShieldCheck } from "lucide-react";
import { api, getApiError } from "../../api/client";
import { useAppStore } from "../../store/useAppStore";
import { BrandLogo } from "../../components/branding/BrandLogo";
import { MfaChallengePanel, type MfaAuthSuccessPayload } from "../../components/auth/MfaChallengePanel";
import { Button, Card, Input, useToast } from "../../components/ui/Primitives";

interface PrivatePortalLoginPageProps {
  portal: "staff" | "admin";
}

function routeRoleDashboard(roles: string[], redirectPath?: string): string {
  if (redirectPath && redirectPath.startsWith("/") && !redirectPath.startsWith("//")) return redirectPath;
  if (roles.includes("COLLEGE_OWNER")) return "/owner";
  if (roles.includes("super_admin") || roles.includes("college_admin")) return "/admin";
  if (roles.includes("canteen_manager")) return "/command-center";
  if (roles.includes("food_safety_inspector")) return "/food-safety";
  if (roles.includes("kitchen_staff")) return "/kitchen";
  if (roles.includes("cashier")) return "/cashier";
  if (roles.includes("pickup_staff")) return "/pickup";
  if (roles.includes("inventory_manager")) return "/inventory";
  return "/";
}

export const PrivatePortalLoginPage: React.FC<PrivatePortalLoginPageProps> = ({ portal }) => {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const { setAuth } = useAppStore();
  const { pushToast } = useToast();
  const redirectParam = searchParams.get("redirect") || undefined;

  const [identifier, setIdentifier] = useState("");
  const [password, setPassword] = useState("");
  const [loading, setLoading] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [mfaChallenge, setMfaChallenge] = useState<{ token: string; setupRequired: boolean } | null>(null);

  const isAdminPortal = portal === "admin";

  const completeSignIn = (data: MfaAuthSuccessPayload) => {
    setAuth(data.access_token, data.refresh_token, data.user);
    setMfaChallenge(null);
    pushToast(`Signed in as ${data.user.full_name}`, "success");
    navigate(routeRoleDashboard(data.user.roles || [], redirectParam), { replace: true });
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setErrorMsg(null);
    setLoading(true);
    try {
      const res = await api.post("/auth/login", {
        identifier: identifier.trim(),
        password: password.trim(),
        portal,
        device_info: typeof navigator !== "undefined" ? `${portal.toUpperCase()}Portal:${navigator.userAgent.slice(0, 100)}` : portal,
      });
      if (res.data.mfa_required && res.data.mfa_challenge_token) {
        setMfaChallenge({
          token: res.data.mfa_challenge_token,
          setupRequired: Boolean(res.data.mfa_setup_required),
        });
        return;
      }
      completeSignIn(res.data);
    } catch (err) {
      const msg = getApiError(err, "Authentication failed. Verify your credentials and access role.");
      setErrorMsg(msg);
      pushToast(msg, "error");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="min-h-screen flex items-center justify-center bg-slate-950 px-4 py-10">
      <Card className="w-full max-w-md overflow-hidden border-slate-800 bg-white shadow-2xl">
        <div
          className={`px-6 py-6 text-white ${
            isAdminPortal
              ? "bg-gradient-to-br from-[#380106] via-[#5d010a] to-[#76010d]"
              : "bg-gradient-to-br from-slate-900 via-slate-800 to-slate-900"
          }`}
        >
          <div className="flex items-center gap-3">
            <BrandLogo size="md" variant="dark" />
            <div>
              <div className="inline-flex items-center gap-1 rounded-full bg-white/15 px-2.5 py-0.5 text-[10px] font-bold uppercase tracking-wider text-amber-100">
                {isAdminPortal ? <ShieldAlert className="h-3 w-3" /> : <Lock className="h-3 w-3" />}
                {isAdminPortal ? "Restricted Admin Access" : "Authorized Staff Access"}
              </div>
              <h1 className="mt-1 text-xl font-extrabold">
                {isAdminPortal ? "Secure Admin & Owner Portal" : "CampusBite Staff Access"}
              </h1>
            </div>
          </div>
          <p className="mt-2.5 text-xs text-white/80">
            {isAdminPortal
              ? "Authorized access for College Owner, Super Admin & Canteen Admin. Multi-factor authentication is enforced for privileged roles."
              : "Authorized access for Manager, Cashier, Kitchen, Inventory, Food Safety & Pickup staff."}
          </p>
        </div>

        <div className="p-6">
          {mfaChallenge ? (
            <MfaChallengePanel
              challengeToken={mfaChallenge.token}
              setupRequired={mfaChallenge.setupRequired}
              onSuccess={completeSignIn}
              onCancel={() => {
                setMfaChallenge(null);
                setPassword("");
              }}
            />
          ) : (
            <form onSubmit={handleSubmit} className="space-y-4">
              {errorMsg && (
                <div className="rounded-xl border border-red-200 bg-red-50 p-3 text-xs font-semibold text-red-800">
                  {errorMsg}
                </div>
              )}
              <div>
                <label htmlFor="private-id" className="mb-1 block text-xs font-bold text-slate-700">
                  Authorized Email
                </label>
                <Input
                  id="private-id"
                  type="email"
                  autoComplete="username"
                  required
                  value={identifier}
                  onChange={(e) => setIdentifier(e.target.value)}
                  placeholder="Enter your authorized email"
                />
              </div>
              <div>
                <label htmlFor="private-pw" className="mb-1 block text-xs font-bold text-slate-700">
                  Password
                </label>
                <Input
                  id="private-pw"
                  type="password"
                  autoComplete="current-password"
                  required
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="••••••••"
                />
              </div>
              <Button type="submit" variant="primary" className="w-full" disabled={loading}>
                <ShieldCheck className="h-4 w-4 mr-1.5" />
                {loading ? "Authenticating..." : "Verify & Sign In"}
              </Button>
              <p className="text-[11px] text-center text-slate-500 pt-1">
                All access attempts are logged and rate-limited. Unauthorized access is prohibited.
              </p>
              <div className="pt-2 text-center text-xs">
                <Link to="/login" className="font-bold text-[#76010d] hover:underline">
                  ← Back to Unified Sign In
                </Link>
              </div>
            </form>
          )}
        </div>
      </Card>
    </div>
  );
};
