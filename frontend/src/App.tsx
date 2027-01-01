import React, { Suspense, lazy } from "react";
import { BrowserRouter, Link, Navigate, Route, Routes, useLocation } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Navbar } from "./components/layout/Navbar";
import { OfflineBanner } from "./components/layout/OfflineBanner";
import { MobileAppNav } from "./components/layout/MobileAppNav";
import { ForcePasswordChangeModal } from "./components/auth/ForcePasswordChangeModal";
import { BrandFooter, BrandLoadingState, BrandLogo } from "./components/branding/BrandLogo";
import { ErrorBoundary } from "./components/common/ErrorBoundary";
import { Button, Card, ToastProvider } from "./components/ui/Primitives";
import { useAppStore } from "./store/useAppStore";
import { HomePage } from "./pages/customer/HomePage";

// Route-level code splitting so customers on `/` do not download Admin, Recharts, or QR scanner chunks eagerly
const AuthPage = lazy(() => import("./pages/auth/AuthPage").then((m) => ({ default: m.AuthPage })));
const PrivatePortalLoginPage = lazy(() =>
  import("./pages/auth/PrivatePortalLoginPage").then((m) => ({ default: m.PrivatePortalLoginPage }))
);
const StudentDashboardPage = lazy(() =>
  import("./pages/customer/StudentDashboardPage").then((m) => ({ default: m.StudentDashboardPage }))
);
const WalletPage = lazy(() =>
  import("./pages/customer/WalletPage").then((m) => ({ default: m.WalletPage }))
);
const ScanQRPage = lazy(() => import("./pages/customer/ScanQRPage").then((m) => ({ default: m.ScanQRPage })));
const CheckoutPage = lazy(() => import("./pages/customer/CheckoutPage").then((m) => ({ default: m.CheckoutPage })));
const OrderTrackingPage = lazy(() =>
  import("./pages/customer/OrderTrackingPage").then((m) => ({ default: m.OrderTrackingPage }))
);
const MyOrdersPage = lazy(() => import("./pages/customer/MyOrdersPage").then((m) => ({ default: m.MyOrdersPage })));
const ProfilePage = lazy(() => import("./pages/customer/ProfilePage").then((m) => ({ default: m.ProfilePage })));
const SupportPage = lazy(() => import("./pages/customer/SupportPage").then((m) => ({ default: m.SupportPage })));
const KitchenDisplayPage = lazy(() =>
  import("./pages/kitchen/KitchenDisplayPage").then((m) => ({ default: m.KitchenDisplayPage }))
);
const CashierPOSPage = lazy(() =>
  import("./pages/cashier/CashierPOSPage").then((m) => ({ default: m.CashierPOSPage }))
);
const PickupScannerPage = lazy(() =>
  import("./pages/pickup/PickupScannerPage").then((m) => ({ default: m.PickupScannerPage }))
);
const TokenBoardPage = lazy(() =>
  import("./pages/board/TokenBoardPage").then((m) => ({ default: m.TokenBoardPage }))
);
const InventoryPage = lazy(() =>
  import("./pages/inventory/InventoryPage").then((m) => ({ default: m.InventoryPage }))
);
const OperationalTokenBoardPage = lazy(() =>
  import("./pages/board/OperationalTokenBoardPage").then((m) => ({ default: m.OperationalTokenBoardPage }))
);
const AdminConsolePage = lazy(() =>
  import("./pages/admin/AdminConsolePage").then((m) => ({ default: m.AdminConsolePage }))
);
const KioskPage = lazy(() => import("./pages/kiosk/KioskPage").then((m) => ({ default: m.KioskPage })));
const StaffPortalPage = lazy(() =>
  import("./pages/staff/StaffPortalPage").then((m) => ({ default: m.StaffPortalPage }))
);
const NotificationCenterPage = lazy(() =>
  import("./pages/notifications/NotificationCenterPage").then((m) => ({ default: m.NotificationCenterPage }))
);
const FoodSafetyPage = lazy(() =>
  import("./pages/food-safety/FoodSafetyPage").then((m) => ({ default: m.FoodSafetyPage }))
);
const AIAssistantPage = lazy(() =>
  import("./pages/assistant/AIAssistantPage").then((m) => ({ default: m.AIAssistantPage }))
);
const CampusIntelligencePage = lazy(() =>
  import("./pages/customer/CampusIntelligencePage").then((m) => ({ default: m.CampusIntelligencePage }))
);
const CommandCenterPage = lazy(() =>
  import("./pages/command-center/CommandCenterPage").then((m) => ({ default: m.CommandCenterPage }))
);
const OwnerLoginPage = lazy(() =>
  import("./pages/owner/OwnerLoginPage").then((m) => ({ default: m.OwnerLoginPage }))
);
const OwnerDashboardPage = lazy(() =>
  import("./pages/owner/OwnerDashboardPage").then((m) => ({ default: m.OwnerDashboardPage }))
);
const OwnerDetailedAnalyticsPage = lazy(() =>
  import("./pages/owner/OwnerDetailedAnalyticsPage").then((m) => ({ default: m.OwnerDetailedAnalyticsPage }))
);

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      // Axios client interceptor already performs bounded GET retries on 502/503/504/network errors;
      // keeping React Query retry=false prevents 6x retry amplification under high load.
      retry: false,
      staleTime: 15_000,
      gcTime: 5 * 60_000,
      refetchOnWindowFocus: false,
    },
  },
});

