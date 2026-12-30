import React, { useState } from "react";
import { Link } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Building2, Check, ClipboardList, Flame, PackageCheck, Play, Search, ShieldCheck, UserPlus } from "lucide-react";
import { api, getApiError } from "../../../api/client";
import { useDebouncedValue } from "../../../hooks/useDebouncedValue";
import { useAppStore } from "../../../store/useAppStore";
import { Badge, Button, Card, ConfirmModal, Input, Modal, Select, useToast } from "../../../components/ui/Primitives";
import { RealtimeStatusBadge } from "../../../components/ui/RealtimeStatusBadge";

interface OrdersUsersTabProps {
  activeCanteenId: string;
  syncStatus?: React.ComponentProps<typeof RealtimeStatusBadge>["status"];
  lastSyncedAt?: Date | null;
  triggerSync?: () => void;
}

export const OrdersUsersTab: React.FC<OrdersUsersTabProps> = ({
  activeCanteenId,
  syncStatus = "live",
  lastSyncedAt = null,
  triggerSync,
}) => {
  const { pushToast } = useToast();
  const qc = useQueryClient();
  const { user } = useAppStore();
  const [statusFilter, setStatusFilter] = useState("");
  const [orderSearch, setOrderSearch] = useState("");
  const debouncedOrderSearch = useDebouncedValue(orderSearch, 300);
  const [userKindFilter, setUserKindFilter] = useState("");
  const [scopeCanteenOnly, setScopeCanteenOnly] = useState(false);
  const [roleEdits, setRoleEdits] = useState<Record<string, string>>({});
  const [permModalUser, setPermModalUser] = useState<any | null>(null);
  const [grantCodes, setGrantCodes] = useState<string[]>([]);
  const [revokeCodes, setRevokeCodes] = useState<string[]>([]);
  const [cancelOrderTarget, setCancelOrderTarget] = useState<any | null>(null);
  const [cancelling, setCancelling] = useState(false);
  const [actionBusyId, setActionBusyId] = useState<string | null>(null);
  const [ownerName, setOwnerName] = useState("");
  const [ownerEmail, setOwnerEmail] = useState("");
  const [ownerPhone, setOwnerPhone] = useState("");
  const [ownerPassword, setOwnerPassword] = useState("");
  const [creatingOwner, setCreatingOwner] = useState(false);
  const [tokenDateFilter, setTokenDateFilter] = useState("");
  const [tokenSearch, setTokenSearch] = useState("");
  const debouncedTokenSearch = useDebouncedValue(tokenSearch, 300);

  // Super Admin user-management modals (never display existing passwords)
  const [emailModalUser, setEmailModalUser] = useState<any | null>(null);
  const [editEmailValue, setEditEmailValue] = useState("");
  const [resetPwModalUser, setResetPwModalUser] = useState<any | null>(null);
  const [resetPwValue, setResetPwValue] = useState("");
  const [resetPwForceChange, setResetPwForceChange] = useState(true);
  const [activityModalUser, setActivityModalUser] = useState<any | null>(null);
  const [activityRows, setActivityRows] = useState<any[]>([]);
  const [userActionBusy, setUserActionBusy] = useState(false);

  const isSuperAdmin = Boolean(user?.roles?.includes("super_admin"));
  const isCollegeAdmin = Boolean(user?.roles?.some((r) => r === "super_admin" || r === "college_admin"));

  const { data: orders = [], refetch: refetchOrders } = useQuery<any[]>({
    queryKey: ["admin-all-orders", activeCanteenId, statusFilter, debouncedOrderSearch, scopeCanteenOnly],
    staleTime: 10_000,
    queryFn: async () => {
      const params = new URLSearchParams();
      if (scopeCanteenOnly && activeCanteenId) params.set("canteen_id", activeCanteenId);
      if (statusFilter) params.set("status", statusFilter);
      if (debouncedOrderSearch.trim()) params.set("q", debouncedOrderSearch.trim());
      params.set("limit", "100");
      return (await api.get(`/admin/orders?${params.toString()}`)).data;
    },
    refetchInterval: syncStatus === "live" ? 30000 : 12000,
    refetchIntervalInBackground: false,
  });

  const runOrderStage = async (
    order: any,
    stage: "accept" | "start-preparing" | "mark-ready" | "handover"
  ) => {
    setActionBusyId(order.id);
    try {
      if (stage === "handover") {
        await api.post("/pickup/handover", {
          order_id: order.id,
          counter_id: order.counter_id || null,
          verification_method: "manual_token",
        });
        pushToast(`Order ${order.order_number} handed over & completed`, "success");
      } else {
        await api.post(`/kitchen/orders/${order.id}/${stage}`);
        pushToast(`Order ${order.order_number} updated`, "success");
      }
      refetchOrders();
      qc.invalidateQueries({ queryKey: ["admin-report"] });
      qc.invalidateQueries({ queryKey: ["admin-queue"] });
      triggerSync?.();
    } catch (err) {
      pushToast(getApiError(err, "Order update failed"), "error");
    } finally {
      setActionBusyId(null);
    }
  };

  const { data: allPermissions = [] } = useQuery<any[]>({
    queryKey: ["admin-all-permissions"],
    enabled: Boolean(isCollegeAdmin),
    queryFn: async () => (await api.get("/admin/permissions")).data,
  });

  const { data: users = [], refetch: refetchUsers } = useQuery<any[]>({
    queryKey: ["admin-all-users", userKindFilter],
    queryFn: async () => {
      const qs = userKindFilter ? `?user_kind=${encodeURIComponent(userKindFilter)}` : "";
      return (await api.get(`/admin/users${qs}`)).data;
    },
  });

  const { data: dailyTokenSummary } = useQuery<any>({
    queryKey: ["admin-daily-token-summary", activeCanteenId, scopeCanteenOnly, tokenDateFilter, debouncedTokenSearch],
    staleTime: 10_000,
    queryFn: async () => {
      const params = new URLSearchParams();
      if (scopeCanteenOnly && activeCanteenId) params.set("canteen_id", activeCanteenId);
      if (tokenDateFilter) params.set("business_date", tokenDateFilter);
      if (debouncedTokenSearch.trim()) params.set("q", debouncedTokenSearch.trim());
      params.set("limit", "100");
      return (await api.get(`/tokens/daily/summary?${params.toString()}`)).data;
    },
  });

  const { data: dailyTokenHistory } = useQuery<any>({
    queryKey: ["admin-daily-token-history", activeCanteenId, scopeCanteenOnly],
    staleTime: 20_000,
    queryFn: async () => {
      const qs = scopeCanteenOnly && activeCanteenId ? `?canteen_id=${encodeURIComponent(activeCanteenId)}` : "";
      return (await api.get(`/tokens/daily/history${qs}`)).data;
    },
  });

  const { data: collegeOwners = [], refetch: refetchOwners } = useQuery<any[]>({
    queryKey: ["admin-college-owners"],
    enabled: Boolean(isCollegeAdmin),
    queryFn: async () => (await api.get("/admin/owners")).data,
  });

  return (
    <div className="space-y-6">
      <Card className="p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2.5">
            <h2 className="font-bold text-slate-900 flex items-center gap-2">
              <ClipboardList className="h-4 w-4 text-[#76010d]" /> All Campus Orders ({orders.length})
            </h2>
            <RealtimeStatusBadge status={syncStatus} lastSyncedAt={lastSyncedAt} />
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <label className="flex items-center gap-1.5 text-xs font-semibold text-slate-600 cursor-pointer">
              <input
                type="checkbox"
                checked={scopeCanteenOnly}
                onChange={(e) => setScopeCanteenOnly(e.target.checked)}
              />
              Selected Canteen Only
            </label>
            <div className="relative">
              <Search className="absolute left-2.5 top-2.5 h-3.5 w-3.5 text-slate-400" />
              <Input
                value={orderSearch}
                onChange={(e) => setOrderSearch(e.target.value)}
                placeholder="Order No / Token / Guest..."
                className="pl-8 w-52"
              />
            </div>
            <Select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)} className="w-40">
              <option value="">All Statuses</option>
              <option value="PLACED">PLACED</option>
              <option value="ACCEPTED">ACCEPTED</option>
              <option value="PREPARING">PREPARING</option>
              <option value="READY">READY</option>
              <option value="COMPLETED">COMPLETED</option>
              <option value="CANCELLED">CANCELLED</option>
              <option value="PAYMENT_PENDING">PAYMENT_PENDING</option>
            </Select>
          </div>
        </div>

        <div className="space-y-2 max-h-96 overflow-y-auto text-xs">
          {orders.map((o) => (
            <div key={o.id} className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 p-3">
              <div>
                <div className="flex flex-wrap items-center gap-2 font-bold text-sm">
                  <span>{o.order_number}</span>
                  {o.pickup_token_code && <Badge tone="default">Token {o.pickup_token_code}</Badge>}
                  <Badge tone={o.payment_status === "CONFIRMED" ? "green" : "amber"}>{o.payment_status}</Badge>
                  <Badge tone="slate">{o.status}</Badge>
                </div>
                <div className="text-slate-500 mt-1">
                  {o.canteen_name} • {o.guest_name || "Registered Customer"} • ₹{o.total_amount} ({o.payment_method})
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                {o.status === "PLACED" && (
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={actionBusyId === o.id}
                    onClick={() => runOrderStage(o, "accept")}
                  >
                    <Check className="h-3.5 w-3.5" /> Accept
                  </Button>
                )}
                {o.status === "ACCEPTED" && (
                  <Button
                    size="sm"
                    variant="primary"
                    disabled={actionBusyId === o.id}
                    onClick={() => runOrderStage(o, "start-preparing")}
                  >
                    <Play className="h-3.5 w-3.5" /> Prepare
                  </Button>
                )}
                {o.status === "PREPARING" && (
                  <Button
                    size="sm"
                    variant="success"
                    disabled={actionBusyId === o.id}
                    onClick={() => runOrderStage(o, "mark-ready")}
                  >
                    <Flame className="h-3.5 w-3.5" /> Mark Ready
                  </Button>
                )}
                {o.status === "READY" && (
                  <Button
                    size="sm"
                    variant="success"
                    disabled={actionBusyId === o.id}
                    onClick={() => runOrderStage(o, "handover")}
                  >
                    <PackageCheck className="h-3.5 w-3.5" /> Complete Handover
                  </Button>
                )}
                <Link to={`/orders/${o.order_number}`}>
                  <Button size="sm" variant="outline">
                    View Receipt
                  </Button>
                </Link>
                {["PAYMENT_PENDING", "PLACED", "ACCEPTED"].includes(o.status) && (
                  <Button
                    size="sm"
                    variant="danger"
                    onClick={() => setCancelOrderTarget(o)}
                  >
                    Cancel
                  </Button>
                )}
              </div>
            </div>
          ))}
        </div>
      </Card>

      {isCollegeAdmin && (
        <Card className="p-5 space-y-4 border-[#76010d]/20 bg-[#fdf8f0]/40">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="font-bold text-slate-900 flex items-center gap-2">
                <Building2 className="h-4 w-4 text-[#76010d]" /> College Owner Accounts ({collegeOwners.length})
              </h2>
              <p className="text-xs text-slate-500 mt-0.5">
                Dedicated read-only executive analytics login (<span className="font-mono">/owner/login</span>). Public signup is disabled.
              </p>
            </div>
          </div>

          <form
            onSubmit={async (e) => {
              e.preventDefault();
              setCreatingOwner(true);
              try {
                await api.post("/admin/owners", {
                  full_name: ownerName.trim(),
                  email: ownerEmail.trim(),
                  phone: ownerPhone.trim() || null,
                  password: ownerPassword,
                });
                pushToast("College Owner account created", "success");
                setOwnerName("");
                setOwnerEmail("");
                setOwnerPhone("");
                setOwnerPassword("");
                refetchOwners();
                refetchUsers();
              } catch (err) {
                pushToast(getApiError(err, "Failed to create owner account"), "error");
              } finally {
                setCreatingOwner(false);
              }
            }}
            className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-2.5"
          >
            <Input
              required
              value={ownerName}
              onChange={(e) => setOwnerName(e.target.value)}
              placeholder="Owner Full Name *"
              aria-label="College Owner Full Name"
            />
            <Input
              required
              type="email"
              value={ownerEmail}
              onChange={(e) => setOwnerEmail(e.target.value)}
              placeholder="owner@college.edu *"
              aria-label="College Owner Email"
            />
            <Input
              value={ownerPhone}
              onChange={(e) => setOwnerPhone(e.target.value)}
              placeholder="Mobile (Optional)"
              aria-label="College Owner Mobile"
            />
            <Input
              required
              type="password"
              minLength={8}
              value={ownerPassword}
              onChange={(e) => setOwnerPassword(e.target.value)}
              placeholder="Password (8+ chars) *"
              aria-label="College Owner Password"
            />
            <Button type="submit" variant="primary" size="sm" disabled={creatingOwner}>
              <UserPlus className="h-3.5 w-3.5" />
              {creatingOwner ? "Creating..." : "Create Owner"}
            </Button>
          </form>

          {collegeOwners.length > 0 ? (
            <div className="space-y-2 text-xs">
              {collegeOwners.map((o) => (
                <div
                  key={o.id}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-200 bg-white p-3"
                >
                  <div>
                    <div className="flex items-center gap-2 font-bold text-sm text-slate-900">
                      <span>{o.full_name}</span>
                      <Badge tone={o.is_active ? "green" : "red"}>{o.is_active ? "Active" : "Suspended"}</Badge>
                      <Badge tone="default">COLLEGE_OWNER</Badge>
                    </div>
                    <div className="text-slate-500 mt-0.5">
                      {o.email} {o.phone ? `• ${o.phone}` : ""} • Read-Only Analytics
                    </div>
                  </div>
                  <Button
                    size="sm"
                    variant={o.is_active ? "danger" : "success"}
                    onClick={async () => {
                      try {
                        await api.patch(`/admin/users/${o.id}/status`, { is_active: !o.is_active });
                        pushToast(`College Owner ${!o.is_active ? "activated" : "suspended"}`, "info");
                        refetchOwners();
                        refetchUsers();
                      } catch (err) {
                        pushToast(getApiError(err), "error");
                      }
                    }}
                  >
                    {o.is_active ? "Suspend Access" : "Activate Access"}
                  </Button>
                </div>
              ))}
            </div>
          ) : (
            <div className="rounded-xl border border-dashed border-slate-300 bg-white/80 p-3 text-xs text-slate-500">
              No College Owner accounts provisioned yet. Use the form above to create one.
            </div>
          )}
        </Card>
      )}

      <Card className="p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="font-bold text-slate-900 flex items-center gap-2">
            <ShieldCheck className="h-4 w-4 text-emerald-600" /> Customers, Users & Permissions ({users.length})
          </h2>
          <Select value={userKindFilter} onChange={(e) => setUserKindFilter(e.target.value)} className="w-44">
            <option value="">All Accounts</option>
            <option value="customer">Customers</option>
            <option value="staff">Staff</option>
            <option value="admin">Admins</option>
            <option value="owner">College Owners</option>
          </Select>
        </div>

        <div className="space-y-2 max-h-96 overflow-y-auto text-xs">
          {users.map((u) => {
            const currentRole = roleEdits[u.id] ?? u.roles?.[0] ?? "customer";
            return (
              <div key={u.id} className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 p-3">
                <div>
                  <div className="flex flex-wrap items-center gap-2 font-bold text-sm text-slate-900">
                    <span>{u.full_name}</span>
                    <Badge tone={u.is_active ? "green" : "red"}>{u.is_active ? "Active" : "Suspended"}</Badge>
                    {u.must_change_password && <Badge tone="amber">Reset Required</Badge>}
                    {u.mfa_enabled ? (
                      <Badge tone="green">MFA Active</Badge>
                    ) : u.mfa_required ? (
                      <Badge tone="amber">MFA Required</Badge>
                    ) : null}
                    {(u.roles || []).map((r: string) => (
                      <Badge key={r} tone="slate">
                        {r}
                      </Badge>
                    ))}
                  </div>
                  <div className="text-slate-500 mt-0.5">
                    {u.email || u.phone || "No contact"} • Type: {u.user_kind}
                    {u.last_login_at ? ` • Last login: ${new Date(u.last_login_at).toLocaleString()}` : " • Never logged in"}
                  </div>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <Select
                    value={currentRole}
                    onChange={(e) => setRoleEdits((p) => ({ ...p, [u.id]: e.target.value }))}
                    className="w-40"
                  >
                    <option value="customer">customer</option>
                    <option value="cashier">cashier</option>
                    <option value="kitchen_staff">kitchen_staff</option>
                    <option value="pickup_staff">pickup_staff</option>
                    <option value="inventory_manager">inventory_manager</option>
                    <option value="food_safety_inspector">food_safety_inspector</option>
                    <option value="canteen_manager">canteen_manager</option>
                    <option value="college_admin">college_admin</option>
                    <option value="super_admin">super_admin</option>
                    {isCollegeAdmin && <option value="COLLEGE_OWNER">COLLEGE_OWNER</option>}
                  </Select>
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={async () => {
                      try {
                        await api.patch(`/admin/users/${u.id}/roles`, {
                          role_names: [currentRole],
                          canteen_id: activeCanteenId || null,
                        });
                        pushToast("User role updated", "success");
                        refetchUsers();
                      } catch (err) {
                        pushToast(getApiError(err), "error");
                      }
                    }}
                  >
                    Save Role
                  </Button>
                  {isCollegeAdmin && (
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => {
                        setPermModalUser(u);
                        setGrantCodes(u.permissions || []);
                        setRevokeCodes([]);
                      }}
                    >
                      Permissions ({u.permissions?.length || 0})
                    </Button>
                  )}
                  {isSuperAdmin && (
                    <>
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() => {
                          setEmailModalUser(u);
                          setEditEmailValue(u.email || "");
                        }}
                      >
                        Email
                      </Button>
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() => {
                          setResetPwModalUser(u);
                          setResetPwValue("");
                          setResetPwForceChange(true);
                        }}
                      >
                        Reset PW
                      </Button>
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={async () => {
                          try {
                            const res = await api.get(`/admin/users/${u.id}/login-activity?limit=20`);
                            setActivityRows(res.data || []);
                            setActivityModalUser(u);
                          } catch (err) {
                            pushToast(getApiError(err, "Failed to load login activity"), "error");
                          }
                        }}
                      >
                        Activity
                      </Button>
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={async () => {
                          try {
                            const res = await api.post(`/admin/users/${u.id}/sessions/revoke-all`);
                            pushToast(`Revoked ${res.data.revoked_sessions} active session(s)`, "info");
                          } catch (err) {
                            pushToast(getApiError(err, "Failed to revoke sessions"), "error");
                          }
                        }}
                      >
                        Revoke Sessions
                      </Button>
                      {(u.mfa_enabled || u.mfa_required) && (
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={async () => {
                            try {
                              await api.post(`/admin/users/${u.id}/mfa/reset`);
                              pushToast("MFA reset & active sessions revoked. User must re-enroll on next sign-in.", "info");
                              refetchUsers();
                            } catch (err) {
                              pushToast(getApiError(err, "Failed to reset MFA"), "error");
                            }
                          }}
                        >
                          Reset MFA
                        </Button>
                      )}
                    </>
                  )}
                  <Button
                    size="sm"
                    variant={u.is_active ? "danger" : "success"}
                    onClick={async () => {
                      try {
                        await api.patch(`/admin/users/${u.id}/status`, { is_active: !u.is_active });
                        pushToast(`User ${!u.is_active ? "activated" : "suspended"}`, "info");
                        refetchUsers();
                      } catch (err) {
                        pushToast(getApiError(err), "error");
                      }
                    }}
                  >
                    {u.is_active ? "Suspend" : "Activate"}
                  </Button>
                </div>
              </div>
            );
          })}
        </div>
      </Card>

      <Modal
        open={Boolean(permModalUser)}
        onClose={() => setPermModalUser(null)}
        title={`Granular Permissions • ${permModalUser?.full_name || ""}`}
        maxWidth="max-w-xl"
      >
        {permModalUser && (
          <div className="space-y-3 text-xs">
            <p className="text-slate-500">
              Toggle custom permission grants or revocations for <strong>{permModalUser.full_name}</strong> ({(permModalUser.roles || []).join(", ")}).
            </p>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-1.5 max-h-72 overflow-y-auto">
              {allPermissions.map((p: any) => {
                const isGranted = grantCodes.includes(p.code);
                return (
                  <label key={p.code} className="flex items-center gap-2 rounded-lg border border-slate-200 px-2.5 py-1.5 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={isGranted}
                      onChange={() => {
                        if (isGranted) {
                          setGrantCodes((prev) => prev.filter((c) => c !== p.code));
                          setRevokeCodes((prev) => Array.from(new Set([...prev, p.code])));
                        } else {
                          setGrantCodes((prev) => Array.from(new Set([...prev, p.code])));
                          setRevokeCodes((prev) => prev.filter((c) => c !== p.code));
                        }
                      }}
                    />
                    <span className="font-mono text-[11px] font-semibold text-slate-800">{p.code}</span>
                  </label>
                );
              })}
            </div>
            <Button
              className="w-full"
              onClick={async () => {
                try {
                  await api.put(`/admin/users/${permModalUser.id}/permissions`, {
                    grant: grantCodes,
                    revoke: revokeCodes,
                  });
                  pushToast("Custom permissions saved", "success");
                  setPermModalUser(null);
                  refetchUsers();
                } catch (err) {
                  pushToast(getApiError(err), "error");
                }
              }}
            >
              Save Permission Overrides
            </Button>
          </div>
        )}
      </Modal>

      <Card className="p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="font-bold text-slate-900">Daily Token History &amp; Audit (IST — Read-Only)</h2>
            <p className="text-xs text-slate-500">
              Tokens reset to 001 automatically at midnight Asia/Kolkata. Generated tokens cannot be reused or edited.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Input
              type="date"
              value={tokenDateFilter}
              onChange={(e) => setTokenDateFilter(e.target.value)}
              className="w-40"
            />
            <Input
              value={tokenSearch}
              onChange={(e) => setTokenSearch(e.target.value)}
              placeholder="Search token / order..."
              className="w-48"
            />
          </div>
        </div>

        {dailyTokenSummary && (
          <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-5 text-xs">
            <div className="rounded-xl border border-slate-200 bg-slate-50 p-3">
              <div className="text-[10px] font-bold uppercase text-slate-500">Generated Tokens</div>
              <div className="text-lg font-black text-slate-900">{dailyTokenSummary.total_generated_tokens}</div>
            </div>
            <div className="rounded-xl border border-emerald-200 bg-emerald-50 p-3">
              <div className="text-[10px] font-bold uppercase text-emerald-700">Total Paid Orders</div>
              <div className="text-lg font-black text-emerald-900">{dailyTokenSummary.total_paid_orders}</div>
            </div>
            <div className="rounded-xl border border-[#76010d]/25 bg-[#fdf8f0] p-3">
              <div className="text-[10px] font-bold uppercase text-[#76010d]">Highest Token</div>
              <div className="text-sm font-black font-mono text-[#380106] mt-1">
                {dailyTokenSummary.current_token_id || "—"}
              </div>
            </div>
            <div className="rounded-xl border border-blue-200 bg-blue-50 p-3">
              <div className="text-[10px] font-bold uppercase text-blue-700">Collected</div>
              <div className="text-lg font-black text-blue-900">{dailyTokenSummary.collected_count}</div>
            </div>
            <div className="rounded-xl border border-red-200 bg-red-50 p-3">
              <div className="text-[10px] font-bold uppercase text-red-700">Cancelled / Refunded</div>
              <div className="text-lg font-black text-red-900">{dailyTokenSummary.cancelled_or_refunded_count}</div>
            </div>
          </div>
        )}

        {dailyTokenHistory?.days?.length > 0 && (
          <div className="overflow-x-auto rounded-xl border border-slate-200">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-50 text-[10px] font-bold uppercase text-slate-500">
                <tr>
                  <th className="px-3 py-2">Date (IST)</th>
                  <th className="px-3 py-2">Highest Token</th>
                  <th className="px-3 py-2">Paid Orders</th>
                  <th className="px-3 py-2">Collected</th>
                  <th className="px-3 py-2">Cancelled</th>
                  <th className="px-3 py-2">Revenue</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {dailyTokenHistory.days.slice(0, 14).map((d: any) => (
                  <tr key={d.business_date} className="hover:bg-slate-50">
                    <td className="px-3 py-2 font-mono font-semibold">{d.business_date}</td>
                    <td className="px-3 py-2 font-mono text-[#76010d] font-bold">{d.highest_token_id || "—"}</td>
                    <td className="px-3 py-2">{d.total_paid_orders}</td>
                    <td className="px-3 py-2">{d.collected_orders}</td>
                    <td className="px-3 py-2">{d.cancelled_or_refunded_orders}</td>
                    <td className="px-3 py-2 font-semibold">₹{d.total_revenue}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <Modal
        open={Boolean(emailModalUser)}
        onClose={() => setEmailModalUser(null)}
        title={`Update Email • ${emailModalUser?.full_name || ""}`}
      >
        {emailModalUser && (
          <form
            className="space-y-3 text-xs"
            onSubmit={async (e) => {
              e.preventDefault();
              setUserActionBusy(true);
              try {
                await api.patch(`/admin/users/${emailModalUser.id}/email`, { email: editEmailValue.trim() });
                pushToast("Email updated and existing sessions revoked.", "success");
                setEmailModalUser(null);
                refetchUsers();
                refetchOwners();
              } catch (err) {
                pushToast(getApiError(err, "Failed to update email"), "error");
              } finally {
                setUserActionBusy(false);
              }
            }}
          >
            <Input
              type="email"
              required
              value={editEmailValue}
              onChange={(e) => setEditEmailValue(e.target.value)}
              placeholder="new-email@example.com"
            />
            <Button type="submit" variant="primary" className="w-full" disabled={userActionBusy}>
              {userActionBusy ? "Saving..." : "Save Email"}
            </Button>
          </form>
        )}
      </Modal>

      <Modal
        open={Boolean(resetPwModalUser)}
        onClose={() => setResetPwModalUser(null)}
        title={`Reset Password • ${resetPwModalUser?.full_name || ""}`}
      >
        {resetPwModalUser && (
          <form
            className="space-y-3 text-xs"
            onSubmit={async (e) => {
              e.preventDefault();
              setUserActionBusy(true);
              try {
                await api.post(`/admin/users/${resetPwModalUser.id}/reset-password`, {
                  new_password: resetPwValue,
                  must_change_password: resetPwForceChange,
                });
                pushToast("Password reset securely & all active sessions revoked.", "success");
                setResetPwModalUser(null);
                setResetPwValue("");
                refetchUsers();
              } catch (err) {
                pushToast(getApiError(err, "Failed to reset password"), "error");
              } finally {
                setUserActionBusy(false);
              }
            }}
          >
            <p className="text-slate-500">
              Existing passwords are never stored or displayed. Setting a new password revokes all active sessions for this user.
            </p>
            <Input
              type="password"
              required
              minLength={8}
              value={resetPwValue}
              onChange={(e) => setResetPwValue(e.target.value)}
              placeholder="New password (8+ chars)"
            />
            <label className="flex items-center gap-2 font-semibold text-slate-700 cursor-pointer">
              <input
                type="checkbox"
                checked={resetPwForceChange}
                onChange={(e) => setResetPwForceChange(e.target.checked)}
              />
              Force password change on next login
            </label>
            <Button type="submit" variant="primary" className="w-full" disabled={userActionBusy}>
              {userActionBusy ? "Resetting..." : "Reset Password"}
            </Button>
          </form>
        )}
      </Modal>

      <Modal
        open={Boolean(activityModalUser)}
        onClose={() => setActivityModalUser(null)}
        title={`Login Activity • ${activityModalUser?.full_name || ""}`}
        maxWidth="max-w-xl"
      >
        <div className="space-y-2 max-h-80 overflow-y-auto text-xs">
          {activityRows.length === 0 ? (
            <div className="py-4 text-center text-slate-400">No recorded login attempts yet.</div>
          ) : (
            activityRows.map((a) => (
              <div key={a.id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 px-3 py-2">
                <div>
                  <div className="flex items-center gap-2">
                    <Badge tone={a.success ? "green" : "red"}>{a.success ? "SUCCESS" : "FAILED"}</Badge>
                    <span className="font-mono text-[11px] text-slate-700">{a.identifier}</span>
                  </div>
                  <div className="text-[11px] text-slate-500 mt-0.5">
                    IP: {a.ip_address || "unknown"} {a.failure_reason ? `• ${a.failure_reason}` : ""}
                  </div>
                </div>
                <span className="text-[11px] text-slate-400">
                  {a.created_at ? new Date(a.created_at).toLocaleString() : ""}
                </span>
              </div>
            ))
          )}
        </div>
      </Modal>

      <ConfirmModal
        open={Boolean(cancelOrderTarget)}
        title={`Cancel Order ${cancelOrderTarget?.order_number || ""}?`}
        message="This cancels the order cleanly while retaining payment records (customer cancellations are non-refundable; use kitchen rejection for auto-refunds)."
        confirmLabel="Cancel Order"
        busy={cancelling}
        onCancel={() => setCancelOrderTarget(null)}
        onConfirm={async () => {
          if (!cancelOrderTarget) return;
          setCancelling(true);
          try {
            await api.post(`/orders/${cancelOrderTarget.id}/cancel`, {
              reason: "Cancelled by college administrator",
            });
            pushToast("Order cancelled (payment record retained)", "info");
            setCancelOrderTarget(null);
            refetchOrders();
          } catch (err) {
            pushToast(getApiError(err), "error");
          } finally {
            setCancelling(false);
          }
        }}
      />
    </div>
  );
};
