import React from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import {
  ArrowRight,
  Award,
  Clock,
  CreditCard,
  Package,
  Receipt,
  ShoppingBag,
  User as UserIcon,
  Utensils,
} from "lucide-react";
import { api } from "../../api/client";
import { shortToken } from "../../utils/token";
import { useAppStore } from "../../store/useAppStore";
import type { Order } from "../../types";
import { BrandLogo } from "../../components/branding/BrandLogo";
import { Badge, Button, Card } from "../../components/ui/Primitives";

export const StudentDashboardPage: React.FC = () => {
  const { user } = useAppStore();

  const { data: orders = [] } = useQuery<Order[]>({
    queryKey: ["student-dashboard-orders", user?.id],
    enabled: Boolean(user?.id),
    queryFn: async () => (await api.get("/orders/my-orders")).data,
  });

  const { data: profile } = useQuery<{
    college_id_number?: string | null;
    department?: string | null;
    loyalty_points?: number;
    loyalty_tier?: string;
  }>({
    queryKey: ["student-dashboard-profile", user?.id],
    enabled: Boolean(user?.id),
    queryFn: async () => (await api.get("/customers/profile")).data,
  });

  const activeOrders = orders.filter((o) =>
    ["PAYMENT_PENDING", "PAYMENT_CONFIRMED", "PLACED", "ACCEPTED", "PREPARING", "READY"].includes(o.status)
  );
  const completedCount = orders.filter((o) => o.status === "COMPLETED").length;
  const paidOrders = orders.filter((o) => o.payment_status === "CONFIRMED");
  const totalSpent = paidOrders.reduce((acc, o) => acc + Number(o.total_amount || 0), 0);

  return (
    <div className="mx-auto max-w-6xl px-4 py-6 space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4 rounded-2xl bg-gradient-to-br from-[#380106] via-[#5d010a] to-[#76010d] p-5 text-white">
        <div className="flex items-center gap-3.5">
          <BrandLogo size="md" variant="dark" />
          <div>
            <div className="text-[11px] font-bold uppercase tracking-wider text-[#fdedce]/80">Student Portal</div>
            <h1 className="text-xl sm:text-2xl font-extrabold">Welcome, {user?.full_name}</h1>
            <p className="text-xs text-[#fdedce]/80 mt-0.5">
              {profile?.college_id_number ? `ID: ${profile.college_id_number} • ` : ""}
              {profile?.department ? `${profile.department} • ` : ""}
              {user?.email || user?.phone}
            </p>
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          <Link to="/">
            <Button variant="secondary" size="sm">
              <Utensils className="h-3.5 w-3.5 mr-1" /> Browse Menu
            </Button>
          </Link>
          <Link to="/checkout">
            <Button variant="outline" size="sm" className="border-white/30 text-white hover:bg-white/10">
              <ShoppingBag className="h-3.5 w-3.5 mr-1" /> Cart &amp; Checkout
            </Button>
          </Link>
        </div>
      </div>

      {/* KPI Tiles */}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <Card className="p-4">
          <div className="text-[10px] font-bold uppercase text-slate-500">Active Orders</div>
          <div className="mt-1 text-2xl font-black text-[#76010d]">{activeOrders.length}</div>
        </Card>
        <Card className="p-4">
          <div className="text-[10px] font-bold uppercase text-slate-500">Completed</div>
          <div className="mt-1 text-2xl font-black text-emerald-700">{completedCount}</div>
        </Card>
        <Card className="p-4">
          <div className="text-[10px] font-bold uppercase text-slate-500">Total Paid</div>
          <div className="mt-1 text-2xl font-black text-slate-900">₹{totalSpent.toFixed(0)}</div>
        </Card>
        <Card className="p-4">
          <div className="flex items-center gap-1 text-[10px] font-bold uppercase text-amber-700">
            <Award className="h-3 w-3" /> Loyalty
          </div>
          <div className="mt-1 text-2xl font-black text-amber-700">{profile?.loyalty_points ?? 0}</div>
          <div className="text-[10px] text-slate-500">{profile?.loyalty_tier || "BRONZE"}</div>
        </Card>
      </div>

      {/* Quick Actions */}
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {[
          { to: "/", title: "Order Food", desc: "Browse live menu & place orders", icon: Utensils },
          { to: "/wallet", title: "My Wallet", desc: "Top up & view ledger (spend-only)", icon: CreditCard },
          { to: "/orders", title: "Orders & Receipts", desc: "History, pickup QR & receipts", icon: Receipt },
          { to: "/profile", title: "Profile & Security", desc: "Account details & sessions", icon: UserIcon },
        ].map((item) => {
          const Icon = item.icon;
          return (
            <Link key={item.to} to={item.to}>
              <Card className="p-4 h-full hover:border-[#76010d]/40 transition flex flex-col justify-between gap-2">
                <div className="flex items-center gap-2 font-extrabold text-sm text-slate-900">
                  <Icon className="h-4 w-4 text-[#76010d]" />
                  {item.title}
                </div>
                <div className="text-xs text-slate-500 flex items-center justify-between">
                  <span>{item.desc}</span>
                  <ArrowRight className="h-3.5 w-3.5 text-[#76010d] shrink-0" />
                </div>
              </Card>
            </Link>
          );
        })}
      </div>

      {/* Active Orders */}
      <Card className="p-5 space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="font-extrabold text-sm text-slate-900 flex items-center gap-2">
            <Clock className="h-4 w-4 text-[#76010d]" /> Active Orders ({activeOrders.length})
          </h2>
          <Link to="/orders" className="text-xs font-bold text-[#76010d] hover:underline">
            View All Orders
          </Link>
        </div>
        {activeOrders.length === 0 ? (
          <div className="rounded-xl border border-dashed border-slate-200 p-6 text-center text-xs text-slate-500">
            You have no active orders right now.{" "}
            <Link to="/" className="font-bold text-[#76010d] hover:underline">
              Explore the menu
            </Link>{" "}
            to place one.
          </div>
        ) : (
          <div className="space-y-2">
            {activeOrders.map((o) => (
              <Link
                key={o.id}
                to={`/orders/${o.order_number}`}
                className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-200 p-3 hover:border-[#76010d]/40 transition text-xs"
              >
                <div>
                  <div className="font-bold text-slate-900 flex items-center gap-2">
                    <span>{o.order_number}</span>
                    {o.pickup_token_code && <Badge tone="green">Token {shortToken(o.pickup_token_code)}</Badge>}
                    <Badge tone="blue">{o.status}</Badge>
                  </div>
                  <div className="text-slate-500 mt-0.5">{o.canteen_name}</div>
                </div>
                <div className="font-extrabold text-slate-900">₹{o.total_amount}</div>
              </Link>
            ))}
          </div>
        )}
      </Card>

      {/* Recent Transactions */}
      <Card className="p-5 space-y-3">
        <h2 className="font-extrabold text-sm text-slate-900 flex items-center gap-2">
          <CreditCard className="h-4 w-4 text-emerald-700" /> Recent Transactions
        </h2>
        {orders.length === 0 ? (
          <div className="py-4 text-center text-xs text-slate-400">No transactions yet.</div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-200 text-[10px] font-bold uppercase text-slate-500">
                <tr>
                  <th className="py-2 pr-3">Order</th>
                  <th className="py-2 pr-3">Token</th>
                  <th className="py-2 pr-3">Method</th>
                  <th className="py-2 pr-3">Payment</th>
                  <th className="py-2 text-right">Amount</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {orders.slice(0, 8).map((o) => (
                  <tr key={o.id}>
                    <td className="py-2 pr-3 font-mono font-bold text-slate-800">
                      <Link to={`/orders/${o.order_number}`} className="hover:underline">
                        {o.order_number}
                      </Link>
                    </td>
                    <td className="py-2 pr-3 font-mono text-emerald-700 font-semibold">
                      {shortToken(o.pickup_token_code) || "—"}
                    </td>
                    <td className="py-2 pr-3 uppercase text-[11px] text-slate-600">{o.payment_method}</td>
                    <td className="py-2 pr-3">
                      <Badge tone={o.payment_status === "CONFIRMED" ? "green" : o.payment_status === "FAILED" ? "red" : "amber"}>
                        {o.payment_status}
                      </Badge>
                    </td>
                    <td className="py-2 text-right font-bold text-slate-900">₹{o.total_amount}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
};
