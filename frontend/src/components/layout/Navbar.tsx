import React, { useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Bell,
  BellRing,
  LogIn,
  LogOut,
  Menu as MenuIcon,
  ShieldCheck,
  ShoppingBag,
  Smartphone,
  User as UserIcon,
  X as CloseIcon,
} from "lucide-react";
import { api, getApiError } from "../../api/client";
import { useRealtimeSync } from "../../hooks/useRealtimeSync";
import { useAppStore } from "../../store/useAppStore";
import { fetchWithOfflineCache, readOfflineSeed } from "../../utils/offlineSync";
import type { Canteen, CartSummary, CollegeSettings } from "../../types";
import { enableBrowserPushNotifications, playOrderAlertChime, showBrowserNotification } from "../../utils/notifications";
import { usePwaInstall } from "../../utils/pwa";
import { getRoleHomePath, getRoleLabel, isNonCustomerRole } from "../../utils/roleRouting";
import { BrandLogo, COLLEGEBITES_APP_ICON_SRC } from "../branding/BrandLogo";
import { Badge, Button, Modal, crowdBadgeTone, useToast } from "../ui/Primitives";

const navLinkCls = (active: boolean) =>
  `rounded-lg px-2.5 py-1.5 text-xs font-semibold transition-colors ${
    active ? "bg-slate-100 text-[#76010d]" : "text-slate-700 hover:bg-slate-100"
  }`;

export const Navbar: React.FC = () => {
  const location = useLocation();
  if (
    location.pathname.startsWith("/board") ||
    location.pathname.startsWith("/display") ||
    location.pathname.startsWith("/tv") ||
    location.pathname.startsWith("/kiosk") ||
    location.pathname.startsWith("/owner") ||
    location.pathname.startsWith("/staff-access") ||
    location.pathname.startsWith("/secure-admin-access")
  ) {
    return null;
  }
  return <NavbarContent />;
};

