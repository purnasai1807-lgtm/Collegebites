export interface User {
  id: string;
  email?: string | null;
  phone?: string | null;
  full_name: string;
  user_kind: string;
  is_active: boolean;
  is_verified: boolean;
  must_change_password?: boolean;
  password_changed_at?: string | null;
  mfa_enabled?: boolean;
  mfa_required?: boolean;
  last_login_at?: string | null;
  roles: string[];
  permissions: string[];
  assigned_canteen_id?: string | null;
  assigned_counter_id?: string | null;
}

export interface CollegeSettings {
  id: string;
  college_name: string;
  college_short_code: string;
  logo_url?: string | null;
  address?: string | null;
  contact_phone?: string | null;
  contact_email?: string | null;
  default_tax_rate_percent: string;
  currency_symbol: string;
  cancellation_policy_text: string;
  kiosk_enabled: boolean;
  razorpay_enabled: boolean;
  cash_at_counter_enabled: boolean;
  pay_at_pickup_enabled: boolean;
  college_timezone?: string;
}

export interface Counter {
  id: string;
  canteen_id: string;
  name: string;
  code: string;
  counter_type: string;
  is_active: boolean;
  max_queue_capacity: number;
}

export interface Kitchen {
  id: string;
  canteen_id: string;
  name: string;
  code: string;
  max_active_orders: number;
  is_active: boolean;
}

export interface DiningTable {
  id: string;
  canteen_id: string;
  counter_id?: string | null;
  table_number: string;
  zone_label?: string | null;
  capacity: number;
  is_active: boolean;
}

export interface Canteen {
  id: string;
  name: string;
  slug: string;
  code: string;
  token_prefix: string;
  description?: string | null;
  location: string;
  contact_phone?: string | null;
  canteen_type: string;
  is_active: boolean;
  is_temporarily_closed: boolean;
  ordering_paused: boolean;
  pause_reason?: string | null;
  tax_rate_percent: string;
  allow_online_payment: boolean;
  allow_cash_at_counter: boolean;
  allow_pay_at_pickup: boolean;
  max_concurrent_orders: number;
  default_prep_time_minutes: number;
  is_open_now: boolean;
  crowd_level: "LOW" | "MODERATE" | "HIGH" | "VERY_HIGH" | "TEMPORARILY_UNAVAILABLE";
  estimated_wait_minutes: number;
  active_order_count: number;
  counters?: Counter[];
  kitchens?: Kitchen[];
  tables?: DiningTable[];
}

export interface FoodCategory {
  id: string;
  canteen_id: string;
  name: string;
  slug: string;
  description?: string | null;
  display_order: number;
  is_active: boolean;
}

export interface FoodVariant {
  id: string;
  name: string;
  price_delta: string;
  absolute_price?: string | null;
  is_default: boolean;
  is_available: boolean;
}

export interface FoodAddon {
  id: string;
  name: string;
  addon_type: string;
  price: string;
  is_veg: boolean;
  is_available: boolean;
  max_quantity: number;
}

export interface FoodItem {
  id: string;
  canteen_id: string;
  category_id: string;
  category_name?: string | null;
  kitchen_id?: string | null;
  station_id?: string | null;
  station_name?: string | null;
  counter_id?: string | null;
  name: string;
  slug: string;
  description?: string | null;
  base_price: string;
  is_veg: boolean;
  is_featured: boolean;
  is_popular: boolean;
  is_todays_special: boolean;
  is_recommended: boolean;
  prep_time_minutes: number;
  portion_size?: string | null;
  calories?: number | null;
  nutrition_info?: Record<string, unknown> | null;
  nutrition_verified?: boolean;
  nutrition_disclaimer?: string | null;
  spice_levels: string[];
  sugar_levels: string[];
  removable_ingredients: string[];
  ingredients_text?: string | null;
  average_rating: string;
  rating_count: number;
  popularity_score: number;
  is_available: boolean;
  is_active: boolean;
  available_portions?: number | null;
  reserved_quantity?: number;
  available_stock?: number | null;
  insufficient_ingredients: boolean;
  pending_restore_approval?: boolean;
  category_is_active?: boolean;
  is_schedule_active_now?: boolean;
  is_available_to_order?: boolean;
  available_from_time?: string | null;
  available_until_time?: string | null;
  valid_from?: string | null;
  valid_until?: string | null;
  images: { id: string; image_url: string; alt_text?: string | null; is_primary: boolean }[];
  variants: FoodVariant[];
  addons: FoodAddon[];
  allergens: { id: string; name: string }[];
}

