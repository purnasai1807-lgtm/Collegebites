import base64
import hashlib
import socket
from decimal import Decimal
from typing import Any

ESC = b"\x1b"
GS = b"\x1d"
DLE_EOT_PRINTER = b"\x10\x04\x01"
DLE_EOT_OFFLINE = b"\x10\x04\x02"
DLE_EOT_ERROR = b"\x10\x04\x03"
DLE_EOT_PAPER = b"\x10\x04\x04"


def _wrap_lines(text: str, width: int) -> list[str]:
    text = text.strip()
    if len(text) <= width:
        return [text]
    lines: list[str] = []
    cur = ""
    for word in text.split(" "):
        if len(word) > width:
            if cur:
                lines.append(cur)
                cur = ""
            while len(word) > width:
                lines.append(word[:width])
                word = word[width:]
            cur = word
        elif not cur:
            cur = word
        elif len(cur) + 1 + len(word) <= width:
            cur = f"{cur} {word}"
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines or [""]


def _line(text: str, width: int) -> bytes:
    if not text:
        return b"\n"
    return b"".join((part + "\n").encode("ascii", errors="replace") for part in _wrap_lines(text, width))


def _lr(left: str, right: str, width: int) -> bytes:
    space = max(1, width - len(left) - len(right))
    if len(left) + len(right) + 1 > width:
        left = left[: max(1, width - len(right) - 1)]
    return (f"{left}{' ' * space}{right}\n").encode("ascii", errors="replace")


def _escpos_qr_command(data: str, module_size: int = 6) -> bytes:
    """Build standard ESC/POS GS ( k QR Code commands supported by 58mm/80mm thermal printers."""
    payload = data.encode("utf-8")
    store_len = len(payload) + 3
    pL = store_len & 0xFF
    pH = (store_len >> 8) & 0xFF
    return b"".join([
        GS + b"(k\x04\x00\x31\x41\x32\x00",  # Model 2
        GS + b"(k\x03\x00\x31\x43" + bytes([max(3, min(8, module_size))]),  # Module size
        GS + b"(k\x03\x00\x31\x45\x31",  # Error correction M
        GS + b"(k" + bytes([pL, pH]) + b"\x31\x50\x30" + payload,  # Store QR data
        GS + b"(k\x03\x00\x31\x51\x30",  # Print QR
    ])