const NavbarContent: React.FC = () => {
  const location = useLocation();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { pushToast } = useToast();
  const { user, accessToken, logout, selectedCanteenId, setSelectedCanteen } = useAppStore();
  const [notifOpen, setNotifOpen] = useState(false);
  const [installOpen, setInstallOpen] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [notifPerm, setNotifPerm] = useState<string>(() =>
    typeof window !== "undefined" && "Notification" in window ? Notification.permission : "unsupported"
  );
  const seenNotifIdsRef = useRef<Set<string>>(new Set());
  const seededNotifsRef = useRef(false);
  const pwa = usePwaInstall();

  const handleIncomingNotifications = (list: any[]) => {
    if (!seededNotifsRef.current) {
      for (const n of list) seenNotifIdsRef.current.add(n.id);
      seededNotifsRef.current = true;
      return;
    }
    const freshUnread = list.filter((n) => !n.is_read && !seenNotifIdsRef.current.has(n.id));
    for (const n of list) seenNotifIdsRef.current.add(n.id);
    if (freshUnread.length > 0) {
      const latest = freshUnread[0];
      playOrderAlertChime(latest.event_type === "order_ready" || latest.event_type === "order_delayed");
      pushToast(`${latest.title}: ${latest.message}`, "info");
      const orderNum = latest.metadata_json?.order_number;
      const targetUrl = orderNum
        ? `/orders/${orderNum}`
        : latest.event_type === "kitchen_new_order"
        ? "/kitchen"
        : "/orders";
      void showBrowserNotification(latest.title, latest.message, targetUrl);
      qc.invalidateQueries({ queryKey: ["my-orders"] });
    }
  };

  useEffect(() => {
    seenNotifIdsRef.current.clear();
    seededNotifsRef.current = false;
  }, [user?.id]);

  const { status: notifSyncStatus } = useRealtimeSync<{ notifications?: any[] }>({
    enabled: Boolean(user?.id && accessToken),
    ssePath: user?.id ? "/realtime/notifications/stream" : null,
    wsPath: user?.id ? `/ws/notifications/${user.id}` : null,
    queryKeys: [["notifications-my"], ["my-orders"]],
    onSnapshot: (snap) => {
      if (snap?.notifications) {
        qc.setQueryData(["notifications-my"], snap.notifications);
        handleIncomingNotifications(snap.notifications);
      }
    },
  });

  const collegeSeed = readOfflineSeed<CollegeSettings>("college:settings");
  const { data: college } = useQuery<CollegeSettings>({
    queryKey: ["college-settings"],
    staleTime: 300_000,
    initialData: collegeSeed?.data,
    initialDataUpdatedAt: collegeSeed?.updatedAt,
    queryFn: () => fetchWithOfflineCache("college:settings", async () => (await api.get("/canteens/college")).data),
  });

  const canteensSeed = readOfflineSeed<Canteen[]>("canteens");
  const { data: rawCanteens = [] } = useQuery<Canteen[]>({
    queryKey: ["canteens"],
    staleTime: 30_000,
    initialData: canteensSeed?.data,
    initialDataUpdatedAt: canteensSeed?.updatedAt,
    queryFn: () =>
      fetchWithOfflineCache("canteens", async () => {
        const data = (await api.get("/canteens")).data;
        return Array.isArray(data) ? data : [];
      }),
  });
  const canteens = Array.isArray(rawCanteens) ? rawCanteens : [];

  const activeCanteen = canteens.find((c) => c.id === selectedCanteenId) || canteens[0];
  const isStaffOrAuthRoute = /^\/(admin|command-center|kitchen|inventory|pickup|food-safety|assistant|staff|token-board|cashier|login|register|reset-password)/.test(
    location.pathname
  );

  const { data: cart } = useQuery<CartSummary>({
    queryKey: ["cart", activeCanteen?.id],
    enabled: Boolean(activeCanteen?.id) && !isStaffOrAuthRoute,
    staleTime: 60_000,
    queryFn: async () => (await api.get(`/carts?canteen_id=${activeCanteen!.id}`)).data,
  });

  const { data: notifications = [] } = useQuery<any[]>({
    queryKey: ["notifications-my"],
    enabled: Boolean(user),
    staleTime: 30_000,
    queryFn: async () => {
      const list = (await api.get("/notifications/my")).data;
      handleIncomingNotifications(list);
      return list;
    },
    refetchInterval: () =>
      typeof navigator !== "undefined" && navigator.onLine === false
        ? false
        : notifSyncStatus === "live"
        ? 180_000
        : 60_000,
    refetchIntervalInBackground: false,
  });

  const unreadCount = notifications.filter((n) => !n.is_read).length;
  const cartQty = cart?.items?.reduce((s, i) => s + i.quantity, 0) || 0;
  const isRestrictedRole = Boolean(user && isNonCustomerRole(user.roles));
  const ownHomePath = user ? getRoleHomePath(user.roles) : "/";
  const ownRoleLabel = user ? getRoleLabel(user.roles) : "Student";

  const pathname = location.pathname;
  const isActive = (to: string) => pathname === to || pathname.startsWith(`${to}/`);

  // Close mobile menu on navigation.
  useEffect(() => {
    setMobileOpen(false);
  }, [pathname]);

  const canteenSelect = canteens.length > 0 && (
    <>
      <select
        value={activeCanteen?.id || ""}
        onChange={(e) => setSelectedCanteen(e.target.value)}
        className="bg-transparent text-xs font-bold text-slate-800 focus:outline-none"
        aria-label="Select Canteen"
      >
        {canteens.map((c) => (
          <option key={c.id} value={c.id}>
            {c.name}
          </option>
        ))}
      </select>
      {activeCanteen && (
        <Badge tone={crowdBadgeTone(activeCanteen.crowd_level)}>
          {activeCanteen.crowd_level.replace("_", " ")} • ~{activeCanteen.estimated_wait_minutes}m
        </Badge>
      )}
    </>
  );

  return (
    <>
    <header className="sticky top-0 z-40 border-b border-slate-200 bg-white/95 backdrop-blur-md no-print">
      <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-4 py-3">
        <div className="flex items-center gap-4">
          <Link to={isRestrictedRole ? ownHomePath : "/"} className="flex items-center gap-2.5">
            <BrandLogo size="md" />
            <div>
              <div className="text-lg font-extrabold tracking-tight text-slate-900">CollegeBites</div>
              <div className="text-[11px] font-medium text-slate-500">
                {isRestrictedRole ? `${ownRoleLabel} Workspace` : college?.college_name || "Campus Smart Canteen"}
              </div>
            </div>
          </Link>

          {!isRestrictedRole && canteens.length > 0 && (
            <div className="hidden md:flex items-center gap-2 rounded-xl border border-slate-200 bg-slate-50 px-2.5 py-1.5">
              {canteenSelect}
            </div>
          )}
        </div>

        <nav aria-label="Main navigation" className="hidden md:flex flex-wrap items-center gap-1.5">
          {isRestrictedRole ? (
            <span className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-slate-50 px-3 py-1.5 text-xs font-bold text-slate-800">
              <ShieldCheck className="h-3.5 w-3.5 text-[#76010d]" />
              {ownRoleLabel} Only
            </span>
          ) : (
            <>
              <Link to="/" aria-current={pathname === "/" ? "page" : undefined} className={navLinkCls(pathname === "/")}>
                Menu
              </Link>
              {user && (
                <Link
                  to="/student/dashboard"
                  aria-current={isActive("/student") ? "page" : undefined}
                  className={navLinkCls(isActive("/student"))}
                >
                  Dashboard
                </Link>
              )}
              <Link
                to="/campus-hub"
                aria-current={isActive("/campus-hub") ? "page" : undefined}
                className={`rounded-lg border px-2.5 py-1.5 text-xs font-bold text-[#76010d] transition-colors ${
                  isActive("/campus-hub") ? "bg-[#fdedce] border-[#76010d]/40" : "bg-[#fdf8f0] border-[#76010d]/20 hover:bg-[#fdedce]"
                }`}
              >
                Campus Live &amp; Voice
              </Link>
              <Link to="/orders" aria-current={isActive("/orders") ? "page" : undefined} className={navLinkCls(isActive("/orders"))}>
                {user ? "My Orders & Receipts" : "My Receipts"}
              </Link>
              {user && (
                <Link to="/wallet" aria-current={isActive("/wallet") ? "page" : undefined} className={navLinkCls(isActive("/wallet"))}>
                  Wallet
                </Link>
              )}
              <Link to="/board" aria-current={isActive("/board") ? "page" : undefined} className={navLinkCls(isActive("/board"))}>
                Live Board
              </Link>
              <Link to="/support" aria-current={isActive("/support") ? "page" : undefined} className={navLinkCls(isActive("/support"))}>
                Support
              </Link>
            </>
          )}
        </nav>

        <div className="flex items-center gap-2">
          {!isRestrictedRole && (
            <button
              type="button"
              onClick={() => setMobileOpen((o) => !o)}
              aria-label={mobileOpen ? "Close menu" : "Open menu"}
              aria-expanded={mobileOpen}
              aria-controls="mobile-menu"
              className="md:hidden inline-flex h-9 w-9 items-center justify-center rounded-lg border border-slate-200 text-slate-700 hover:bg-slate-100"
            >
              {mobileOpen ? <CloseIcon className="h-4 w-4" /> : <MenuIcon className="h-4 w-4" />}
            </button>
          )}
          {!isRestrictedRole && !pwa.installed && (
            <Button
              variant="ghost"
              size="sm"
              onClick={async () => {
                const outcome = await pwa.promptInstall();
                if (outcome === "manual") setInstallOpen(true);
              }}
              title="Install CollegeBites Mobile App"
            >
              <Smartphone className="h-4 w-4 text-[#76010d]" />
              <span className="hidden sm:inline">Get App</span>
            </Button>
          )}
          {!isRestrictedRole && (
            <Button variant="outline" size="sm" onClick={() => navigate("/checkout")} className="relative">
              <ShoppingBag className="h-4 w-4 text-[#76010d]" />
              <span>Cart</span>
              {cartQty > 0 && (
                <span className="ml-0.5 rounded-full bg-[#76010d] px-1.5 py-0.5 text-[10px] font-bold text-white">
                  {cartQty}
                </span>
              )}
            </Button>
          )}

          {user ? (
            <>
              <div className="relative">
                <Button variant="ghost" size="sm" onClick={() => setNotifOpen((o) => !o)} className="relative" aria-label="Notifications">
                  <Bell className="h-4 w-4" />
                  {unreadCount > 0 && (
                    <span className="absolute -right-0.5 -top-0.5 h-4 w-4 rounded-full bg-red-600 text-[10px] font-bold text-white flex items-center justify-center">
                      {unreadCount}
                    </span>
                  )}
                </Button>
                {notifOpen && (
                  <div className="fixed right-4 top-16 w-[min(24rem,calc(100vw-2rem))] rounded-2xl border border-slate-200 bg-white p-3 shadow-xl z-50">
                    <div className="flex items-center justify-between border-b border-slate-100 pb-2 mb-2">
                      <span className="text-xs font-extrabold text-slate-900">Notifications ({unreadCount} unread)</span>
                      <div className="flex items-center gap-2">
                        {notifPerm !== "granted" && notifPerm !== "unsupported" && (
                          <button
                            type="button"
                            onClick={async () => {
                              const res = await enableBrowserPushNotifications();
                              setNotifPerm(Notification.permission);
                              if (res.granted) {
                                pushToast("Browser order alerts enabled!", "success");
                              } else {
                                pushToast("Notification permission was not granted.", "info");
                              }
                            }}
                            className="inline-flex items-center gap-1 text-[11px] font-bold text-emerald-700 hover:underline"
                          >
                            <BellRing className="h-3 w-3" /> Push
                          </button>
                        )}
                        {unreadCount > 0 && (
                          <button
                            type="button"
                            onClick={async () => {
                              try {
                                await api.post("/notifications/mark-all-read");
                                qc.invalidateQueries({ queryKey: ["notifications-my"] });
                              } catch (err) {
                                pushToast(getApiError(err), "error");
                              }
                            }}
                            className="text-[11px] font-bold text-slate-600 hover:text-[#76010d]"
                          >
                            Mark all
                          </button>
                        )}
                        {!isRestrictedRole && (
                          <button
                            type="button"
                            onClick={() => {
                              setNotifOpen(false);
                              navigate("/notifications");
                            }}
                            className="text-[11px] font-bold text-[#76010d]"
                          >
                            Open Center
                          </button>
                        )}
                      </div>
                    </div>
                    <div className="space-y-2 max-h-80 overflow-y-auto pr-1 text-sm">
                      {notifications.length === 0 ? (
                        <div className="py-4 text-center text-slate-400 flex flex-col items-center gap-2">
                          <BrandLogo size="sm" />
                          <span>No notifications yet.</span>
                        </div>
                      ) : (
                        notifications.slice(0, 12).map((n) => {
                          const orderNum = n.metadata_json?.order_number;
                          const navTarget = isRestrictedRole
                            ? null
                            : orderNum
                            ? `/orders/${orderNum}`
                            : null;
                          return (
                            <div
                              key={n.id}
                              onClick={async () => {
                                if (!n.is_read) {
                                  try {
                                    await api.post(`/notifications/${n.id}/read`);
                                    qc.invalidateQueries({ queryKey: ["notifications-my"] });
                                  } catch {
                                    // non-blocking
                                  }
                                }
                                if (navTarget) {
                                  setNotifOpen(false);
                                  navigate(navTarget);
                                }
                              }}
                              className={`rounded-xl border p-3 ${navTarget ? "cursor-pointer hover:border-[#76010d]/40" : ""} ${
                                n.is_read ? "border-slate-100 bg-white" : "border-[#76010d]/25 bg-[#fdf8f0]"
                              }`}
                            >
                              <div className="font-bold text-slate-900">{n.title}</div>
                              <div className="text-slate-600 mt-0.5 line-clamp-2">{n.message}</div>
                              {!n.is_read && (
                                <button
                                  type="button"
                                  onClick={async (e) => {
                                    e.stopPropagation();
                                    try {
                                      await api.post(`/notifications/${n.id}/read`);
                                      qc.invalidateQueries({ queryKey: ["notifications-my"] });
                                    } catch (err) {
                                      pushToast(getApiError(err), "error");
                                    }
                                  }}
                                  className="mt-1 text-[10px] font-bold text-[#76010d]"
                                >
                                  Mark read
                                </button>
                              )}
                            </div>
                          );
                        })
                      )}
                    </div>
                  </div>
                )}
              </div>
              {isRestrictedRole ? (
                <span className="hidden sm:inline-flex items-center gap-1.5 px-2 text-xs font-semibold text-slate-700">
                  <UserIcon className="h-3.5 w-3.5 text-slate-500" />
                  {user.full_name.split(" ")[0]}
                </span>
              ) : (
                <Button variant="ghost" size="sm" onClick={() => navigate("/profile")}>
                  <UserIcon className="h-4 w-4" />
                  <span className="hidden sm:inline">{user.full_name.split(" ")[0]}</span>
                </Button>
              )}
              <Button
                variant="outline"
                size="sm"
                onClick={async () => {
                  try {
                    await api.post("/auth/logout");
                  } catch {
                    // ignore
                  }
                  logout();
                  qc.clear();
                  navigate(isRestrictedRole ? "/login" : "/");
                }}
              >
                <LogOut className="h-3.5 w-3.5" />
              </Button>
            </>
          ) : (
            <Button variant="primary" size="sm" onClick={() => navigate("/login")}>
              <LogIn className="h-3.5 w-3.5" /> Sign In
            </Button>
          )}
        </div>
      </div>

      {!isRestrictedRole && mobileOpen && (
        <div id="mobile-menu" className="md:hidden max-h-[75vh] space-y-3 overflow-y-auto border-t border-slate-200 bg-white px-4 py-3">
          {canteens.length > 0 && (
            <div className="flex items-center gap-2 rounded-xl border border-slate-200 bg-slate-50 px-2.5 py-2">{canteenSelect}</div>
          )}
          <div className="grid grid-cols-2 gap-1.5">
            {[
              { to: "/", label: "Menu", active: pathname === "/" },
              { to: "/campus-hub", label: "Campus Live & Voice", active: isActive("/campus-hub") },
              { to: "/orders", label: user ? "My Orders" : "My Receipts", active: isActive("/orders") },
              { to: "/board", label: "Live Pickup Board", active: isActive("/board") },
              { to: "/support", label: "Support", active: isActive("/support") },
            ].map((l) => (
              <Link
                key={l.to}
                to={l.to}
                aria-current={l.active ? "page" : undefined}
                className={`rounded-lg border px-3 py-2 text-xs font-semibold ${
                  l.active ? "border-[#76010d]/30 bg-[#fdf8f0] text-[#76010d]" : "border-slate-200 text-slate-700"
                }`}
              >
                {l.label}
              </Link>
            ))}
          </div>
        </div>
      )}
    </header>

    <Modal open={installOpen} onClose={() => setInstallOpen(false)} title="Install CollegeBites Mobile App" maxWidth="max-w-md">
        <div className="space-y-4 text-sm text-slate-700">
          <div className="flex items-center gap-3 rounded-2xl border border-[#76010d]/20 bg-[#fdf8f0] p-3">
            <img
              src={COLLEGEBITES_APP_ICON_SRC}
              alt="CollegeBites Installed App Icon"
              className="h-14 w-14 shrink-0 rounded-xl object-contain"
            />
            <div>
              <div className="font-extrabold text-slate-900">CollegeBites App</div>
              <div className="text-xs text-slate-600">
                Installed home-screen &amp; desktop icon for instant ordering, live tracking &amp; QR pickup tokens.
              </div>
            </div>
          </div>
          <div className="rounded-xl border border-slate-200 bg-slate-50 p-3 space-y-1.5">
            <div className="font-bold text-slate-900">iPhone / iPad (Safari)</div>
            <ol className="list-decimal list-inside text-xs text-slate-600 space-y-1">
              <li>Tap the <strong>Share</strong> icon in Safari&apos;s toolbar.</li>
              <li>Scroll and tap <strong>Add to Home Screen</strong>.</li>
              <li>Tap <strong>Add</strong> — CollegeBites launches full-screen like a native app.</li>
            </ol>
          </div>
          <div className="rounded-xl border border-slate-200 bg-slate-50 p-3 space-y-1.5">
            <div className="font-bold text-slate-900">Android (Chrome / Edge)</div>
            <ol className="list-decimal list-inside text-xs text-slate-600 space-y-1">
              <li>Tap browser menu <strong>⋮</strong> (top right).</li>
              <li>Tap <strong>Install app</strong> or <strong>Add to Home screen</strong>.</li>
            </ol>
            {pwa.canPrompt && (
              <Button
                className="w-full mt-2"
                size="sm"
                onClick={async () => {
                  const res = await pwa.promptInstall();
                  if (res === "accepted") setInstallOpen(false);
                }}
              >
                Install Now
              </Button>
            )}
          </div>
          <div className="rounded-xl border border-[#76010d]/20 bg-[#fdf8f0] p-3 text-xs text-[#380106]">
            <strong>Native Android &amp; iOS App:</strong> Supports deep links (<span className="font-mono">collegebites://</span>), live QR camera scanning, and push notifications via the Expo mobile app (<span className="font-mono">mobile/</span>).
          </div>
        </div>
      </Modal>
    </>
  );
};