const RequireOwner: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const user = useAppStore((s) => s.user);
  if (!user) {
    return <Navigate to="/secure-admin-access" replace />;
  }
  const roles = user.roles || [];
  const isOwner = roles.includes("COLLEGE_OWNER") && roles.length === 1;
  if (!isOwner) {
    return (
      <div className="min-h-screen bg-[#fdf8f0] flex items-center justify-center px-4 py-14">
        <Card className="w-full max-w-md p-6 text-center space-y-3">
          <BrandLogo size="md" className="mx-auto" />
          <div className="text-lg font-extrabold text-slate-900">College Owner Access Only</div>
          <p className="text-xs text-slate-500">
            This dashboard is strictly restricted to authorized College Owner accounts.
          </p>
          <div className="flex justify-center gap-2 pt-1">
            <Link to="/">
              <Button variant="outline" size="sm">Return Home</Button>
            </Link>
            <Link to="/owner/login">
              <Button variant="primary" size="sm">Owner Login</Button>
            </Link>
          </div>
        </Card>
      </div>
    );
  }
  return <>{children}</>;
};

const OwnerSessionGuard: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const user = useAppStore((s) => s.user);
  const { pathname } = useLocation();
  const isOwner = Boolean(user?.roles?.includes("COLLEGE_OWNER"));
  if (isOwner && !pathname.startsWith("/owner")) {
    return <Navigate to="/owner" replace />;
  }
  const isOwnerPath = pathname.startsWith("/owner");
  return (
    <div
      className={`min-h-screen flex flex-col overflow-x-hidden bg-[#fdf8f0]/40 text-slate-900 ${
        isOwnerPath ? "" : "pb-20 md:pb-0"
      }`}
    >
      {children}
    </div>
  );
};

const RequireStudent: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const user = useAppStore((s) => s.user);
  const location = useLocation();
  if (!user) {
    const returnTarget = `${location.pathname}${location.search}`;
    return <Navigate to={`/login?redirect=${encodeURIComponent(returnTarget)}`} replace />;
  }
  const roles = user.roles || [];
  if (roles.includes("COLLEGE_OWNER")) {
    return <Navigate to="/owner" replace />;
  }
  return <>{children}</>;
};

const RequireRole: React.FC<{ allowed: string[]; children: React.ReactNode; portalPath?: string }> = ({
  allowed,
  children,
  portalPath,
}) => {
  const user = useAppStore((s) => s.user);
  const location = useLocation();
  if (!user) {
    const returnTarget = `${location.pathname}${location.search}${location.hash}`;
    const basePortal =
      portalPath || (location.pathname.startsWith("/admin") ? "/secure-admin-access" : "/staff-access");
    const loginHref =
      returnTarget && returnTarget !== "/" ? `${basePortal}?redirect=${encodeURIComponent(returnTarget)}` : basePortal;
    return (
      <div className="mx-auto max-w-md px-4 py-14">
        <Card className="p-6 text-center space-y-3">
          <BrandLogo size="md" className="mx-auto" />
          <div className="text-lg font-extrabold text-slate-900">Authorized Sign-In Required</div>
          <p className="text-xs text-slate-500">Sign in through the authorized access portal to continue.</p>
          <Link to={loginHref}>
            <Button variant="primary" size="sm">Go to Access Portal</Button>
          </Link>
        </Card>
      </div>
    );
  }
  const roles = user.roles || [];
  const authorized = roles.includes("super_admin") || allowed.some((r) => roles.includes(r));
  if (!authorized) {
    return (
      <div className="mx-auto max-w-md px-4 py-14">
        <Card className="p-6 text-center space-y-3">
          <BrandLogo size="md" className="mx-auto" />
          <div className="text-lg font-extrabold text-slate-900">Access Restricted</div>
          <p className="text-xs text-slate-500">
            Your account does not hold the required role ({allowed.join(", ")}) for this workspace.
          </p>
          <Link to="/">
            <Button variant="outline" size="sm">Return to Menu</Button>
          </Link>
        </Card>
      </div>
    );
  }
  return <>{children}</>;
};