def build_escpos_receipt_segments(
    snapshot: dict[str, Any],
    paper_width: str = "80mm",
    is_reprint: bool = False,
    reprint_number: int = 0,
    qr_override: str | None = None,
    qr_label: str | None = None,
    is_kitchen_copy: bool = False,
) -> list[dict[str, Any]]:
    """
    Build deterministic ordered ESC/POS segments from the canonical `receipt_snapshot`.
    Customer receipts embed the Customer Pickup QR (`CBQR...`); kitchen receipts pass
    `qr_override` with the separate Kitchen Completion QR (`CBK...`) so kitchen staff scan
    the Kitchen QR to mark READY without ever exposing Customer Pickup QR credentials or
    private customer phone / payment references.
    Allows exact segment/byte-offset resumption if the thermal roll finishes mid-receipt.
    """
    kitchen_mode = bool(is_kitchen_copy or qr_override)
    cols = 32 if paper_width == "58mm" else 48
    sep = ("-" * cols + "\n").encode("ascii")

    raw_segments: list[tuple[str, bytes]] = []

    # Segment 0: Header branding & location
    b0 = bytearray()
    b0 += ESC + b"@"  # Initialize
    b0 += ESC + b"a\x01"  # Center align
    b0 += ESC + b"E\x01"  # Bold ON
    b0 += _line(snapshot.get("brand", "COLLEGEBITES"), cols)
    b0 += _line(snapshot.get("college_name", "ACE ENGINEERING COLLEGE").upper(), cols)
    b0 += _line(snapshot.get("canteen_name", "MAIN CANTEEN").upper(), cols)
    if kitchen_mode:
        b0 += _line("*** KITCHEN PREP COPY ***", cols)
    b0 += ESC + b"E\x00"
    if snapshot.get("canteen_location"):
        b0 += _line(snapshot["canteen_location"], cols)
    if is_reprint or reprint_number > 0:
        b0 += ESC + b"E\x01"
        b0 += _line(f"*** DUPLICATE COPY / REPRINT #{max(1, reprint_number)} ***", cols)
        b0 += ESC + b"E\x00"
    b0 += sep
    raw_segments.append(("header_branding", bytes(b0)))

    # Segment 1: Order number, Pickup Token & Role-Scoped QR Code
    b1 = bytearray()
    b1 += ESC + b"a\x00"  # Left align
    if kitchen_mode:
        b1 += _line(f"KITCHEN ORDER: {snapshot['order_number']}", cols)
    else:
        b1 += _line(f"ORDER NO: {snapshot['order_number']}  REC: {snapshot.get('receipt_number', '')}", cols)
    b1 += ESC + b"a\x01"
    b1 += _line("PICKUP TOKEN", cols)
    b1 += GS + b"!\x11"  # Double width + double height
    b1 += ESC + b"E\x01"
    b1 += _line(snapshot["pickup_token"], cols)
    b1 += GS + b"!\x00"
    b1 += ESC + b"E\x00"
    if qr_label:
        b1 += _line(qr_label, cols)
    effective_qr = qr_override if qr_override else snapshot["qr_payload"]
    b1 += _escpos_qr_command(effective_qr, module_size=5 if paper_width == "58mm" else 6)
    b1 += _line("", cols)
    b1 += sep
    raw_segments.append(("order_and_qr", bytes(b1)))

    # Segment 2: Date/Time & Counter Info (Customer contact strictly excluded on kitchen receipts)
    b2 = bytearray()
    b2 += ESC + b"a\x00"
    if not kitchen_mode:
        b2 += _line(
            f"CUSTOMER: {snapshot.get('customer_name') or 'Guest'} ({snapshot.get('customer_type_label', 'Guest')})",
            cols,
        )
        if snapshot.get("customer_mobile_masked"):
            b2 += _line(f"MOBILE: {snapshot['customer_mobile_masked']}", cols)
    b2 += _line(f"DATE: {snapshot['order_date']}  TIME: {snapshot['order_time']}", cols)
    b2 += _line(f"COUNTER: {snapshot['counter_name']}", cols)
    b2 += _line(f"TYPE: {snapshot['order_type'].upper()}  EST: {snapshot['estimated_pickup_time']}", cols)
    b2 += sep
    raw_segments.append(("customer_datetime", bytes(b2)))

    # Segment 3: Items Header
    b3 = bytearray()
    b3 += ESC + b"a\x00"
    b3 += ESC + b"E\x01"
    b3 += _line("PREP ITEMS" if kitchen_mode else "ORDERED ITEMS", cols)
    b3 += ESC + b"E\x00"
    raw_segments.append(("items_header", bytes(b3)))

    # Segments 4..N: Individual Line Items (clean checkpoint boundary per item)
    for idx, item in enumerate(snapshot.get("items", []), start=1):
        bi = bytearray()
        bi += ESC + b"a\x00"
        variant_txt = f" ({item['variant_name']})" if item.get("variant_name") else ""
        if kitchen_mode:
            bi += ESC + b"E\x01"
            bi += _line(f"{item['quantity']}x {item['item_name']}{variant_txt}", cols)
            bi += ESC + b"E\x00"
        else:
            bi += _line(f"{idx}. {item['item_name']}{variant_txt}", cols)
            bi += _lr(
                f"   {item['quantity']} x Rs.{Decimal(str(item['unit_price'])):.2f}",
                f"Rs.{Decimal(str(item['line_subtotal'])):.2f}",
                cols,
            )
        for cust in item.get("customizations", []):
            if (
                not kitchen_mode
                and cust.get("customization_type") == "addon"
                and Decimal(str(cust.get("total_price", "0"))) > 0
            ):
                bi += _lr(
                    f"   + {cust['option_name']} {cust['option_value']}",
                    f"Rs.{Decimal(str(cust['total_price'])):.2f}",
                    cols,
                )
            else:
                bi += _line(f"   - {cust['option_name']}: {cust['option_value']}", cols)
        if item.get("special_instructions"):
            bi += _line(f"   Note: {item['special_instructions']}", cols)
        raw_segments.append((f"item_{idx}", bytes(bi)))

    # Segment N+1: Totals & Payment Confirmation Info (Customer copy) OR Kitchen verification summary
    bt = bytearray()
    bt += ESC + b"a\x00"
    bt += sep
    if kitchen_mode:
        total_qty = sum(int(i.get("quantity", 1)) for i in snapshot.get("items", []))
        bt += ESC + b"E\x01"
        bt += _line(f"TOTAL ITEMS: {total_qty}  |  PAYMENT: CONFIRMED", cols)
        bt += ESC + b"E\x00"
        bt += sep
        raw_segments.append(("kitchen_summary", bytes(bt)))
    else:
        bt += _lr("SUBTOTAL:", f"Rs.{Decimal(str(snapshot['subtotal_amount'])):.2f}", cols)
        if Decimal(str(snapshot.get("discount_amount", "0.00"))) > Decimal("0.00"):
            bt += _lr("DISCOUNT:", f"-Rs.{Decimal(str(snapshot['discount_amount'])):.2f}", cols)
        if Decimal(str(snapshot.get("tax_amount", "0.00"))) > Decimal("0.00"):
            bt += _lr("TAX:", f"Rs.{Decimal(str(snapshot['tax_amount'])):.2f}", cols)
        bt += ESC + b"E\x01"
        bt += _lr("TOTAL PAID:", f"Rs.{Decimal(str(snapshot['total_paid'])):.2f}", cols)
        bt += ESC + b"E\x00"
        if Decimal(str(snapshot.get("tax_amount", "0.00"))) == Decimal("0.00"):
            bt += _line("Prices incl. applicable statutory taxes", cols)
        bt += _line(f"PAY REF: {snapshot.get('payment_reference') or 'N/A'}", cols)
        bt += _line(f"PAY METHOD: {snapshot.get('payment_method', '').upper()} ({snapshot.get('payment_status')})", cols)
        bt += sep
        raw_segments.append(("totals_payment", bytes(bt)))

    # Segment N+2: Pickup Instructions & Partial/Full Paper Cut
    bf = bytearray()
    bf += ESC + b"a\x01"
    bf += _line(f"STATUS: {snapshot.get('order_status', 'CONFIRMED')}", cols)
    bf += _line(f"PICKUP: {snapshot['canteen_name']} / {snapshot['counter_name']}", cols)
    if not kitchen_mode:
        for instr in snapshot.get("pickup_instructions", []):
            bf += _line(instr, cols)
        bf += _line("THANK YOU FOR ORDERING!", cols)
    else:
        bf += _line("PREPARE & SCAN KITCHEN QR WHEN READY", cols)
    bf += b"\n\n\n"
    bf += GS + b"V\x00"
    raw_segments.append(("footer_and_cut", bytes(bf)))

    out: list[dict[str, Any]] = []
    offset = 0
    for idx, (seg_name, seg_bytes) in enumerate(raw_segments):
        blen = len(seg_bytes)
        out.append({
            "index": idx,
            "name": seg_name,
            "byte_start": offset,
            "byte_end": offset + blen,
            "byte_length": blen,
            "bytes": seg_bytes,
            "base64_bytes": base64.b64encode(seg_bytes).decode("ascii"),
        })
        offset += blen
    return out