export interface CartSummary {
  cart_id?: string | null;
  canteen_id: string;
  canteen_name: string;
  coupon_code?: string | null;
  coupon_valid: boolean;
  coupon_message?: string | null;
  items: {
    id: string;
    food_item_id: string;
    item_name: string;
    variant_id?: string | null;
    variant_name?: string | null;
    quantity: number;
    unit_price: string;
    addon_total_per_unit: string;
    line_subtotal: string;
    special_instructions?: string | null;
    available_portions?: number | null;
    customizations: {
      customization_type: string;
      option_name: string;
      option_value: string;
      quantity: number;
      unit_price: string;
      total_price: string;
    }[];
  }[];
  subtotal_amount: string;
  discount_amount: string;
  tax_amount: string;
  total_amount: string;
  is_canteen_open: boolean;
  has_capacity: boolean;
  estimated_prep_minutes: number;
  validation_errors: string[];
}

export interface Order {
  id: string;
  order_number: string;
  canteen_id: string;
  canteen_name?: string | null;
  counter_id?: string | null;
  counter_name?: string | null;
  kitchen_id?: string | null;
  is_guest: boolean;
  guest_name?: string | null;
  guest_phone_masked?: string | null;
  order_type: string;
  order_channel: string;
  status: string;
  payment_status: string;
  payment_method: string;
  subtotal_amount: string;
  discount_amount: string;
  tax_amount: string;
  total_amount: string;
  coupon_code?: string | null;
  estimated_prep_minutes: number;
  estimated_pickup_at?: string | null;
  prep_deadline_at?: string | null;
  paid_at?: string | null;
  server_time?: string | null;
  remaining_seconds?: number | null;
  is_delayed?: boolean;
  delayed_at?: string | null;
  warning_stage?: "warning_10m" | "warning_5m" | "delayed" | null;
  warning_10_sent_at?: string | null;
  warning_5_sent_at?: string | null;
  lifecycle_stage?: "PAYMENT_PENDING" | "QUEUED" | "READY" | "COLLECTED" | "CANCELLED" | string;
  delayed_minutes: number;
  delay_reason?: string | null;
  is_priority?: boolean;
  queue_position?: number | null;
  orders_ahead_count?: number | null;
  counter_queue_position?: number | null;
  dynamic_wait_minutes?: number | null;
  waiting_time_available?: boolean;
  waiting_time_message?: string | null;
  last_updated_at?: string | null;
  pickup_token_code?: string | null;
  token_id?: string | null;
  daily_token_number?: number | null;
  token_business_date?: string | null;
  qr_verification_path?: string | null;
  qr_token_raw?: string | null;
  qr_verification_token?: string | null;
  qr_issued_at?: string | null;
  qr_expires_at?: string | null;
  qr_extended_until?: string | null;
  qr_extension_reason?: string | null;
  qr_is_expired?: boolean;
  qr_remaining_seconds?: number | null;
  kitchen_qr_payload?: string | null;
  guest_access_token?: string | null;
  razorpay_order_id?: string | null;
  razorpay_key_id?: string | null;
  reservation_code?: string | null;
  reservation_status?: string | null;
  reservation_expires_at?: string | null;
  cancellation_policy_text?: string | null;
  failure_reason?: string | null;
  wallet_amount_applied?: string | null;
  refund_id?: string | null;
  refund_method?: string | null;
  refund_status?: string | null;
  refund_message?: string | null;
  refund_reference?: string | null;
  refund_amount?: string | null;
  total_refunded_amount?: string | null;
  refund_reason?: string | null;
  provider_refund_id?: string | null;
  wallet_transaction_id?: string | null;
  can_select_refund_method?: boolean;
  refund_requires_admin_approval?: boolean;
  created_at: string;
  confirmed_at?: string | null;
  ready_at?: string | null;
  completed_at?: string | null;
  items: {
    id: string;
    food_item_id?: string | null;
    variant_id?: string | null;
    station_id?: string | null;
    prep_status?: string;
    item_name: string;
    variant_name?: string | null;
    quantity: number;
    unit_price: string;
    line_subtotal: string;
    line_total: string;
    special_instructions?: string | null;
    customizations: {
      id: string;
      addon_id?: string | null;
      customization_type: string;
      option_name: string;
      option_value: string;
      quantity: number;
      unit_price: string;
      total_price: string;
    }[];
  }[];
  status_history: {
    id: string;
    from_status?: string | null;
    to_status: string;
    reason?: string | null;
    created_at: string;
  }[];
}