export function App() {
  React.useEffect(() => {
    const win = window as Window & {
      requestIdleCallback?: (cb: () => void, opts?: { timeout: number }) => number;
      cancelIdleCallback?: (id: number) => void;
    };
    const prefetch = () => {
      void import("./pages/customer/CheckoutPage");
      void import("./pages/auth/AuthPage");
      void import("./pages/customer/MyOrdersPage");
    };
    if (typeof win.requestIdleCallback === "function") {
      const id = win.requestIdleCallback(prefetch, { timeout: 4000 });
      return () => win.cancelIdleCallback?.(id);
    }
    const t = window.setTimeout(prefetch, 2500);
    return () => window.clearTimeout(t);
  }, []);

  return (
    <ErrorBoundary>
      <QueryClientProvider client={queryClient}>
        <ToastProvider>
          <BrowserRouter>
          <OwnerSessionGuard>
            <Navbar />
            <OfflineBanner />
            <ForcePasswordChangeModal />
            <main id="main-content" className="flex-1">
              <Suspense fallback={<BrandLoadingState message="Loading CollegeBites workspace..." />}>
                <Routes>
                  {/* Dedicated College Owner Login & Read-Only Analytics Portal */}
                  <Route path="/owner/login" element={<OwnerLoginPage />} />
                  <Route
                    path="/owner"
                    element={
                      <RequireOwner>
                        <OwnerDashboardPage />
                      </RequireOwner>
                    }
                  />
                  <Route
                    path="/owner/analytics"
                    element={
                      <RequireOwner>
                        <OwnerDetailedAnalyticsPage />
                      </RequireOwner>
                    }
                  />
                  <Route path="/" element={<HomePage />} />
                  <Route path="/canteen/:canteenSlug" element={<HomePage />} />
                  <Route path="/campus-hub" element={<CampusIntelligencePage />} />
                  <Route path="/login" element={<AuthPage initialMode="login" />} />
                  <Route path="/register" element={<AuthPage initialMode="register" />} />
                  <Route path="/reset-password" element={<AuthPage initialMode="reset" />} />
                  <Route
                    path="/student"
                    element={
                      <RequireStudent>
                        <StudentDashboardPage />
                      </RequireStudent>
                    }
                  />
                  <Route
                    path="/student/dashboard"
                    element={
                      <RequireStudent>
                        <StudentDashboardPage />
                      </RequireStudent>
                    }
                  />
                  <Route
                    path="/wallet"
                    element={
                      <RequireStudent>
                        <WalletPage />
                      </RequireStudent>
                    }
                  />
                  {/* Private Staff & Admin Entry Points (not linked in public navigation) */}
                  <Route path="/staff-access" element={<PrivatePortalLoginPage portal="staff" />} />
                  <Route path="/secure-admin-access" element={<PrivatePortalLoginPage portal="admin" />} />
                  <Route path="/scan" element={<ScanQRPage />} />
                  <Route path="/scan/:code" element={<ScanQRPage />} />
                  <Route path="/checkout" element={<CheckoutPage />} />
                  <Route path="/orders" element={<MyOrdersPage />} />
                  <Route path="/my-orders" element={<MyOrdersPage />} />
                  <Route path="/orders/:orderNumber" element={<OrderTrackingPage />} />
                  <Route path="/profile" element={<ProfilePage />} />
                  <Route path="/support" element={<SupportPage />} />
                  <Route
                    path="/kitchen"
                    element={
                      <RequireRole allowed={["kitchen_staff", "canteen_manager", "college_admin"]}>
                        <KitchenDisplayPage />
                      </RequireRole>
                    }
                  />
                  <Route
                    path="/cashier"
                    element={
                      <RequireRole allowed={["cashier", "canteen_manager", "college_admin"]}>
                        <CashierPOSPage />
                      </RequireRole>
                    }
                  />
                  <Route
                    path="/pickup"
                    element={
                      <RequireRole allowed={["pickup_staff", "cashier", "canteen_manager", "college_admin"]}>
                        <PickupScannerPage />
                      </RequireRole>
                    }
                  />
                  <Route
                    path="/pickup/verify"
                    element={
                      <RequireRole allowed={["pickup_staff", "cashier", "canteen_manager", "college_admin"]}>
                        <PickupScannerPage />
                      </RequireRole>
                    }
                  />
                  {/* Public PII-free Cafeteria Pickup Display (Counter 1 & Counter 2 TV / Monitor) */}
                  <Route path="/board" element={<TokenBoardPage />} />
                  <Route path="/board/:canteenId" element={<TokenBoardPage />} />
                  <Route path="/display" element={<TokenBoardPage />} />
                  <Route path="/display/:canteenId" element={<TokenBoardPage />} />
                  <Route path="/tv" element={<TokenBoardPage />} />
                  <Route path="/tv/:canteenId" element={<TokenBoardPage />} />
                  <Route
                    path="/token-board"
                    element={
                      <RequireRole allowed={["canteen_manager", "kitchen_staff", "pickup_staff", "cashier", "college_admin"]}>
                        <OperationalTokenBoardPage />
                      </RequireRole>
                    }
                  />
                  <Route
                    path="/token-board/:canteenId"
                    element={
                      <RequireRole allowed={["canteen_manager", "kitchen_staff", "pickup_staff", "cashier", "college_admin"]}>
                        <OperationalTokenBoardPage />
                      </RequireRole>
                    }
                  />
                  <Route
                    path="/inventory"
                    element={
                      <RequireRole allowed={["inventory_manager", "canteen_manager", "college_admin"]}>
                        <InventoryPage />
                      </RequireRole>
                    }
                  />
                  <Route
                    path="/admin"
                    element={
                      <RequireRole allowed={["canteen_manager", "college_admin"]}>
                        <AdminConsolePage />
                      </RequireRole>
                    }
                  />
                  <Route
                    path="/staff"
                    element={
                      <RequireRole
                        allowed={[
                          "kitchen_staff",
                          "cashier",
                          "pickup_staff",
                          "inventory_manager",
                          "food_safety_inspector",
                          "canteen_manager",
                          "college_admin",
                        ]}
                      >
                        <StaffPortalPage />
                      </RequireRole>
                    }
                  />
                  <Route
                    path="/notifications"
                    element={
                      <RequireRole
                        allowed={[
                          "customer",
                          "kitchen_staff",
                          "cashier",
                          "pickup_staff",
                          "inventory_manager",
                          "food_safety_inspector",
                          "canteen_manager",
                          "college_admin",
                        ]}
                      >
                        <NotificationCenterPage />
                      </RequireRole>
                    }
                  />
                  <Route
                    path="/food-safety"
                    element={
                      <RequireRole
                        allowed={[
                          "food_safety_inspector",
                          "kitchen_staff",
                          "inventory_manager",
                          "canteen_manager",
                          "college_admin",
                        ]}
                      >
                        <FoodSafetyPage />
                      </RequireRole>
                    }
                  />
                  <Route
                    path="/assistant"
                    element={
                      <RequireRole
                        allowed={[
                          "food_safety_inspector",
                          "kitchen_staff",
                          "inventory_manager",
                          "canteen_manager",
                          "college_admin",
                        ]}
                      >
                        <AIAssistantPage />
                      </RequireRole>
                    }
                  />
                  <Route
                    path="/command-center"
                    element={
                      <RequireRole
                        allowed={[
                          "canteen_manager",
                          "college_admin",
                          "kitchen_staff",
                          "inventory_manager",
                          "pickup_staff",
                          "cashier",
                          "food_safety_inspector",
                        ]}
                      >
                        <CommandCenterPage />
                      </RequireRole>
                    }
                  />
                  <Route path="/kiosk" element={<KioskPage />} />
                  <Route path="*" element={<Navigate to="/" replace />} />
                </Routes>
              </Suspense>
            </main>
            <BrandFooter />
            <MobileAppNav />
          </OwnerSessionGuard>
          </BrowserRouter>
        </ToastProvider>
      </QueryClientProvider>
    </ErrorBoundary>
  );
}

export default App;