def compute_escpos_checksum(raw_bytes: bytes) -> str:
    return hashlib.sha256(raw_bytes).hexdigest()


def build_escpos_receipt_bytes(
    snapshot: dict[str, Any],
    paper_width: str = "80mm",
    is_reprint: bool = False,
    reprint_number: int = 0,
    qr_override: str | None = None,
    qr_label: str | None = None,
    is_kitchen_copy: bool = False,
) -> bytes:
    """Generate complete ESC/POS thermal receipt bytes for 58mm (32 cols) or 80mm (48 cols) printers."""
    segments = build_escpos_receipt_segments(
        snapshot,
        paper_width=paper_width,
        is_reprint=is_reprint,
        reprint_number=reprint_number,
        qr_override=qr_override,
        qr_label=qr_label,
        is_kitchen_copy=is_kitchen_copy,
    )
    return b"".join(seg["bytes"] for seg in segments)


def parse_escpos_realtime_status(
    status_byte: int | None,
    offline_byte: int | None,
    paper_byte: int | None,
    error_byte: int | None = None,
) -> dict[str, Any]:
    """Decode ESC/POS DLE EOT 1/2/3/4 real-time hardware status bytes."""
    printer_offline = False if status_byte is None else bool(status_byte & 0x08)
    cover_open = False if offline_byte is None else bool(offline_byte & 0x04)
    paper_feed_err = False if offline_byte is None else bool(offline_byte & 0x20)
    offline_err = False if offline_byte is None else bool(offline_byte & 0x40)
    cutter_error = False if error_byte is None else bool(error_byte & 0x08)
    unrecoverable_error = False if error_byte is None else bool(error_byte & 0x20)
    thermal_error = False if error_byte is None else bool(error_byte & 0x40)
    paper_out = False if paper_byte is None else bool(paper_byte & 0x60)
    paper_low = False if paper_byte is None else bool(paper_byte & 0x0C)

    cover_open_or_err = bool(
        cover_open or paper_feed_err or offline_err or cutter_error or unrecoverable_error or thermal_error
    )
    is_online = not (printer_offline or cover_open_or_err or paper_out)

    failure_code: str | None = None
    failure_reason: str | None = None
    if paper_out:
        paper_status = "out_of_paper"
        failure_code = "out_of_paper"
        failure_reason = "Paper roll exhausted"
    elif cover_open:
        paper_status = "low" if paper_low else ("available" if paper_byte is not None else "unknown")
        failure_code = "cover_open"
        failure_reason = "Printer cover open"
    elif cutter_error or paper_feed_err:
        paper_status = "low" if paper_low else ("available" if paper_byte is not None else "unknown")
        failure_code = "paper_jam"
        failure_reason = "Paper jam or auto-cutter error detected"
    elif thermal_error or unrecoverable_error:
        paper_status = "low" if paper_low else ("available" if paper_byte is not None else "unknown")
        failure_code = "thermal_error"
        failure_reason = "Thermal printhead or hardware error detected"
    elif printer_offline or offline_err:
        paper_status = "low" if paper_low else ("available" if paper_byte is not None else "unknown")
        failure_code = "printer_offline"
        failure_reason = "Printer reported offline/error status"
    elif paper_low:
        paper_status = "low"
    elif paper_byte is not None:
        paper_status = "available"
    else:
        paper_status = "unknown"

    responded = any(b is not None for b in (status_byte, offline_byte, error_byte, paper_byte))
    return {
        "is_connected": True,
        "is_online": bool(is_online),
        "paper_status": paper_status,
        "cover_open_or_error": cover_open_or_err,
        "supports_realtime_status": responded,
        "failure_code": failure_code,
        "failure_reason": failure_reason,
        "hardware_flags": {
            "printer_offline": printer_offline,
            "cover_open": cover_open,
            "paper_jam": bool(cutter_error or paper_feed_err),
            "cutter_error": cutter_error,
            "thermal_error": bool(thermal_error or unrecoverable_error),
            "paper_out": paper_out,
            "paper_low": paper_low,
        },
    }


