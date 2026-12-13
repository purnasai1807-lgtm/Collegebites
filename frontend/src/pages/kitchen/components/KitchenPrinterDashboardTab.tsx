import React, { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  ClipboardList,
  Eye,
  PauseCircle,
  Play,
  Plus,
  Printer,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Wifi,
  WifiOff,
} from "lucide-react";
import { api, getApiError } from "../../../api/client";
import { ReceiptSlip } from "../../../components/receipt/ReceiptSlip";
import { Badge, Button, Card, Input, Modal, Select, useToast } from "../../../components/ui/Primitives";
import { useAppStore } from "../../../store/useAppStore";
import type { KitchenPrintDashboard, PrintAttempt, PrintJob, ReceiptSnapshot } from "../../../types";

interface Props {
  activeCanteenId: string;
}

export const KitchenPrinterDashboardTab: React.FC<Props> = ({ activeCanteenId }) => {
  const { pushToast } = useToast();
  const user = useAppStore((s) => s.user);
  const canRegisterPrinter = Boolean(
    user?.roles?.some((r) => ["super_admin", "college_admin", "canteen_manager"].includes(r))
  );

  const [scope, setScope] = useState<"all" | "kitchen" | "counter">("all");
  const [statusFilter, setStatusFilter] = useState<string>("all");
  const [busyJobId, setBusyJobId] = useState<string | null>(null);
  const [probingPrinterId, setProbingPrinterId] = useState<string | null>(null);
  const [previewReceipt, setPreviewReceipt] = useState<ReceiptSnapshot | null>(null);
  const [reassignJobId, setReassignJobId] = useState<string | null>(null);
  const [reassignPrinterId, setReassignPrinterId] = useState<string>("");

  // Attempts Audit Modal
  const [attemptsJob, setAttemptsJob] = useState<PrintJob | null>(null);
  const [attemptsList, setAttemptsList] = useState<PrintAttempt[]>([]);
  const [attemptsLoading, setAttemptsLoading] = useState(false);

  // Reconcile Uncertain / Interrupted Job Modal
  const [reconcileJob, setReconcileJob] = useState<PrintJob | null>(null);
  const [reconcileResolution, setReconcileResolution] = useState<"confirm_printed" | "authorized_reprint" | "cancel">(
    "confirm_printed"
  );
  const [reconcileReason, setReconcileReason] = useState("");
  const [reconcileBusy, setReconcileBusy] = useState(false);

  // Register Printer / Local Agent Modal State
  const [regOpen, setRegOpen] = useState(false);
  const [devDept, setDevDept] = useState<"kitchen" | "counter">("kitchen");
  const [devName, setDevName] = useState("Kitchen Main 80mm Thermal Printer");
  const [connType, setConnType] = useState<"local_usb" | "local_serial" | "network_escpos" | "os_spooler">("local_usb");
  const [netHost, setNetHost] = useState("192.168.1.200");
  const [netPort, setNetPort] = useState("9100");
  const [paperWidth, setPaperWidth] = useState<"80mm" | "58mm">("80mm");
  const [supportsResume, setSupportsResume] = useState(true);
  const [regBusy, setRegBusy] = useState(false);
  const [createdCreds, setCreatedCreds] = useState<{ agent_id: string; agent_token: string } | null>(null);

  const { data: dashboard, isLoading, refetch } = useQuery<KitchenPrintDashboard>({
    queryKey: ["print-management-dashboard", activeCanteenId, scope, statusFilter],
    enabled: Boolean(activeCanteenId),
    staleTime: 3000,
    refetchInterval: 5000,
    refetchIntervalInBackground: false,
    queryFn: async () => {
      const qs = new URLSearchParams({ canteen_id: activeCanteenId, scope });
      if (statusFilter !== "all") qs.set("status", statusFilter);
      return (await api.get(`/printing/dashboard?${qs.toString()}`)).data;
    },
  });

  const handleProbePrinter = async (printerId: string) => {
    setProbingPrinterId(printerId);
    try {
      await api.post(`/printing/printers/${printerId}/probe`);
      pushToast("Printer status probed & updated", "success");
      refetch();
    } catch (err) {
      pushToast(getApiError(err, "Printer probe failed"), "error");
    } finally {
      setProbingPrinterId(null);
    }
  };

  const handleRetryJob = async (job: PrintJob) => {
    setBusyJobId(job.id);
    try {
      await api.post(`/printing/jobs/${job.id}/retry`);
      pushToast(`Retrying print job for ${job.order_number || job.order_id}`, "success");
      refetch();
    } catch (err) {
      pushToast(getApiError(err, "Retry failed"), "error");
    } finally {
      setBusyJobId(null);
    }
  };

  const handleResumeJob = async (job: PrintJob) => {
    setBusyJobId(job.id);
    try {
      await api.post(`/printing/kitchen/jobs/${job.id}/resume`);
      pushToast(`Resumed print job for ${job.order_number || job.order_id}`, "success");
      refetch();
    } catch (err) {
      pushToast(getApiError(err, "Resume failed"), "error");
    } finally {
      setBusyJobId(null);
    }
  };

  const handleReassignJob = async (job: PrintJob) => {
    if (!reassignPrinterId) {
      pushToast("Select a target printer first", "error");
      return;
    }
    setBusyJobId(job.id);
    try {
      await api.post(`/printing/kitchen/jobs/${job.id}/reassign`, {
        printer_device_id: reassignPrinterId,
      });
      pushToast("Print job reassigned safely", "success");
      setReassignJobId(null);
      setReassignPrinterId("");
      refetch();
    } catch (err) {
      pushToast(getApiError(err, "Printer reassignment failed"), "error");
    } finally {
      setBusyJobId(null);
    }
  };

  const handlePausePrinter = async (printerId: string) => {
    try {
      await api.post(`/printing/kitchen/printers/${printerId}/pause`);
      pushToast("Printer paused", "success");
      refetch();
    } catch (err) {
      pushToast(getApiError(err, "Could not pause printer"), "error");
    }
  };

  const handleResumePrinter = async (printerId: string) => {
    try {
      await api.post(`/printing/kitchen/printers/${printerId}/resume`);
      pushToast("Printer resume requested", "success");
      refetch();
    } catch (err) {
      pushToast(getApiError(err, "Could not resume printer"), "error");
    }
  };

  const handleControlledReprint = async (job: PrintJob) => {
    const ref = job.order_number || job.order_id;
    const copyType = job.job_type === "customer_receipt" ? "customer" : "kitchen";
    setBusyJobId(job.id);
    try {
      await api.post(`/printing/receipts/${encodeURIComponent(ref)}/reprint`, {
        copy_type: copyType,
        reason: `Authorized ${copyType} reprint from Print Management Dashboard`,
      });
      pushToast(`Queued DUPLICATE COPY / REPRINT (${copyType}) for ${ref}`, "success");
      refetch();
    } catch (err) {
      pushToast(getApiError(err, "Authorized reprint failed"), "error");
    } finally {
      setBusyJobId(null);
    }
  };

  const handleViewAttempts = async (job: PrintJob) => {
    setAttemptsJob(job);
    setAttemptsLoading(true);
    try {
      const res = await api.get<PrintAttempt[]>(`/printing/jobs/${job.id}/attempts`);
      setAttemptsList(res.data || []);
    } catch (err) {
      setAttemptsList([]);
      pushToast(getApiError(err, "Could not load print attempts"), "error");
    } finally {
      setAttemptsLoading(false);
    }
  };

  const handleReconcileSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!reconcileJob || !reconcileReason.trim()) return;
    setReconcileBusy(true);
    try {
      await api.post(`/printing/jobs/${reconcileJob.id}/reconcile`, {
        resolution: reconcileResolution,
        reason: reconcileReason.trim(),
      });
      pushToast(`Print job reconciled (${reconcileResolution.replace(/_/g, " ")})`, "success");
      setReconcileJob(null);
      setReconcileReason("");
      refetch();
    } catch (err) {
      pushToast(getApiError(err, "Reconciliation failed"), "error");
    } finally {
      setReconcileBusy(false);
    }
  };

  const handleViewIdenticalReceipt = async (job: PrintJob) => {
    const ref = job.order_number || job.order_id;
    setBusyJobId(job.id);
    try {
      const res = await api.get<ReceiptSnapshot>(`/tokens/receipts/${encodeURIComponent(ref)}`);
      setPreviewReceipt(res.data);
    } catch (err) {
      pushToast(getApiError(err, "Could not load receipt"), "error");
    } finally {
      setBusyJobId(null);
    }
  };

  const handleRegisterPrinter = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeCanteenId) return;
    setRegBusy(true);
    try {
      const res = await api.post("/printing/kitchen/printers/register", {
        canteen_id: activeCanteenId,
        department: devDept,
        device_name: devName,
        connection_type: connType,
        network_host: connType === "network_escpos" ? netHost : null,
        network_port: connType === "network_escpos" ? Number(netPort || 9100) : null,
        paper_width: paperWidth,
        supports_realtime_status: connType !== "os_spooler",
        supports_resume_offset: supportsResume && connType !== "os_spooler",
      });
      setCreatedCreds({ agent_id: res.data.agent_id, agent_token: res.data.agent_token });
      pushToast(`${devDept === "kitchen" ? "Kitchen" : "Counter"} thermal printer registered!`, "success");
      refetch();
    } catch (err) {
      pushToast(getApiError(err, "Failed to register thermal printer"), "error");
    } finally {
      setRegBusy(false);
    }
  };

  const summary = dashboard?.summary;
  const printers = dashboard?.printers || [];
  const jobs = dashboard?.jobs || [];

  const statusTone = (status: string): "green" | "amber" | "red" | "blue" | "slate" => {
    if (status === "completed") return "green";
    if (status === "printing") return "blue";
    if (status === "paused" || status === "interrupted" || status === "outcome_unknown" || status === "retry_pending")
      return "amber";
    if (status === "failed") return "red";
    return "slate";
  };

  const deliveryStageTone = (stage?: string, confirmed?: boolean): "green" | "blue" | "amber" | "slate" => {
    if (confirmed || stage === "confirmed") return "green";
    if (stage === "transmitted" || stage === "completed") return "blue";
    if (stage === "uncertain") return "amber";
    return "slate";
  };

  return (
    <div className="space-y-4">
      <Card className="p-4 flex flex-wrap items-center justify-between gap-3 border-emerald-200 bg-emerald-50/60">
        <div>
          <h2 className="font-extrabold text-sm text-slate-900 flex items-center gap-2">
            <Printer className="h-4 w-4 text-[#76010d]" />
            Print Management Dashboard — Customer &amp; Kitchen Automatic Queues
          </h2>
          <p className="text-xs text-slate-600 mt-0.5">
            Every verified payment automatically creates durable <b>Customer</b> and <b>Kitchen</b> print jobs with
            hardware-error recovery, byte-offset resume, attempt auditing, and controlled reconciliation.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex rounded-lg border border-slate-200 bg-white p-0.5 text-xs">
            {(
              [
                { id: "all", label: "All Receipts" },
                { id: "kitchen", label: "Kitchen" },
                { id: "counter", label: "Customer" },
              ] as const
            ).map((tab) => (
              <button
                key={tab.id}
                type="button"
                onClick={() => setScope(tab.id)}
                className={`rounded-md px-2.5 py-1 font-bold transition-colors ${
                  scope === tab.id ? "bg-[#380106] text-white" : "text-slate-600 hover:bg-slate-100"
                }`}
              >
                {tab.label}
              </button>
            ))}
          </div>
          <Button size="sm" variant="outline" onClick={() => refetch()}>
            <RefreshCw className="h-3.5 w-3.5" /> Refresh
          </Button>
          {canRegisterPrinter && (
            <Button
              size="sm"
              variant="primary"
              onClick={() => {
                setCreatedCreds(null);
                setRegOpen(true);
              }}
            >
              <Plus className="h-3.5 w-3.5" /> Register Printer
            </Button>
          )}
        </div>
      </Card>

      {/* Summary KPI Row */}
      <div className="grid gap-3 grid-cols-2 sm:grid-cols-4 lg:grid-cols-7">
        <Card className="p-3">
          <div className="text-[11px] font-bold uppercase text-slate-500">Total Print Jobs</div>
          <div className="mt-1 text-2xl font-black text-slate-900">{summary?.total_jobs ?? 0}</div>
          <div className="text-[10px] text-slate-500">
            Cust: {summary?.customer_receipt_count ?? 0} • Kit: {summary?.kitchen_receipt_count ?? 0}
          </div>
        </Card>
        <Card className="p-3">
          <div className="text-[11px] font-bold uppercase text-emerald-700">Printed</div>
          <div className="mt-1 text-2xl font-black text-emerald-700">{summary?.completed_count ?? 0}</div>
        </Card>
        <Card className="p-3">
          <div className="text-[11px] font-bold uppercase text-slate-500">Pending Queue</div>
          <div className="mt-1 text-2xl font-black text-slate-900">
            {(summary?.pending_count ?? 0) + (summary?.retry_pending_count ?? 0)}
          </div>
        </Card>
        <Card className="p-3">
          <div className="text-[11px] font-bold uppercase text-amber-700">Interrupted / Paused</div>
          <div className="mt-1 text-2xl font-black text-amber-700">
            {(summary?.paused_count ?? 0) + (summary?.interrupted_count ?? 0)}
          </div>
        </Card>
        <Card className="p-3">
          <div className="text-[11px] font-bold uppercase text-red-700">Failed</div>
          <div className="mt-1 text-2xl font-black text-red-700">{summary?.failed_count ?? 0}</div>
        </Card>
        <Card className="p-3">
          <div className="text-[11px] font-bold uppercase text-amber-700">Uncertain Outcome</div>
          <div className="mt-1 text-2xl font-black text-amber-700">{summary?.outcome_unknown_count ?? 0}</div>
        </Card>
        <Card className="p-3">
          <div className="text-[11px] font-bold uppercase text-slate-500">Printers Online</div>
          <div className="mt-1 text-2xl font-black text-slate-900">
            {summary?.online_printers ?? 0}/{summary?.total_printers ?? 0}
          </div>
          <div className="text-[10px] text-blue-700 truncate">
            {summary?.currently_printing_token ? `Printing ${summary.currently_printing_token}` : "Idle"}
          </div>
        </Card>
      </div>

      {/* Registered Printers Live Hardware Status */}
      <Card className="p-4 space-y-3">
        <div className="flex items-center justify-between">
          <h3 className="font-extrabold text-sm text-slate-900">Registered Thermal Printers ({printers.length})</h3>
          <span className="text-xs text-slate-500">Auto-refreshes every 5s while visible</span>
        </div>
        {printers.length === 0 ? (
          <div className="rounded-xl border border-dashed border-slate-300 p-4 text-xs text-slate-600">
            No thermal print agent registered for this scope yet. Confirmed receipts remain durably persisted in
            PostgreSQL and will print automatically in FIFO order once a printer connects.
          </div>
        ) : (
          <div className="grid gap-3 md:grid-cols-2">
            {printers.map((p) => {
              const flags = p.hardware_flags || {};
              const activeFlags = Object.entries(flags)
                .filter(([, v]) => Boolean(v))
                .map(([k]) => k.replace(/_/g, " "));
              return (
                <div key={p.id} className="rounded-xl border border-slate-200 p-3.5 space-y-2 bg-white">
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <div className="flex items-center gap-1.5">
                        <span className="font-bold text-sm text-slate-900">{p.device_name}</span>
                        <Badge tone={p.department === "counter" ? "blue" : "slate"}>{p.department.toUpperCase()}</Badge>
                      </div>
                      <div className="text-[11px] font-mono text-slate-500">
                        {p.agent_id} • {p.connection_type} • {p.paper_width}
                      </div>
                    </div>
                    <div className="flex flex-wrap gap-1.5 justify-end">
                      <Badge tone={p.is_connected ? "green" : "red"}>
                        {p.is_connected ? <Wifi className="h-3 w-3 inline mr-1" /> : <WifiOff className="h-3 w-3 inline mr-1" />}
                        {p.is_connected ? "Connected" : "Disconnected"}
                      </Badge>
                      <Badge tone={p.is_online ? "green" : "slate"}>{p.is_online ? "Online" : "Offline"}</Badge>
                      <Badge tone={p.paper_status === "out_of_paper" ? "red" : p.paper_status === "low" ? "amber" : "green"}>
                        Paper: {p.paper_status.replace(/_/g, " ")}
                      </Badge>
                    </div>
                  </div>
                  <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-500 border-t border-slate-100 pt-2">
                    <span>
                      Active Order: <b>{p.current_order_number || "None"}</b>
                    </span>
                    <span>
                      Last Successful Print:{" "}
                      <b>{p.last_successful_print_at ? new Date(p.last_successful_print_at).toLocaleTimeString() : "None yet"}</b>
                    </span>
                  </div>
                  {activeFlags.length > 0 && (
                    <div className="flex flex-wrap gap-1">
                      {activeFlags.map((fl) => (
                        <Badge key={fl} tone="red">
                          {fl}
                        </Badge>
                      ))}
                    </div>
                  )}
                  {p.paper_status === "out_of_paper" && (
                    <div className="rounded-lg bg-amber-50 border border-amber-200 p-2 text-xs text-amber-900 flex items-center gap-2">
                      <AlertTriangle className="h-4 w-4 text-amber-700 shrink-0" />
                      Paper roll empty — interrupted/paused jobs are preserved and will resume automatically once reloaded.
                    </div>
                  )}
                  {p.last_error && (
                    <div className="text-[11px] text-red-700 bg-red-50 rounded-lg px-2 py-1">{p.last_error}</div>
                  )}
                  <div className="flex flex-wrap justify-end gap-2">
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={probingPrinterId === p.id}
                      onClick={() => void handleProbePrinter(p.id)}
                    >
                      <Activity className="h-3.5 w-3.5" /> Check Status
                    </Button>
                    {canRegisterPrinter &&
                      (p.status === "paused" ? (
                        <Button size="sm" variant="primary" onClick={() => handleResumePrinter(p.id)}>
                          <Play className="h-3.5 w-3.5" /> Resume Printer
                        </Button>
                      ) : (
                        <Button size="sm" variant="outline" onClick={() => handlePausePrinter(p.id)}>
                          <PauseCircle className="h-3.5 w-3.5" /> Pause Printer
                        </Button>
                      ))}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </Card>

      {/* Queue Jobs Table */}
      <Card className="p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="font-extrabold text-sm text-slate-900">Persistent Print Queue ({jobs.length})</h3>
          <div className="flex flex-wrap gap-1.5">
            {(
              ["all", "pending", "printing", "paused", "interrupted", "completed", "failed", "outcome_unknown", "cancelled"] as const
            ).map((st) => (
              <button
                key={st}
                type="button"
                onClick={() => setStatusFilter(st)}
                className={`rounded-lg px-2.5 py-1 text-xs font-bold capitalize ${
                  statusFilter === st ? "bg-slate-900 text-white" : "bg-slate-100 text-slate-700 hover:bg-slate-200"
                }`}
              >
                {st.replace(/_/g, " ")}
              </button>
            ))}
          </div>
        </div>

        {isLoading ? (
          <div className="py-8 text-center text-xs text-slate-500">Loading print queue...</div>
        ) : jobs.length === 0 ? (
          <div className="py-8 text-center text-xs text-slate-500">No print jobs match this filter.</div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs border-collapse">
              <thead>
                <tr className="border-b border-slate-200 text-slate-500 uppercase text-[10px]">
                  <th className="py-2 pr-3">Order &amp; Token</th>
                  <th className="py-2 pr-3">Type</th>
                  <th className="py-2 pr-3">Status &amp; Stage</th>
                  <th className="py-2 pr-3">Progress</th>
                  <th className="py-2 pr-3">Printer</th>
                  <th className="py-2 pr-3">Retries / Failure</th>
                  <th className="py-2 text-right">Authorized Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {jobs.map((j) => {
                  const expectedDept = j.job_type === "customer_receipt" ? "counter" : "kitchen";
                  const eligiblePrinters = printers.filter(
                    (p) => p.department === expectedDept && p.id !== j.printer_device_id
                  );
                  return (
                    <tr key={j.id} className="hover:bg-slate-50/80">
                      <td className="py-2.5 pr-3">
                        <div className="font-extrabold text-slate-900">
                          {j.pickup_token_code || "—"} • {j.order_number || j.order_id.slice(0, 8)}
                        </div>
                        <div className="text-[11px] text-slate-500">
                          ₹{j.total_amount || "0.00"} {j.is_reprint ? "• DUPLICATE / REPRINT" : ""}
                        </div>
                      </td>
                      <td className="py-2.5 pr-3">
                        <Badge tone={j.job_type === "customer_receipt" ? "blue" : "slate"}>
                          {j.job_type === "customer_receipt" ? "CUSTOMER" : j.job_type === "kot" ? "KOT" : "KITCHEN"}
                        </Badge>
                      </td>
                      <td className="py-2.5 pr-3 space-y-1">
                        <div>
                          <Badge tone={statusTone(j.status)}>{j.status.replace(/_/g, " ").toUpperCase()}</Badge>
                        </div>
                        <div>
                          <Badge tone={deliveryStageTone(j.delivery_stage, j.completion_confirmed)}>
                            {j.completion_confirmed
                              ? "CONFIRMED"
                              : (j.delivery_stage || "queued").toUpperCase()}
                          </Badge>
                        </div>
                      </td>
                      <td className="py-2.5 pr-3 font-mono text-[11px] text-slate-700">
                        <div>
                          Seg {j.last_printed_segment_index}/{j.total_segments} ({j.last_printed_byte_offset}/{j.total_bytes} B)
                        </div>
                        <div className="text-[10px] text-slate-500">{j.confirmation_source || j.resume_mode}</div>
                      </td>
                      <td className="py-2.5 pr-3 text-[11px] text-slate-700">
                        <div>{j.printer_name || j.printer_target}</div>
                        <div className="text-[10px] text-slate-400">{j.paper_width}</div>
                      </td>
                      <td className="py-2.5 pr-3 text-[11px]">
                        <div>
                          Retries: {j.retry_count}/{j.max_retries}
                        </div>
                        {(j.failure_code || j.paused_reason || j.error_message || j.reconciliation_notes) && (
                          <div
                            className="text-red-700 max-w-xs truncate"
                            title={j.error_message || j.paused_reason || j.reconciliation_notes || ""}
                          >
                            {j.failure_code ? `[${j.failure_code}] ` : ""}
                            {j.paused_reason || j.error_message || j.reconciliation_notes}
                          </div>
                        )}
                      </td>
                      <td className="py-2.5 text-right">
                        <div className="inline-flex flex-wrap gap-1.5 justify-end">
                          <Button
                            size="sm"
                            variant="outline"
                            disabled={busyJobId === j.id}
                            onClick={() => handleViewIdenticalReceipt(j)}
                          >
                            <Eye className="h-3.5 w-3.5" /> Receipt
                          </Button>
                          <Button
                            size="sm"
                            variant="ghost"
                            disabled={busyJobId === j.id}
                            onClick={() => void handleViewAttempts(j)}
                          >
                            <ClipboardList className="h-3.5 w-3.5" /> Attempts
                          </Button>
                          {(j.status === "paused" || j.status === "interrupted") && (
                            <Button
                              size="sm"
                              variant="primary"
                              disabled={busyJobId === j.id}
                              onClick={() => handleResumeJob(j)}
                            >
                              <Play className="h-3.5 w-3.5" /> Resume
                            </Button>
                          )}
                          {(j.status === "failed" || j.status === "pending" || j.status === "queued" || j.status === "retry_pending") && (
                            <Button
                              size="sm"
                              variant={j.status === "failed" ? "danger" : "outline"}
                              disabled={busyJobId === j.id}
                              onClick={() => handleRetryJob(j)}
                            >
                              <RotateCcw className="h-3.5 w-3.5" /> Retry
                            </Button>
                          )}
                          {["outcome_unknown", "interrupted", "paused", "failed"].includes(j.status) && (
                            <Button
                              size="sm"
                              variant={j.status === "outcome_unknown" ? "danger" : "outline"}
                              disabled={busyJobId === j.id}
                              onClick={() => {
                                setReconcileJob(j);
                                setReconcileResolution(
                                  j.status === "outcome_unknown" ? "confirm_printed" : "authorized_reprint"
                                );
                                setReconcileReason("");
                              }}
                            >
                              <ShieldCheck className="h-3.5 w-3.5" /> Reconcile
                            </Button>
                          )}
                          {["pending", "queued", "failed", "paused", "interrupted", "outcome_unknown"].includes(j.status) &&
                            eligiblePrinters.length > 0 &&
                            (reassignJobId === j.id ? (
                              <>
                                <Select
                                  value={reassignPrinterId}
                                  onChange={(e) => setReassignPrinterId(e.target.value)}
                                  className="min-w-[140px]"
                                >
                                  <option value="">Select printer</option>
                                  {eligiblePrinters.map((p) => (
                                    <option key={p.id} value={p.id}>
                                      {p.device_name}
                                    </option>
                                  ))}
                                </Select>
                                <Button
                                  size="sm"
                                  variant="primary"
                                  disabled={busyJobId === j.id || !reassignPrinterId}
                                  onClick={() => handleReassignJob(j)}
                                >
                                  Confirm
                                </Button>
                                <Button
                                  size="sm"
                                  variant="outline"
                                  onClick={() => {
                                    setReassignJobId(null);
                                    setReassignPrinterId("");
                                  }}
                                >
                                  Cancel
                                </Button>
                              </>
                            ) : (
                              <Button
                                size="sm"
                                variant="outline"
                                disabled={busyJobId === j.id}
                                onClick={() => {
                                  setReassignJobId(j.id);
                                  setReassignPrinterId("");
                                }}
                              >
                                Reassign
                              </Button>
                            ))}
                          {j.status === "completed" && (
                            <Button
                              size="sm"
                              variant="outline"
                              disabled={busyJobId === j.id}
                              onClick={() => handleControlledReprint(j)}
                            >
                              <Printer className="h-3.5 w-3.5" /> Reprint
                            </Button>
                          )}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {/* Receipt Preview Modal */}
      <Modal
        open={Boolean(previewReceipt)}
        onClose={() => setPreviewReceipt(null)}
        title={`Canonical Receipt • ${previewReceipt?.order_number || ""}`}
      >
        {previewReceipt && <ReceiptSlip receipt={previewReceipt} allowStaffReprint onPrinted={() => refetch()} />}
      </Modal>

      {/* Print Attempts Audit Modal */}
      <Modal
        open={Boolean(attemptsJob)}
        onClose={() => setAttemptsJob(null)}
        title={`Print Attempt History • ${attemptsJob?.order_number || ""}`}
      >
        {attemptsLoading ? (
          <div className="py-6 text-center text-xs text-slate-500">Loading print attempts...</div>
        ) : attemptsList.length === 0 ? (
          <div className="py-6 text-center text-xs text-slate-500">No print attempts recorded yet for this job.</div>
        ) : (
          <div className="space-y-2 max-h-80 overflow-y-auto text-xs">
            {attemptsList.map((a) => (
              <div key={a.id} className="rounded-lg border border-slate-200 p-2.5 bg-slate-50 space-y-1">
                <div className="flex items-center justify-between">
                  <span className="font-bold text-slate-900">Attempt #{a.attempt_number}</span>
                  <div className="flex items-center gap-1.5">
                    <Badge tone={statusTone(a.status)}>{a.status.toUpperCase()}</Badge>
                    <Badge tone={deliveryStageTone(a.delivery_stage, a.completion_confirmed)}>
                      {a.delivery_stage.toUpperCase()}
                    </Badge>
                  </div>
                </div>
                <div className="text-[11px] text-slate-600">
                  Segments: {a.segments_sent} • Bytes: {a.bytes_sent} • Source: {a.confirmation_source || "n/a"}
                </div>
                {a.failure_reason && <div className="text-[11px] text-red-700">{a.failure_reason}</div>}
                <div className="text-[10px] font-mono text-slate-400">
                  Started: {new Date(a.started_at).toLocaleString()}
                </div>
              </div>
            ))}
          </div>
        )}
      </Modal>

      {/* Reconcile Uncertain / Interrupted Job Modal */}
      <Modal
        open={Boolean(reconcileJob)}
        onClose={() => setReconcileJob(null)}
        title={`Reconcile Print Job • ${reconcileJob?.order_number || ""}`}
      >
        <form onSubmit={handleReconcileSubmit} className="space-y-3 text-xs">
          <div className="rounded-lg bg-amber-50 border border-amber-200 p-2.5 text-amber-950">
            Inspect the physical printer tray before choosing an action. Every reconciliation is permanently audited.
          </div>
          <div>
            <label className="mb-1 block font-bold text-slate-700">Resolution Action</label>
            <Select
              value={reconcileResolution}
              onChange={(e) => setReconcileResolution(e.target.value as any)}
            >
              <option value="confirm_printed">Confirm Physically Printed (Mark Confirmed)</option>
              <option value="authorized_reprint">Issue Authorized Full Reprint (DUPLICATE COPY / REPRINT)</option>
              {canRegisterPrinter && <option value="cancel">Authorized Cancel Print Job (Manager Only)</option>}
            </Select>
          </div>
          <div>
            <label className="mb-1 block font-bold text-slate-700">Audit Reason (Required)</label>
            <Input
              value={reconcileReason}
              onChange={(e) => setReconcileReason(e.target.value)}
              placeholder="e.g. Verified physical slip printed intact / paper torn halfway"
              required
            />
          </div>
          <Button type="submit" variant="primary" className="w-full" disabled={reconcileBusy || reconcileReason.trim().length < 3}>
            {reconcileBusy ? "Recording Reconciliation..." : "Confirm Audited Resolution"}
          </Button>
        </form>
      </Modal>

      {/* Register Thermal Printer Modal */}
      <Modal
        open={regOpen}
        onClose={() => setRegOpen(false)}
        title="Register Thermal Printer & Local Print Agent"
      >
        {createdCreds ? (
          <div className="space-y-3 text-xs">
            <div className="rounded-xl bg-emerald-50 border border-emerald-200 p-3 text-emerald-900 flex items-start gap-2">
              <CheckCircle2 className="h-4 w-4 text-emerald-700 shrink-0 mt-0.5" />
              <div>
                Printer registered! Copy these credentials into <code>print-agent/.env</code> on your campus PC. The
                token is displayed only once.
              </div>
            </div>
            <div className="rounded-xl bg-slate-900 text-slate-100 p-3 font-mono text-[11px] space-y-1 break-all">
              <div>PRINT_AGENT_ID={createdCreds.agent_id}</div>
              <div>PRINT_AGENT_TOKEN={createdCreds.agent_token}</div>
            </div>
            <Button variant="primary" className="w-full" onClick={() => setRegOpen(false)}>
              Done
            </Button>
          </div>
        ) : (
          <form onSubmit={handleRegisterPrinter} className="space-y-3">
            <div>
              <label className="mb-1 block text-xs font-bold text-slate-700">Department / Receipt Role</label>
              <Select
                value={devDept}
                onChange={(e) => {
                  const next = e.target.value as "kitchen" | "counter";
                  setDevDept(next);
                  setDevName(
                    next === "kitchen" ? "Kitchen Main 80mm Thermal Printer" : "Counter Customer Receipt Printer"
                  );
                }}
              >
                <option value="kitchen">Kitchen Printer (Kitchen Prep Receipts &amp; KOT)</option>
                <option value="counter">Counter Printer (Customer Receipts)</option>
              </Select>
            </div>
            <div>
              <label className="mb-1 block text-xs font-bold text-slate-700">Printer Name</label>
              <Input value={devName} onChange={(e) => setDevName(e.target.value)} required />
            </div>
            <div className="grid gap-3 grid-cols-2">
              <div>
                <label className="mb-1 block text-xs font-bold text-slate-700">Connection Type</label>
                <Select value={connType} onChange={(e) => setConnType(e.target.value as any)}>
                  <option value="local_usb">Local USB / Print Agent</option>
                  <option value="local_serial">Local Serial (COM / ttyUSB)</option>
                  <option value="network_escpos">Network ESC/POS (TCP 9100)</option>
                  <option value="os_spooler">OS Spooler (Windows/CUPS)</option>
                </Select>
              </div>
              <div>
                <label className="mb-1 block text-xs font-bold text-slate-700">Paper Width</label>
                <Select value={paperWidth} onChange={(e) => setPaperWidth(e.target.value as any)}>
                  <option value="80mm">80mm Thermal Roll</option>
                  <option value="58mm">58mm Thermal Roll</option>
                </Select>
              </div>
            </div>
            {connType === "network_escpos" && (
              <div className="grid gap-3 grid-cols-3">
                <div className="col-span-2">
                  <label className="mb-1 block text-xs font-bold text-slate-700">Printer IP / Host</label>
                  <Input value={netHost} onChange={(e) => setNetHost(e.target.value)} required />
                </div>
                <div>
                  <label className="mb-1 block text-xs font-bold text-slate-700">Port</label>
                  <Input value={netPort} onChange={(e) => setNetPort(e.target.value)} required />
                </div>
              </div>
            )}
            <label className="flex items-center gap-2 text-xs text-slate-700">
              <input
                type="checkbox"
                checked={supportsResume}
                onChange={(e) => setSupportsResume(e.target.checked)}
                disabled={connType === "os_spooler"}
              />
              <span>Hardware supports ESC/POS real-time paper sensor &amp; byte-offset resume</span>
            </label>
            <Button type="submit" variant="primary" className="w-full" disabled={regBusy}>
              {regBusy ? "Registering..." : "Create Printer & Generate Agent Credentials"}
            </Button>
          </form>
        )}
      </Modal>
    </div>
  );
};
