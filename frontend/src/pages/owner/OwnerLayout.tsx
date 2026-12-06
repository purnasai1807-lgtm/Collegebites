import React from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, BarChart3, LayoutDashboard, LogOut, RefreshCw } from "lucide-react";
import { ownerApi } from "../../api/client";
import { BrandLogo } from "../../components/branding/BrandLogo";
import { cn, useToast } from "../../components/ui/Primitives";
import { useAppStore } from "../../store/useAppStore";

interface OwnerLayoutProps {
  title: string;
  subtitle?: string;
  backTo?: string;
  onRefresh?: () => void;
  isRefreshing?: boolean;
  children: React.ReactNode;
}

const ICON = { size: 16, strokeWidth: 1.5 } as const;
const FOCUS =
  "focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand-600";

export const OwnerLayout: React.FC<OwnerLayoutProps> = ({
  title,
  subtitle,
  backTo,
  onRefresh,
  isRefreshing = false,
  children,
}) => {
  const location = useLocation();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { pushToast } = useToast();
  const { user, logout } = useAppStore();

  const isDetailed = location.pathname.startsWith("/owner/analytics");

  const handleLogout = async () => {
    try {
      await ownerApi.post("/auth/logout");
    } catch {
      // Clear local session even if server token already expired
    }
    logout();
    qc.clear();
    pushToast("Signed out", "info");
    navigate("/login", { replace: true });
  };

  const desktopLink = (active: boolean) =>
    cn(
      "inline-flex h-10 items-center gap-2 rounded-lg px-3 text-sm font-medium transition-colors",
      FOCUS,
      active
        ? "bg-neutral-100 text-neutral-900"
        : "text-neutral-600 hover:bg-neutral-100 hover:text-neutral-900"
    );

  const mobileLink = (active: boolean) =>
    cn(
      "flex flex-col items-center justify-center gap-1 py-3 text-xs font-medium transition-colors",
      FOCUS,
      active ? "text-neutral-900" : "text-neutral-500"
    );

  const iconButton = cn(
    "inline-flex h-10 w-10 items-center justify-center rounded-lg border border-neutral-200 bg-white text-neutral-600 transition-colors hover:bg-neutral-100 hover:text-neutral-900",
    FOCUS
  );

  return (
    <div className="min-h-screen w-full overflow-x-hidden bg-neutral-50 pb-20 text-neutral-900 md:pb-8">
      <header className="sticky top-0 z-40 border-b border-neutral-200 bg-white">
        <div className="mx-auto flex max-w-5xl items-center justify-between gap-2 px-4 py-3 sm:px-6">
          <div className="flex min-w-0 items-center gap-3">
            {backTo ? (
              <Link to={backTo} aria-label="Back to overview" className={iconButton}>
                <ArrowLeft {...ICON} />
              </Link>
            ) : (
              <BrandLogo size="sm" className="rounded-lg border-neutral-200 bg-white shadow-none" />
            )}
            <div className="min-w-0">
              <div className="truncate text-base font-medium text-neutral-900">{title}</div>
              <div className="truncate text-xs text-neutral-500">
                {subtitle || user?.full_name || "College management"}
              </div>
            </div>
          </div>

          <div className="flex shrink-0 items-center gap-2">
            <nav aria-label="Owner desktop navigation" className="mr-2 hidden items-center gap-1 md:flex">
              <Link to="/owner" aria-current={!isDetailed ? "page" : undefined} className={desktopLink(!isDetailed)}>
                <LayoutDashboard {...ICON} />
                Overview
              </Link>
              <Link
                to="/owner/analytics"
                aria-current={isDetailed ? "page" : undefined}
                className={desktopLink(isDetailed)}
              >
                <BarChart3 {...ICON} />
                Detailed analytics
              </Link>
            </nav>

            {onRefresh && (
              <button
                type="button"
                onClick={onRefresh}
                disabled={isRefreshing}
                aria-label="Refresh analytics"
                title="Refresh"
                className={cn(iconButton, "disabled:opacity-50")}
              >
                <RefreshCw {...ICON} className={isRefreshing ? "animate-spin" : ""} />
              </button>
            )}

            <button
              type="button"
              onClick={handleLogout}
              className={cn(
                "inline-flex h-10 items-center gap-2 rounded-lg border border-neutral-200 bg-white px-3 text-sm font-medium text-neutral-600 transition-colors hover:bg-neutral-100 hover:text-neutral-900",
                FOCUS
              )}
            >
              <LogOut {...ICON} />
              <span className="hidden sm:inline">Sign out</span>
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto w-full max-w-5xl px-4 py-6 sm:px-6">{children}</main>

      <nav
        aria-label="Owner mobile navigation"
        className="fixed inset-x-0 bottom-0 z-40 border-t border-neutral-200 bg-white pb-[env(safe-area-inset-bottom)] md:hidden"
      >
        <div className="mx-auto grid max-w-md grid-cols-2">
          <Link to="/owner" aria-current={!isDetailed ? "page" : undefined} className={mobileLink(!isDetailed)}>
            <LayoutDashboard size={18} strokeWidth={1.5} />
            <span>Overview</span>
          </Link>
          <Link
            to="/owner/analytics"
            aria-current={isDetailed ? "page" : undefined}
            className={mobileLink(isDetailed)}
          >
            <BarChart3 size={18} strokeWidth={1.5} />
            <span>Detailed analytics</span>
          </Link>
        </div>
      </nav>
    </div>
  );
};