def query_escpos_tcp_status(host: str, port: int, timeout_seconds: float = 1.5) -> dict[str, Any]:
    """Query DLE EOT 1/2/3/4 real-time printer, error & paper status over TCP/9100."""
    with socket.create_connection((host, port), timeout=timeout_seconds) as sock:
        sock.settimeout(timeout_seconds)

        def _ask(cmd: bytes) -> int | None:
            sock.sendall(cmd)
            try:
                resp = sock.recv(1)
                return resp[0] if resp else None
            except socket.timeout:
                return None

        b1 = _ask(DLE_EOT_PRINTER)
        b2 = _ask(DLE_EOT_OFFLINE)
        b3 = _ask(DLE_EOT_ERROR)
        b4 = _ask(DLE_EOT_PAPER)
        return parse_escpos_realtime_status(b1, b2, b4, error_byte=b3)


def send_escpos_network_tcp(host: str, port: int, data: bytes, timeout_seconds: float = 3.0) -> None:
    """Send ESC/POS bytes to a TCP/IP thermal printer on port 9100."""
    with socket.create_connection((host, port), timeout=timeout_seconds) as sock:
        sock.sendall(data)


def _probe_socket_status(sock: socket.socket) -> dict[str, Any]:
    def _ask(cmd: bytes) -> int | None:
        sock.sendall(cmd)
        try:
            resp = sock.recv(1)
            return resp[0] if resp else None
        except socket.timeout:
            return None

    b1 = _ask(DLE_EOT_PRINTER)
    b2 = _ask(DLE_EOT_OFFLINE)
    b3 = _ask(DLE_EOT_ERROR)
    b4 = _ask(DLE_EOT_PAPER)
    return parse_escpos_realtime_status(b1, b2, b4, error_byte=b3)