export interface TokenBoardItem {
  token_code: string;
  counter_name: string;
  order_status: string;
  ready_at?: string | null;
  order_id?: string | null;
  order_number?: string | null;
  canteen_id?: string | null;
  canteen_name?: string | null;
  sequence_number?: number | null;
  item_summary?: string | null;
  item_count?: number;
  delayed_minutes?: number;
  created_at?: string | null;
}

export interface DigitalBoardResponse {
  canteen_id?: string | null;
  canteen_name: string;
  now_preparing: TokenBoardItem[];
  ready_for_pickup: TokenBoardItem[];
  recently_completed: TokenBoardItem[];
  updated_at: string;
  version?: string | null;
}

export interface PublicBoardTokenItem {
  token_code: string;
  counter_code: string;
  counter_name: string;
  canteen_name: string;
  status: "PREPARING" | "READY" | "COLLECTED" | string;
  sequence_number: number;
  ready_at?: string | null;
  collected_at?: string | null;
}

export interface PublicBoardCounterColumn {
  counter_code: string;
  counter_name: string;
  canteen_name: string;
  ready_tokens: PublicBoardTokenItem[];
  preparing_count: number;
}

export interface PublicPickupBoardResponse {
  canteen_id?: string | null;
  canteen_name: string;
  counters: PublicBoardCounterColumn[];
  ready_for_pickup: PublicBoardTokenItem[];
  now_preparing: PublicBoardTokenItem[];
  recently_collected: PublicBoardTokenItem[];
  server_time: string;
  version: string;
}

export interface TokenBoardOrderItemDetail {
  id: string;
  item_name: string;
  variant_name?: string | null;
  quantity: number;
  prep_status: "PENDING" | "PREPARING" | "READY" | string;
  station_id?: string | null;
  station_name?: string | null;
  special_instructions?: string | null;
}

export interface OperationalTokenCard {
  order_id: string;
  order_number: string;
  token_code: string;
  sequence_number: number;
  qr_reference?: string | null;
  qr_verification_path?: string | null;
  canteen_id: string;
  canteen_name: string;
  counter_id: string;
  counter_name: string;
  customer_label: string;
  order_type: string;
  order_channel: string;
  status: string;
  payment_status: string;
  payment_method: string;
  total_amount: string;
  is_priority: boolean;
  delayed_minutes: number;
  delay_reason?: string | null;
  estimated_prep_minutes: number;
  estimated_pickup_at?: string | null;
  created_at: string;
  confirmed_at?: string | null;
  accepted_at?: string | null;
  preparing_at?: string | null;
  ready_at?: string | null;
  completed_at?: string | null;
  items: TokenBoardOrderItemDetail[];
}

export interface OperationalTokenBoardResponse {
  canteen_id?: string | null;
  canteen_name: string;
  new_orders: OperationalTokenCard[];
  accepted_orders: OperationalTokenCard[];
  preparing_orders: OperationalTokenCard[];
  ready_for_pickup: OperationalTokenCard[];
  completed_orders: OperationalTokenCard[];
  counts: Record<string, number>;
  updated_at: string;
  version: string;
}

