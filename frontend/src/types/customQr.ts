export type CustomQRStatus =
  | "CREATED"
  | "PENDING"
  | "PROCESSING"
  | "SUCCESS"
  | "FAILED"
  | "EXPIRED"
  | "CANCELLED"
  | "REFUND_PENDING"
  | "REFUNDED"
  | "REVIEW_REQUIRED";

export interface CustomQRConfigStatus {
  enabled: boolean;
  environment: "sandbox" | "live" | string;
  provider_name: string;
  activation_state: "disabled" | "awaiting_credentials" | "awaiting_provider_docs" | "mock_dev_only" | "ready" | string;
  credentials_configured: boolean;
  webhook_secret_configured: boolean;
  merchant_id_configured: boolean;
  endpoints_configured: boolean;
  https_enforced: boolean;
  mock_active: boolean;
  supports_refunds: boolean;
  supports_single_use: boolean;
  currency: string;
  country: string;
  qr_expiry_minutes: number;
  webhook_url: string;
  missing_fields: string[];
  warnings: string[];
  can_generate_qr: boolean;
}

export interface CustomQRPaymentAttempt {
  id: string;
  attempt_number: number;
  merchant_attempt_reference: string;
  qr_reference?: string | null;
  status: CustomQRStatus;
  is_active: boolean;
  expires_at?: string | null;
  completed_at?: string | null;
  failure_reason?: string | null;
  created_at?: string | null;
}

export interface CustomQRPayment {
  id: string;
  order_id: string;
  order_number?: string | null;
  student_id?: string | null;
  canteen_id: string;
  provider_name: string;
  environment: string;
  merchant_reference: string;
  provider_payment_reference?: string | null;
  provider_transaction_reference?: string | null;
  qr_reference?: string | null;
  qr_payload?: string | null;
  qr_image_url?: string | null;
  qr_format?: string | null;
  single_use: boolean;
  amount: string;
  currency: string;
  status: CustomQRStatus;
  refund_status: string;
  refunded_amount: string;
  attempt_count: number;
  expires_at?: string | null;
  remaining_seconds: number;
  verified_at?: string | null;
  cancelled_at?: string | null;
  failure_code?: string | null;
  failure_reason?: string | null;
  review_reason?: string | null;
  order_status?: string | null;
  order_payment_status?: string | null;
  pickup_token_id?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
  attempts?: CustomQRPaymentAttempt[];
}

export interface CustomQRAdminSummary {
  total_transactions: number;
  successful_transactions: number;
  pending_transactions: number;
  failed_transactions: number;
  expired_transactions: number;
  review_required_transactions: number;
  refund_transactions: number;
  daily_revenue: string;
  monthly_revenue: string;
  refund_total: string;
  success_rate_percent: number;
  failure_rate_percent: number;
  last_successful_transaction_at?: string | null;
  configuration: CustomQRConfigStatus;
}

export interface CustomQRWebhookEvent {
  id: string;
  provider_name: string;
  event_id: string;
  event_type: string;
  custom_qr_payment_id?: string | null;
  merchant_reference?: string | null;
  provider_transaction_reference?: string | null;
  signature_header_present: boolean;
  signature_verified: boolean;
  replay_check_passed: boolean;
  processed: boolean;
  processing_status: string;
  processing_error?: string | null;
  request_ip?: string | null;
  received_at?: string | null;
  processed_at?: string | null;
}

export interface CustomQRReconciliation {
  id: string;
  custom_qr_payment_id: string;
  order_id: string;
  expected_amount: string;
  provider_amount: string;
  settled_amount?: string;
  discrepancy_amount: string;
  currency: string;
  status: string;
  discrepancy_type: string;
  provider_status?: string | null;
  provider_transaction_reference?: string | null;
  notes?: string | null;
  reconciled_at?: string | null;
}

export interface CustomQRRefund {
  id: string;
  custom_qr_payment_id: string;
  order_id: string;
  refund_reference: string;
  provider_refund_reference?: string | null;
  amount: string;
  currency: string;
  reason: string;
  status: string;
  failure_reason?: string | null;
  completed_at?: string | null;
  created_at?: string | null;
}

export interface CustomQRSettlement {
  id: string;
  provider_name: string;
  settlement_reference: string;
  settlement_date: string;
  gross_amount: string;
  fee_amount: string;
  tax_amount: string;
  net_amount: string;
  currency: string;
  transaction_count: number;
  status: string;
  utr_reference?: string | null;
}

export interface CustomQRAuditLog {
  id: string;
  custom_qr_payment_id?: string | null;
  order_id?: string | null;
  actor_role?: string | null;
  action: string;
  previous_status?: string | null;
  new_status?: string | null;
  ip_address?: string | null;
  details_sanitized: Record<string, unknown>;
  created_at?: string | null;
}