def send_escpos_segments_tcp(
    host: str,
    port: int,
    segments: list[dict[str, Any]],
    start_segment_index: int = 0,
    timeout_seconds: float = 3.0,
) -> dict[str, Any]:
    """
    Stream ESC/POS receipt segments over TCP/9100 starting at `start_segment_index`.
    Checks paper/cover/jam/thermal readiness via DLE EOT 1/2/3/4 before each segment and
    verifies post-print hardware status after the final segment.
    Distinguishes verified completion (`confirmed`) vs unverified wire transmission (`transmitted`).
    """
    if start_segment_index >= len(segments):
        total_bytes = segments[-1]["byte_end"] if segments else 0
        return {
            "status": "completed",
            "delivery_stage": "confirmed",
            "completion_confirmed": True,
            "confirmation_source": "escpos_realtime_status",
            "printed_segment_index": len(segments),
            "printed_byte_offset": total_bytes,
        }

    printed_idx = start_segment_index
    printed_bytes = segments[start_segment_index - 1]["byte_end"] if start_segment_index > 0 else 0
    saw_realtime_reply = False
    try:
        with socket.create_connection((host, port), timeout=timeout_seconds) as sock:
            sock.settimeout(min(1.0, timeout_seconds))
            for seg in segments[start_segment_index:]:
                # Query real-time status before sending segment when printer supports DLE EOT
                st = _probe_socket_status(sock)
                if st["supports_realtime_status"]:
                    saw_realtime_reply = True
                if st["failure_code"]:
                    return {
                        "status": "paused",
                        "delivery_stage": "accepted" if printed_idx == 0 else "transmitted",
                        "completion_confirmed": False,
                        "paused_reason": st["failure_reason"] or st["failure_code"],
                        "failure_code": st["failure_code"],
                        "paper_status": st["paper_status"],
                        "hardware_flags": st["hardware_flags"],
                        "printed_segment_index": printed_idx,
                        "printed_byte_offset": printed_bytes,
                    }

                sock.sendall(seg["bytes"])
                printed_idx = seg["index"] + 1
                printed_bytes = seg["byte_end"]

            # Post-print verification after final segment so mid-final-segment paper exhaustion is caught
            post_st = _probe_socket_status(sock)
            if post_st["supports_realtime_status"]:
                saw_realtime_reply = True
            if post_st["failure_code"]:
                return {
                    "status": "interrupted" if post_st["failure_code"] in ("out_of_paper", "paper_jam", "cover_open") else "outcome_unknown",
                    "delivery_stage": "uncertain",
                    "completion_confirmed": False,
                    "paused_reason": post_st["failure_reason"] or post_st["failure_code"],
                    "failure_code": post_st["failure_code"],
                    "paper_status": post_st["paper_status"],
                    "hardware_flags": post_st["hardware_flags"],
                    "printed_segment_index": max(start_segment_index, printed_idx - 1),
                    "printed_byte_offset": printed_bytes,
                }
    except OSError as exc:
        if printed_idx > start_segment_index:
            return {
                "status": "interrupted",
                "delivery_stage": "uncertain",
                "completion_confirmed": False,
                "failure_code": "communication_failure",
                "paused_reason": f"Printer connection lost mid-receipt at segment {printed_idx}: {exc}",
                "outcome_unknown": True,
                "printed_segment_index": printed_idx,
                "printed_byte_offset": printed_bytes,
            }
        raise

    return {
        "status": "completed",
        "delivery_stage": "confirmed" if saw_realtime_reply else "transmitted",
        "completion_confirmed": bool(saw_realtime_reply),
        "confirmation_source": "escpos_realtime_status" if saw_realtime_reply else "tcp_ack",
        "printed_segment_index": printed_idx,
        "printed_byte_offset": printed_bytes,
    }


