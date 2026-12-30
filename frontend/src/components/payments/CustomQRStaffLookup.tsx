import React, { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { QrCode, Search, ShieldCheck } from "lucide-react";
import { api } from "../../api/client";
import { shortToken } from "../../utils/token";
import type { CustomQRPayment } from "../../types/customQr";
import { Badge, Button, Card, Input, Select } from "../ui/Primitives";

export const CustomQRStaffLookup: React.FC<{ canteenId?: string }> = ({ canteenId }) => {
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("");

  const { data: rows = [], isFetching, refetch } = useQuery<CustomQRPayment[]>({
    queryKey: ["staff-custom-qr-payments", canteenId, statusFilter, search],
    enabled: open,
    queryFn: async () => {
      const params = new URLSearchParams();
      if (canteenId) params.set("canteen_id", canteenId);
      if (statusFilter) params.set("status", statusFilter);
      if (search.trim()) params.set("search", search.trim());
      params.set("limit", "40");
      return (await api.get(`/payments/custom-qr/staff/payments?${params.toString()}`)).data;
    },
  });

  return (
    <Card className="p-3.5 border-slate-200 space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 text-xs font-extrabold text-slate-800">
          <QrCode className="h-4 w-4 text-[#76010d]" />
          Custom Dynamic UPI QR Verification Lookup (Read-Only)
          <span className="hidden sm:inline-flex items-center gap-1 rounded bg-slate-100 px-2 py-0.5 text-[10px] font-semibold text-slate-600">
            <ShieldCheck className="h-3 w-3" /> Unverified payments cannot be marked paid manually
          </span>
        </div>
        <Button size="sm" variant="outline" onClick={() => setOpen((v) => !v)}>
          {open ? "Hide Lookup" : "Open Lookup"}
        </Button>
      </div>

      {open && (
        <div className="space-y-3 pt-1 border-t border-slate-100">
          <div className="flex flex-wrap gap-2">
            <div className="relative flex-1 min-w-[200px]">
              <Search className="h-3.5 w-3.5 text-slate-400 absolute left-2.5 top-2.5" />
              <Input
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Search order #, merchant ref, QR ref, or provider txn ref"
                className="pl-8 text-xs"
              />
            </div>
            <Select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)} className="w-44 text-xs">
              <option value="">All Statuses</option>
              <option value="SUCCESS">SUCCESS</option>
              <option value="PENDING">PENDING</option>
              <option value="PROCESSING">PROCESSING</option>
              <option value="FAILED">FAILED</option>
              <option value="EXPIRED">EXPIRED</option>
              <option value="REVIEW_REQUIRED">REVIEW_REQUIRED</option>
            </Select>
            <Button size="sm" variant="secondary" disabled={isFetching} onClick={() => void refetch()}>
              Refresh
            </Button>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-200 text-[11px] uppercase text-slate-500">
                <tr>
                  <th className="py-2 pr-3">Order</th>
                  <th className="py-2 pr-3">Token</th>
                  <th className="py-2 pr-3">Merchant Ref</th>
                  <th className="py-2 pr-3">Amount</th>
                  <th className="py-2 pr-3">Status</th>
                  <th className="py-2">Provider Txn</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {rows.length === 0 ? (
                  <tr>
                    <td colSpan={6} className="py-4 text-center text-slate-400">
                      No Custom Dynamic UPI QR payments found.
                    </td>
                  </tr>
                ) : (
                  rows.map((r) => (
                    <tr key={r.id}>
                      <td className="py-2 pr-3 font-mono font-bold text-slate-800">{r.order_number || "-"}</td>
                      <td className="py-2 pr-3 font-mono text-emerald-700 font-bold">{shortToken(r.pickup_token_id) || "-"}</td>
                      <td className="py-2 pr-3 font-mono text-[11px] text-slate-600">{r.merchant_reference}</td>
                      <td className="py-2 pr-3 font-bold">₹{r.amount}</td>
                      <td className="py-2 pr-3">
                        <Badge
                          tone={
                            r.status === "SUCCESS"
                              ? "green"
                              : r.status === "REVIEW_REQUIRED" || r.status === "EXPIRED"
                              ? "amber"
                              : r.status === "FAILED"
                              ? "red"
                              : "blue"
                          }
                        >
                          {r.status}
                        </Badge>
                      </td>
                      <td className="py-2 font-mono text-[11px] text-slate-500">{r.provider_transaction_reference || "—"}</td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </Card>
  );
};