export interface ReceiptSnapshot {
  receipt_id: string;
  brand: string;
  college_name: string;
  college_short_code: string;
  college_logo_url?: string | null;
  canteen_name: string;
  canteen_location: string;
  canteen_contact?: string | null;
  counter_name: string;
  receipt_number: string;
  order_number: string;
  pickup_token: string;
  qr_payload: string;
  qr_image_base64: string;
  order_date: string;
  order_time: string;
  estimated_pickup_time: string;
  payment_reference: string;
  payment_method: string;
  payment_status: string;
  order_type: string;
  order_status: string;
  customer_name: string;
  customer_type_label: string;
  customer_mobile_masked?: string | null;
  items: {
    item_name: string;
    variant_name?: string | null;
    quantity: number;
    unit_price: string;
    line_subtotal: string;
    special_instructions?: string | null;
    customizations: {
      customization_type: string;
      option_name: string;
      option_value: string;
      quantity: number;
      unit_price: string;
      total_price: string;
    }[];
  }[];
  subtotal_amount: string;
  discount_amount: string;
  tax_amount: string;
  total_paid: string;
  currency_symbol: string;
  pickup_instructions: string[];
  is_reprint: boolean;
  reprint_count: number;
  reprint_label?: string | null;
}

export interface PrinterDevice {
  id: string;
  canteen_id: string;
  counter_id?: string | null;
  department: string;
  device_name: string;
  agent_id: string;
  connection_type: string;
  network_host?: string | null;
  network_port?: number | null;
  paper_width: string;
  status: string;
  is_connected: boolean;
  is_online: boolean;
  paper_status: string;
  supports_realtime_status: boolean;
  supports_resume_offset: boolean;
  current_job_id?: string | null;
  current_order_number?: string | null;
  last_heartbeat_at?: string | null;
  last_successful_print_at?: string | null;
  hardware_flags?: Record<string, boolean> | null;
  last_error?: string | null;
  created_at: string;
  updated_at: string;
}

export interface PrintAttempt {
  id: string;
  print_job_id: string;
  printer_device_id?: string | null;
  attempt_number: number;
  status: string;
  delivery_stage: string;
  completion_confirmed: boolean;
  confirmation_source?: string | null;
  failure_code?: string | null;
  failure_reason?: string | null;
  bytes_sent: number;
  segments_sent: number;
  started_at: string;
  finished_at?: string | null;
  created_at: string;
}

export interface PrintJob {
  id: string;
  receipt_id: string;
  order_id: string;
  canteen_id?: string | null;
  payment_id?: string | null;
  printer_device_id?: string | null;
  order_number?: string | null;
  pickup_token_code?: string | null;
  token_id?: string | null;
  daily_token_number?: number | null;
  token_business_date?: string | null;
  customer_name?: string | null;
  total_amount?: string | null;
  job_type: string;
  idempotency_key?: string | null;
  printer_target: string;
  printer_name?: string | null;
  paper_width: string;
  is_reprint: boolean;
  status: string;
  retry_count: number;
  max_retries: number;
  payload_checksum?: string | null;
  total_bytes: number;
  total_segments: number;
  last_printed_byte_offset: number;
  last_printed_segment_index: number;
  resume_mode: string;
  paused_reason?: string | null;
  paused_at?: string | null;
  started_at?: string | null;
  completed_at?: string | null;
  next_retry_at?: string | null;
  claimed_by_agent?: string | null;
  error_message?: string | null;
  delivery_stage?: string;
  completion_confirmed?: boolean;
  confirmation_source?: string | null;
  failure_code?: string | null;
  reconciled_by_user_id?: string | null;
  reconciled_at?: string | null;
  reconciliation_notes?: string | null;
  created_at: string;
}

export interface KitchenPrintDashboard {
  canteen_id?: string | null;
  printers: PrinterDevice[];
  summary: {
    total_jobs: number;
    pending_count: number;
    printing_count: number;
    paused_count: number;
    interrupted_count?: number;
    retry_pending_count?: number;
    completed_count: number;
    failed_count: number;
    outcome_unknown_count?: number;
    cancelled_count?: number;
    customer_receipt_count?: number;
    kitchen_receipt_count?: number;
    currently_printing_order?: string | null;
    currently_printing_token?: string | null;
    online_printers: number;
    total_printers: number;
    out_of_paper_printers: number;
  };
  jobs: PrintJob[];
}
