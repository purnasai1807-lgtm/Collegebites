import React, { useState } from "react";
import { KeyRound, ShieldCheck } from "lucide-react";
import { api, getApiError } from "../../api/client";
import { useAppStore } from "../../store/useAppStore";
import { Button, Input, Modal, useToast } from "../ui/Primitives";

export const ForcePasswordChangeModal: React.FC = () => {
  const { user, accessToken, refreshToken, setAuth, logout } = useAppStore();
  const { pushToast } = useToast();
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [busy, setBusy] = useState(false);

  const open = Boolean(user && accessToken && user.must_change_password);
  if (!open || !user || !accessToken || !refreshToken) return null;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (newPassword.length < 8) {
      pushToast("New password must be at least 8 characters long.", "error");
      return;
    }
    if (newPassword !== confirmPassword) {
      pushToast("New passwords do not match.", "error");
      return;
    }
    setBusy(true);
    try {
      await api.post("/auth/change-password", {
        current_password: currentPassword,
        new_password: newPassword,
      });
      setAuth(accessToken, refreshToken, { ...user, must_change_password: false });
      setCurrentPassword("");
      setNewPassword("");
      setConfirmPassword("");
      pushToast("Password updated! Other active sessions have been signed out.", "success");
    } catch (err) {
      pushToast(getApiError(err, "Unable to update password"), "error");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal open={open} onClose={() => {}} title="Set Your Personal Password">
      <form onSubmit={handleSubmit} className="space-y-4 text-xs">
        <div className="flex items-start gap-2.5 rounded-xl border border-amber-200 bg-amber-50 p-3 text-amber-950">
          <ShieldCheck className="h-4 w-4 text-amber-700 shrink-0 mt-0.5" />
          <div>
            <strong>First-Login Security Step:</strong> You signed in with an initial provisioned password for{" "}
            <span className="font-mono font-bold">{user.email}</span>. Please choose a strong personal password (8+
            characters) to continue securely.
          </div>
        </div>

        <div>
          <label htmlFor="force-cur-pw" className="mb-1 block font-bold text-slate-700">
            Current (Initial) Password
          </label>
          <Input
            id="force-cur-pw"
            type="password"
            required
            value={currentPassword}
            onChange={(e) => setCurrentPassword(e.target.value)}
            placeholder="Enter current password"
          />
        </div>

        <div>
          <label htmlFor="force-new-pw" className="mb-1 block font-bold text-slate-700">
            New Password (8+ characters)
          </label>
          <Input
            id="force-new-pw"
            type="password"
            required
            minLength={8}
            value={newPassword}
            onChange={(e) => setNewPassword(e.target.value)}
            placeholder="Enter a strong new password"
          />
        </div>

        <div>
          <label htmlFor="force-confirm-pw" className="mb-1 block font-bold text-slate-700">
            Confirm New Password
          </label>
          <Input
            id="force-confirm-pw"
            type="password"
            required
            minLength={8}
            value={confirmPassword}
            onChange={(e) => setConfirmPassword(e.target.value)}
            placeholder="Re-enter new password"
          />
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
          <Button type="button" variant="outline" size="sm" disabled={busy} onClick={() => logout()}>
            Sign Out
          </Button>
          <Button type="submit" variant="primary" size="sm" disabled={busy}>
            <KeyRound className="h-3.5 w-3.5 mr-1" />
            {busy ? "Updating..." : "Update Password & Continue"}
          </Button>
        </div>
      </form>
    </Modal>
  );
};