def build_escpos_kot_bytes(kot: dict[str, Any], paper_width: str = "80mm") -> bytes:
    """Generate compact ESC/POS Kitchen Order Ticket (KOT) bytes for prep stations."""
    cols = 32 if paper_width == "58mm" else 48
    sep = ("=" * cols + "\n").encode("ascii")

    buf = bytearray()
    buf += ESC + b"@"
    buf += ESC + b"a\x01"
    buf += ESC + b"E\x01"
    buf += _line("KITCHEN ORDER TICKET (KOT)", cols)
    if kot.get("is_priority"):
        buf += _line("*** RUSH / PRIORITY ORDER ***", cols)
    buf += GS + b"!\x11"
    buf += _line(f"TOKEN: {kot['pickup_token']}", cols)
    buf += GS + b"!\x00"
    buf += ESC + b"E\x00"
    buf += sep

    buf += ESC + b"a\x00"
    buf += _line(f"ORDER: {kot['order_number']}", cols)
    buf += _line(f"CANTEEN: {kot.get('canteen_name', '')}", cols)
    if kot.get("counter_name"):
        buf += _line(f"COUNTER: {kot['counter_name']}  TYPE: {kot.get('order_type', 'pickup').upper()}", cols)
    if kot.get("station_filter_name"):
        buf += _line(f"STATION: {kot['station_filter_name']}", cols)
    buf += _line(f"TIME: {kot.get('order_time', '')}", cols)
    buf += sep

    buf += ESC + b"E\x01"
    buf += _line("PREP ITEMS", cols)
    buf += ESC + b"E\x00"
    for item in kot.get("items", []):
        st_lbl = f" [{item['station_name']}]" if item.get("station_name") else ""
        var_lbl = f" ({item['variant_name']})" if item.get("variant_name") else ""
        buf += _line(f"{item['quantity']}x {item['item_name']}{var_lbl}{st_lbl}", cols)
        for cust in item.get("customizations", []):
            buf += _line(f"   - {cust['option_name']}: {cust['option_value']}", cols)
        if item.get("special_instructions"):
            buf += _line(f"   NOTE: {item['special_instructions']}", cols)
    if kot.get("notes"):
        buf += sep
        buf += _line(f"ORDER NOTE: {kot['notes']}", cols)
    if kot.get("kitchen_qr_payload"):
        buf += sep
        buf += ESC + b"a\x01"
        buf += ESC + b"E\x01"
        buf += _line("SCAN KITCHEN QR WHEN READY", cols)
        buf += ESC + b"E\x00"
        buf += _escpos_qr_command(kot["kitchen_qr_payload"], module_size=5 if paper_width == "58mm" else 6)
    buf += b"\n\n\n"
    buf += GS + b"V\x00"
    return bytes(buf)
