from datetime import date, datetime, time, timedelta, timezone
import threading
from typing import Any, Optional
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, inspect as sa_inspect, or_, select, text, union, update
from sqlalchemy.orm import Session

from app.core.cache import NS_QUEUE, cache_manager, invalidate_board_and_queue
from app.core.redis_client import safe_redis
from app.core.time_utils import now_college, today_college
from app.models.auth import StaffProfile, User
from app.models.college import Canteen, CollegeHoliday, Counter, Kitchen
from app.models.menu import FoodItem
from app.models.order import Order, OrderItem, OrderStatusHistory, PickupSlot
from app.models.payment import PickupToken, Receipt
from app.models.staff import StaffAttendance
from app.services.audit_service import record_audit_log
from app.services.college_service import ACTIVE_CROWD_STATUSES, compute_canteen_live_status, get_college_config_snapshot
from app.websockets import emit_order_event_sync

ACTIVE_QUEUE_WAITING_STATUSES = ("PAYMENT_CONFIRMED", "PLACED", "ACCEPTED", "PREPARING")
ACTIVE_COUNTER_LOAD_STATUSES = ("PAYMENT_CONFIRMED", "PLACED", "ACCEPTED", "PREPARING")
PREP_SLA_MINUTES = 30
WARNING_10_THRESHOLD_SECONDS = 600
WARNING_5_THRESHOLD_SECONDS = 300
_COUNTER_ASSIGN_THREAD_LOCK = threading.Lock()


STARVATION_PROMOTION_MINUTES = 15


def _queue_sort_key(order: Order) -> tuple:
    now_utc = datetime.now(timezone.utc)
    anchor = order.confirmed_at or order.created_at
    if anchor and anchor.tzinfo is None:
        anchor = anchor.replace(tzinfo=timezone.utc)
    created = order.created_at
    if created and created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    # Anti-starvation: orders waiting >= 15 min (or already delayed) promote into the priority tier
    wait_mins = max(0.0, (now_utc - anchor).total_seconds() / 60.0) if anchor else 0.0
    starvation_protected = bool(order.is_delayed or wait_mins >= STARVATION_PROMOTION_MINUTES)
    tier = 0 if (order.is_priority or starvation_protected) else 1
    return (tier, anchor, created, str(order.id))


def _canteen_on_duty_staff_count(db: Session, canteen_id: UUID) -> int:
    cache_ns = f"{NS_QUEUE}:{canteen_id}"
    hit, cached = cache_manager.get_json(cache_ns, "on_duty_staff", l1_ttl=2.0)
    if hit and isinstance(cached, int):
        return cached
    local_today = today_college()
    staff_union = union(
        select(StaffProfile.user_id.label("uid")).where(
            StaffProfile.assigned_canteen_id == canteen_id,
            StaffProfile.is_on_duty.is_(True),
        ),
        select(StaffAttendance.staff_user_id.label("uid")).where(
            StaffAttendance.canteen_id == canteen_id,
            StaffAttendance.attendance_date == local_today,
            StaffAttendance.status == "present",
            StaffAttendance.check_out_at.is_(None),
        ),
    )
    count = int(db.scalar(select(func.count()).select_from(staff_union.subquery())) or 0)
    cache_manager.set_json(cache_ns, "on_duty_staff", count, ttl_seconds=15, l1_ttl=2.0)
    return count


def _canteen_avg_prep_minutes(db: Session, canteen_id: UUID, default_prep: float = 10.0) -> float:
    cache_ns = f"{NS_QUEUE}:{canteen_id}"
    hit, cached = cache_manager.get_json(cache_ns, "avg_prep", l1_ttl=2.0)
    if hit and isinstance(cached, (int, float)):
        return float(cached)
    ready_orders = db.execute(
        select(Order.confirmed_at, Order.ready_at)
        .where(Order.canteen_id == canteen_id, Order.confirmed_at.is_not(None), Order.ready_at.is_not(None))
        .order_by(Order.ready_at.desc())
        .limit(50)
    ).all()
    if not ready_orders:
        val = float(default_prep or 10.0)
    else:
        durations = [max(1.0, (r_at - c_at).total_seconds() / 60.0) for c_at, r_at in ready_orders]
        val = round(sum(durations) / len(durations), 1)
    cache_manager.set_json(cache_ns, "avg_prep", val, ttl_seconds=15, l1_ttl=2.0)
    return val


def _queue_service_window_start_utc() -> datetime:
    """Start of current college service day (with 4h midnight buffer) so old-day orders never pollute active queues."""
    local_now = now_college()
    day_start = local_now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(hours=4)
    return day_start.astimezone(timezone.utc)


def compute_order_queue_metrics_map(
    db: Session,
    orders: list[Order],
    *,
    precomputed_waiting_by_canteen: Optional[dict[UUID, list[Order]]] = None,
    precomputed_canteens: Optional[dict[UUID, Canteen]] = None,
    precomputed_staff_counts: Optional[dict[UUID, int]] = None,
    precomputed_avg_prep: Optional[dict[UUID, float]] = None,
    precomputed_active_counter_counts: Optional[dict[UUID, int]] = None,
    precomputed_item_units: Optional[dict[UUID, int]] = None,
    precomputed_tz_name: Optional[str] = None,
) -> dict[UUID, dict]:
    """Compute real-time queue position, orders ahead, counter position, and dynamic wait from DB."""
    if not orders:
        return {}

    now = datetime.now(timezone.utc)
    waiting_orders_by_cid: dict[UUID, list[UUID]] = {}
    for o in orders:
        if o.status in ACTIVE_QUEUE_WAITING_STATUSES:
            waiting_orders_by_cid.setdefault(o.canteen_id, []).append(o.id)
    waiting_canteen_ids = list(waiting_orders_by_cid.keys())

    pos_lookup: dict[UUID, tuple[int, int, int, int, int]] = {}
    staff_cache: dict[UUID, int] = dict(precomputed_staff_counts or {})
    avg_prep_cache: dict[UUID, float] = dict(precomputed_avg_prep or {})
    active_counter_counts: dict[UUID, int] = dict(precomputed_active_counter_counts or {})
    canteen_open_map: dict[UUID, bool] = {}

    uncached_canteen_ids: list[UUID] = []
    if precomputed_waiting_by_canteen is None:
        for cid in waiting_canteen_ids:
            hit, snap = cache_manager.get_json(f"{NS_QUEUE}:{cid}", "qmetrics_snap", l1_ttl=2.0)
            if hit and isinstance(snap, dict):
                snap_pos = snap.get("pos") or {}
                if all(str(oid) in snap_pos for oid in waiting_orders_by_cid[cid]):
                    for oid_s, vals in snap_pos.items():
                        v5 = int(vals[5]) if len(vals) > 5 else 0
                        v6 = int(vals[6]) if len(vals) > 6 else 0
                        pos_lookup[UUID(oid_s)] = (int(vals[0]), int(vals[1]), int(vals[2]), int(vals[3]), int(vals[4]), v5, v6)
                    staff_cache[cid] = int(snap.get("staff", 1))
                    avg_prep_cache[cid] = float(snap.get("avg_prep", 10.0))
                    active_counter_counts[cid] = int(snap.get("active_counters", 1))
                    canteen_open_map[cid] = bool(snap.get("is_open", True))
                    continue
            uncached_canteen_ids.append(cid)
    else:
        uncached_canteen_ids = list(waiting_canteen_ids)

    if precomputed_canteens is not None:
        canteens = precomputed_canteens
    else:
        canteens = (
            {c.id: c for c in db.scalars(select(Canteen).where(Canteen.id.in_(uncached_canteen_ids))).all()}
            if uncached_canteen_ids
            else {}
        )

    waiting_by_canteen: dict[UUID, list[Order]] = {}
    if uncached_canteen_ids:
        if precomputed_waiting_by_canteen is not None:
            for cid in uncached_canteen_ids:
                waiting_by_canteen[cid] = sorted(precomputed_waiting_by_canteen.get(cid, []), key=_queue_sort_key)
        else:
            service_window_start = _queue_service_window_start_utc()
            all_waiting = db.scalars(
                select(Order).where(
                    Order.canteen_id.in_(uncached_canteen_ids),
                    Order.payment_status == "CONFIRMED",
                    Order.status.in_(ACTIVE_QUEUE_WAITING_STATUSES),
                    Order.created_at >= service_window_start,
                )
            ).all()
            for wo in all_waiting:
                waiting_by_canteen.setdefault(wo.canteen_id, []).append(wo)
            for cid in waiting_by_canteen:
                waiting_by_canteen[cid].sort(key=_queue_sort_key)

    all_waiting_ids = [wo.id for q_list in waiting_by_canteen.values() for wo in q_list]
    waiting_item_units: dict[UUID, int] = dict(precomputed_item_units or {})
    # Reuse already eager-loaded order.items from the caller to avoid redundant SQL round-trips
    for o in orders:
        if o.id not in waiting_item_units and "items" not in sa_inspect(o).unloaded:
            waiting_item_units[o.id] = max(1, sum(int(it.quantity or 0) for it in o.items))
    missing_item_ids = [oid for oid in all_waiting_ids if oid not in waiting_item_units]
    if missing_item_ids:
        for oid, qty_sum in db.execute(
            select(OrderItem.order_id, func.coalesce(func.sum(OrderItem.quantity), 0))
            .where(OrderItem.order_id.in_(missing_item_ids))
            .group_by(OrderItem.order_id)
        ).all():
            waiting_item_units[oid] = int(qty_sum or 1)

    missing_counter_cids = [cid for cid in uncached_canteen_ids if cid not in active_counter_counts]
    if missing_counter_cids:
        for cid_cnt, cnt_num in db.execute(
            select(Counter.canteen_id, func.count(Counter.id))
            .where(Counter.canteen_id.in_(missing_counter_cids), Counter.is_active.is_(True))
            .group_by(Counter.canteen_id)
        ).all():
            active_counter_counts[cid_cnt] = int(cnt_num or 0)

    tz_name = precomputed_tz_name
    today_holidays: Optional[list[CollegeHoliday]] = None
    now_local = None
    active_check_cids = [
        cid
        for cid in waiting_by_canteen
        if (c_o := canteens.get(cid)) is not None and c_o.is_active and not c_o.is_temporarily_closed and not c_o.ordering_paused
    ]
    if active_check_cids:
        if tz_name is None:
            tz_name = get_college_config_snapshot(db).get("college_timezone")
        now_local = now_college(tz_name)
        today_holidays = list(
            db.scalars(
                select(CollegeHoliday).where(
                    CollegeHoliday.is_active.is_(True),
                    CollegeHoliday.holiday_date == now_local.date(),
                    or_(CollegeHoliday.canteen_id.in_(active_check_cids), CollegeHoliday.canteen_id.is_(None)),
                )
            ).all()
        )

    for cid, q_list in waiting_by_canteen.items():
        counter_ranks: dict[UUID, int] = {}
        counter_ahead_units: dict[UUID, int] = {}
        counter_ahead_delays: dict[UUID, int] = {}
        counter_total_units: dict[UUID, int] = {}
        counter_total_prep: dict[UUID, int] = {}
        for wo in q_list:
            if wo.counter_id:
                u = max(1, waiting_item_units.get(wo.id, 1))
                counter_total_units[wo.counter_id] = counter_total_units.get(wo.counter_id, 0) + u
                counter_total_prep[wo.counter_id] = counter_total_prep.get(wo.counter_id, 0) + int(wo.estimated_prep_minutes or 12)
        for idx, wo in enumerate(q_list, start=1):
            c_pos = counter_ranks.get(wo.counter_id, 0) + 1
            counter_ranks[wo.counter_id] = c_pos
            ahead_u = counter_ahead_units.get(wo.counter_id, 0)
            ahead_d = counter_ahead_delays.get(wo.counter_id, 0)
            tot_u = counter_total_units.get(wo.counter_id, 0)
            tot_wl = counter_total_prep.get(wo.counter_id, 0) + (tot_u * 2)
            pos_lookup[wo.id] = (idx, idx - 1, c_pos, ahead_u, ahead_d, tot_u, tot_wl)
            counter_ahead_units[wo.counter_id] = ahead_u + max(1, waiting_item_units.get(wo.id, 1))
            counter_ahead_delays[wo.counter_id] = ahead_d + max(0, int(wo.delayed_minutes or 0))
        if cid not in staff_cache:
            staff_cache[cid] = max(1, _canteen_on_duty_staff_count(db, cid))
        c_obj = canteens.get(cid)
        if cid not in avg_prep_cache:
            avg_prep_cache[cid] = _canteen_avg_prep_minutes(db, cid, float(c_obj.default_prep_time_minutes if c_obj else 10))
        if c_obj is not None:
            op_loaded = "operating_hours" not in sa_inspect(c_obj).unloaded
            pre_op = None
            if op_loaded and now_local is not None:
                wd = now_local.weekday()
                pre_op = next((oh for oh in c_obj.operating_hours if oh.day_of_week == wd), None)
            is_open_c, crowd_c, _eta_c, _act_c = compute_canteen_live_status(
                db,
                c_obj,
                now=now_local,
                precomputed_active_count=len(q_list),
                precomputed_tz_name=tz_name,
                precomputed_holidays=today_holidays,
                precomputed_op_hour=pre_op,
                op_hour_loaded=op_loaded and now_local is not None,
            )
            canteen_open_map[cid] = bool(
                is_open_c
                and not c_obj.ordering_paused
                and crowd_c != "TEMPORARILY_UNAVAILABLE"
                and active_counter_counts.get(cid, 1) > 0
            )
        else:
            canteen_open_map[cid] = True

        if precomputed_waiting_by_canteen is None:
            cache_manager.set_json(
                f"{NS_QUEUE}:{cid}",
                "qmetrics_snap",
                {
                    "pos": {str(wo.id): list(pos_lookup[wo.id]) for wo in q_list if wo.id in pos_lookup},
                    "staff": staff_cache[cid],
                    "avg_prep": avg_prep_cache[cid],
                    "active_counters": active_counter_counts.get(cid, 1),
                    "is_open": canteen_open_map[cid],
                },
                ttl_seconds=3,
                l1_ttl=2.0,
            )

    metrics: dict[UUID, dict] = {}
    for o in orders:
        if o.status == "READY":
            metrics[o.id] = {
                "queue_position": 0,
                "orders_ahead_count": 0,
                "counter_queue_position": 0,
                "dynamic_wait_minutes": 0,
                "waiting_time_available": True,
                "waiting_time_message": None,
                "last_updated_at": now,
            }
            continue
        if o.status not in ACTIVE_QUEUE_WAITING_STATUSES:
            metrics[o.id] = {
                "queue_position": None,
                "orders_ahead_count": None,
                "counter_queue_position": None,
                "dynamic_wait_minutes": 0 if o.status == "COMPLETED" else None,
                "waiting_time_available": True,
                "waiting_time_message": None,
                "last_updated_at": now,
            }
            continue

        q_tuple = pos_lookup.get(o.id, (1, 0, 1, 0, 0, 0, 0))
        q_pos, ahead_total, cnt_pos, ahead_units, ahead_delays = q_tuple[:5]
        cnt_active_units = q_tuple[5] if len(q_tuple) > 5 else 0
        cnt_workload_mins = q_tuple[6] if len(q_tuple) > 6 else 0
        cnt_ahead = max(0, cnt_pos - 1)
        staff_cnt = staff_cache.get(o.canteen_id, 1)
        cnt_active_counters = max(1, active_counter_counts.get(o.canteen_id, 1))
        avg_prep = avg_prep_cache.get(o.canteen_id, float(o.estimated_prep_minutes or 10))
        wait_avail = canteen_open_map.get(o.canteen_id, True)

        base_target = max(1, int(o.estimated_prep_minutes or 10) + int(o.delayed_minutes or 0))
        if o.status == "PREPARING" and o.preparing_at:
            prep_at = o.preparing_at if o.preparing_at.tzinfo else o.preparing_at.replace(tzinfo=timezone.utc)
            elapsed_prep = max(0.0, (now - prep_at).total_seconds() / 60.0)
            self_rem = max(1, round(base_target - elapsed_prep))
        else:
            self_rem = base_target

        parallel_capacity = max(1, staff_cnt + max(0, cnt_active_counters - 1))
        per_order_factor = max(1.0, min(6.0, avg_prep / parallel_capacity))
        complexity_extra = min(10, int(ahead_units // max(3, parallel_capacity * 2))) if cnt_ahead > 0 else 0
        ahead_delay_carry = min(15, round(ahead_delays / max(1, parallel_capacity) * 0.5)) if ahead_delays > 0 else 0
        queue_delay = (max(cnt_ahead, round(cnt_ahead * per_order_factor)) + complexity_extra + ahead_delay_carry) if cnt_ahead > 0 else 0
        dynamic_wait = max(1, int(self_rem + queue_delay))

        metrics[o.id] = {
            "queue_position": cnt_pos,
            "orders_ahead_count": cnt_ahead,
            "counter_queue_position": cnt_pos,
            "counter_active_item_units": cnt_active_units,
            "counter_workload_minutes": cnt_workload_mins,
            "dynamic_wait_minutes": dynamic_wait if wait_avail else None,
            "waiting_time_available": wait_avail,
            "waiting_time_message": None if wait_avail else "Waiting time currently unavailable.",
            "last_updated_at": now,
        }
    return metrics


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def compute_order_sla_snapshot(order: Order, *, now: Optional[datetime] = None) -> dict:
    """Compute authoritative server-time countdown & warning state for an order."""
    cur = _as_utc(now) or datetime.now(timezone.utc)
    paid_at = _as_utc(order.confirmed_at)
    deadline = _as_utc(order.prep_deadline_at)
    if deadline is None and order.payment_status == "CONFIRMED":
        anchor = paid_at or _as_utc(order.created_at) or cur
        deadline = anchor + timedelta(minutes=PREP_SLA_MINUTES)

    if order.status in ("READY", "COMPLETED", "CANCELLED", "REJECTED", "PAYMENT_FAILED") or order.payment_status != "CONFIRMED":
        remaining_seconds = 0 if order.status in ("READY", "COMPLETED") else None
        warning_stage = "delayed" if (order.is_delayed and order.status not in ("COMPLETED", "CANCELLED", "REJECTED")) else None
        return {
            "server_time": cur,
            "paid_at": paid_at,
            "prep_deadline_at": deadline,
            "remaining_seconds": remaining_seconds,
            "is_delayed": bool(order.is_delayed),
            "delayed_at": _as_utc(order.delayed_at),
            "warning_stage": warning_stage,
        }

    remaining_seconds = max(0, int((deadline - cur).total_seconds())) if deadline else 0
    is_delayed = bool(order.is_delayed) or remaining_seconds <= 0
    if is_delayed:
        warning_stage = "delayed"
    elif remaining_seconds <= WARNING_5_THRESHOLD_SECONDS:
        warning_stage = "warning_5m"
    elif remaining_seconds <= WARNING_10_THRESHOLD_SECONDS:
        warning_stage = "warning_10m"
    else:
        warning_stage = None

    return {
        "server_time": cur,
        "paid_at": paid_at,
        "prep_deadline_at": deadline,
        "remaining_seconds": remaining_seconds,
        "is_delayed": is_delayed,
        "delayed_at": _as_utc(order.delayed_at) or (cur if is_delayed else None),
        "warning_stage": warning_stage,
    }


def evaluate_order_sla_and_warnings(
    db: Session,
    orders: list[Order],
    *,
    now: Optional[datetime] = None,
    emit_notifications: bool = True,
) -> int:
    """
    Idempotently evaluate 30-minute SLA countdown thresholds (10m warning, 5m warning, 0m DELAYED)
    for active confirmed orders using atomic compare-and-set DB updates so concurrent tabs, polls,
    or serverless instances trigger each threshold at most once per order.
    """
    cur = _as_utc(now) or datetime.now(timezone.utc)
    active_orders = [
        o
        for o in orders
        if o.payment_status == "CONFIRMED" and o.status in ACTIVE_QUEUE_WAITING_STATUSES
    ]
    if not active_orders:
        return 0

    triggered = 0
    needs_commit = False

    for o in active_orders:
        paid_at = _as_utc(o.confirmed_at) or _as_utc(o.created_at) or cur
        deadline = _as_utc(o.prep_deadline_at)
        if deadline is None:
            deadline = paid_at + timedelta(minutes=PREP_SLA_MINUTES)
            res_dl = db.execute(
                update(Order)
                .where(Order.id == o.id, Order.prep_deadline_at.is_(None))
                .values(prep_deadline_at=deadline)
            )
            if (res_dl.rowcount or 0) > 0:
                o.prep_deadline_at = deadline
                needs_commit = True

        remaining_secs = (deadline - cur).total_seconds()
        if remaining_secs > WARNING_10_THRESHOLD_SECONDS:
            continue

        # 1. Crossed 00:00 -> mark DELAYED once (never changes active queue membership or QR validity)
        if remaining_secs <= 0:
            if not o.is_delayed or o.delay_notified_at is None:
                res = db.execute(
                    update(Order)
                    .where(
                        Order.id == o.id,
                        Order.status.in_(ACTIVE_QUEUE_WAITING_STATUSES),
                        Order.delay_notified_at.is_(None),
                    )
                    .values(
                        is_delayed=True,
                        delayed_at=func.coalesce(Order.delayed_at, cur),
                        delay_notified_at=cur,
                        warning_10_sent_at=func.coalesce(Order.warning_10_sent_at, cur),
                        warning_5_sent_at=func.coalesce(Order.warning_5_sent_at, cur),
                        delay_reason=func.coalesce(
                            Order.delay_reason,
                            "Preparation exceeded 30-minute target; marked DELAYED",
                        ),
                    )
                )
                if (res.rowcount or 0) > 0:
                    o.is_delayed = True
                    o.delayed_at = o.delayed_at or cur
                    o.delay_notified_at = cur
                    o.warning_10_sent_at = o.warning_10_sent_at or cur
                    o.warning_5_sent_at = o.warning_5_sent_at or cur
                    if not o.delay_reason:
                        o.delay_reason = "Preparation exceeded 30-minute target; marked DELAYED"
                    db.add(
                        OrderStatusHistory(
                            order_id=o.id,
                            from_status=o.status,
                            to_status=o.status,
                            reason="Preparation exceeded 30-minute target; marked DELAYED",
                            metadata_json={"event": "delay_threshold_reached", "prep_deadline_at": deadline.isoformat()},
                        )
                    )
                    if emit_notifications:
                        try:
                            from app.services.notification_service import notify_order_sla_delayed

                            notify_order_sla_delayed(db, o)
                        except Exception:
                            pass
                    try:
                        from app.services.command_center_service import record_auto_incident

                        record_auto_incident(
                            db,
                            canteen_id=o.canteen_id,
                            category="order_delay",
                            severity="medium",
                            title=f"Order {o.order_number} exceeded 30-min SLA target",
                            description=f"Order {o.order_number} crossed preparation deadline at {deadline.isoformat()} while in status {o.status}.",
                            evidence={"order_number": o.order_number, "status": o.status, "prep_deadline_at": deadline.isoformat()},
                            related_entity_type="order",
                            related_entity_id=o.order_number,
                        )
                    except Exception:
                        pass
                    triggered += 1
                    needs_commit = True
            continue

        # 2. Crossed 05:00 remaining -> trigger 5m urgent warning once (silently close 10m if skipped offline)
        if remaining_secs <= WARNING_5_THRESHOLD_SECONDS:
            if o.warning_5_sent_at is None:
                res = db.execute(
                    update(Order)
                    .where(
                        Order.id == o.id,
                        Order.status.in_(ACTIVE_QUEUE_WAITING_STATUSES),
                        Order.warning_5_sent_at.is_(None),
                    )
                    .values(
                        warning_10_sent_at=func.coalesce(Order.warning_10_sent_at, cur),
                        warning_5_sent_at=cur,
                    )
                )
                if (res.rowcount or 0) > 0:
                    o.warning_10_sent_at = o.warning_10_sent_at or cur
                    o.warning_5_sent_at = cur
                    db.add(
                        OrderStatusHistory(
                            order_id=o.id,
                            from_status=o.status,
                            to_status=o.status,
                            reason="5-minute preparation warning sent",
                            metadata_json={"event": "warning_5m_sent", "remaining_seconds": int(remaining_secs)},
                        )
                    )
                    if emit_notifications:
                        try:
                            from app.services.notification_service import notify_order_prep_warning

                            notify_order_prep_warning(db, o, minutes_left=5)
                        except Exception:
                            pass
                    triggered += 1
                    needs_commit = True
            continue

        # 3. Crossed 10:00 remaining -> trigger 10m warning once
        if o.warning_10_sent_at is None:
            res = db.execute(
                update(Order)
                .where(
                    Order.id == o.id,
                    Order.status.in_(ACTIVE_QUEUE_WAITING_STATUSES),
                    Order.warning_10_sent_at.is_(None),
                )
                .values(warning_10_sent_at=cur)
            )
            if (res.rowcount or 0) > 0:
                o.warning_10_sent_at = cur
                db.add(
                    OrderStatusHistory(
                        order_id=o.id,
                        from_status=o.status,
                        to_status=o.status,
                        reason="10-minute preparation warning sent",
                        metadata_json={"event": "warning_10m_sent", "remaining_seconds": int(remaining_secs)},
                    )
                )
                if emit_notifications:
                    try:
                        from app.services.notification_service import notify_order_prep_warning

                        notify_order_prep_warning(db, o, minutes_left=10)
                    except Exception:
                        pass
                triggered += 1
                needs_commit = True

    if needs_commit:
        try:
            db.commit()
        except Exception:
            db.rollback()
    return triggered


def sweep_active_order_sla_deadlines(
    db: Session,
    *,
    canteen_id: Optional[UUID] = None,
    now: Optional[datetime] = None,
    actor_user_id: Optional[UUID] = None,
    trigger: str = "manual",
) -> dict[str, Any]:
    """
    Indexed batch sweep of active confirmed orders within 10 minutes of (or past) their 30-minute
    prep_deadline_at. Safe to run repeatedly from admin Run SLA Check or scheduled maintenance.
    Records execution summary in audit_logs when invoked manually by an administrator.
    """
    cur = _as_utc(now) or datetime.now(timezone.utc)
    cutoff = cur + timedelta(seconds=WARNING_10_THRESHOLD_SECONDS)
    stmt = (
        select(Order)
        .where(
            Order.payment_status == "CONFIRMED",
            Order.status.in_(ACTIVE_QUEUE_WAITING_STATUSES),
            (Order.prep_deadline_at.is_(None)) | (Order.prep_deadline_at <= cutoff),
        )
        .limit(500)
    )
    if canteen_id is not None:
        stmt = stmt.where(Order.canteen_id == canteen_id)
    orders = list(db.scalars(stmt).all())
    triggered = evaluate_order_sla_and_warnings(db, orders, now=cur, emit_notifications=True)
    # Anti-starvation: automatically escalate overdue orders across active canteens
    escalated_total = 0
    try:
        target_cids = (
            [canteen_id]
            if canteen_id is not None
            else list(db.scalars(select(Canteen.id).where(Canteen.is_active.is_(True))).all())
        )
        for cid in target_cids:
            esc = escalate_overdue_orders(db, canteen_id=cid, actor_user_id=actor_user_id)
            escalated_total += int(esc.get("escalated_count", 0))
    except Exception:
        pass
    summary: dict[str, Any] = {
        "checked_orders": len(orders),
        "events_triggered": triggered,
        "escalated_orders": escalated_total,
        "executed_at": cur.isoformat(),
        "trigger": trigger,
    }
    if actor_user_id is not None:
        record_audit_log(
            db,
            action="queue.sla_sweep",
            entity_type="canteen",
            entity_id=str(canteen_id) if canteen_id else "all",
            actor_user_id=actor_user_id,
            details=summary,
        )
        db.commit()
    return summary


def select_optimal_counter(
    db: Session,
    *,
    canteen_id: UUID,
    explicit_counter_id: Optional[UUID] = None,
    food_preferred_counter_id: Optional[UUID] = None,
    is_express_eligible: bool = False,
    lock_for_assignment: bool = False,
) -> tuple[UUID, str]:
    """
    Dynamically route incoming orders across active canteen counters using estimated
    preparation workload (prep minutes + active item units), protected by transaction
    advisory locking when `lock_for_assignment=True` so concurrent payments never assign
    from the same stale workload snapshot.
    """
    if explicit_counter_id:
        cnt = db.get(Counter, explicit_counter_id)
        if not cnt or cnt.canteen_id != canteen_id or not cnt.is_active:
            raise HTTPException(status_code=400, detail="Invalid pickup counter")
        return cnt.id, "explicit"

    def _compute() -> tuple[UUID, str]:
        if lock_for_assignment and db.bind and db.bind.dialect.name == "postgresql":
            db.execute(
                text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
                {"lock_key": f"cb_counter_assign:{canteen_id}"},
            )

        counters = db.scalars(
            select(Counter).where(Counter.canteen_id == canteen_id, Counter.is_active.is_(True)).order_by(Counter.code.asc())
        ).all()
        if not counters:
            raise HTTPException(status_code=400, detail="No active pickup counter configured for this canteen")
        if len(counters) == 1:
            return counters[0].id, "single_counter"

        # Order counts & sum of estimated preparation minutes per counter
        load_rows = db.execute(
            select(
                Order.counter_id,
                func.count(Order.id),
                func.coalesce(func.sum(Order.estimated_prep_minutes), 0),
            )
            .where(
                Order.canteen_id == canteen_id,
                Order.status.in_(ACTIVE_COUNTER_LOAD_STATUSES),
            )
            .group_by(Order.counter_id)
        ).all()
        order_counts = {cid: int(cnt or 0) for cid, cnt, _ in load_rows}
        prep_mins = {cid: int(pmin or 0) for cid, _, pmin in load_rows}

        # Active item units per counter for finer workload balancing
        item_rows = db.execute(
            select(Order.counter_id, func.coalesce(func.sum(OrderItem.quantity), 0))
            .join(OrderItem, OrderItem.order_id == Order.id)
            .where(
                Order.canteen_id == canteen_id,
                Order.status.in_(ACTIVE_COUNTER_LOAD_STATUSES),
            )
            .group_by(Order.counter_id)
        ).all()
        item_units = {cid: int(qty or 0) for cid, qty in item_rows}

        def _workload(cid: UUID) -> int:
            return prep_mins.get(cid, 0) + (item_units.get(cid, 0) * 2)

        def _score(c: Counter) -> tuple[float, int, int, str]:
            wl = _workload(c.id)
            active = order_counts.get(c.id, 0)
            cap = max(1, int(c.max_queue_capacity or 25))
            return (wl / float(cap), wl, active, c.code)

        if is_express_eligible:
            express_candidates = [
                c for c in counters if c.counter_type == "express" and order_counts.get(c.id, 0) < max(1, c.max_queue_capacity)
            ]
            if express_candidates:
                chosen = min(express_candidates, key=_score)
                return chosen.id, "express_lane"

        standard_with_cap = [
            c for c in counters if c.counter_type != "express" and order_counts.get(c.id, 0) < max(1, c.max_queue_capacity)
        ]
        pool = standard_with_cap or [c for c in counters if order_counts.get(c.id, 0) < max(1, c.max_queue_capacity)] or list(counters)

        # Under post-payment workload assignment, always prefer the lowest-workload counter cleanly
        if not lock_for_assignment and food_preferred_counter_id:
            min_active = min(order_counts.get(c.id, 0) for c in pool)
            pref = next((c for c in pool if c.id == food_preferred_counter_id), None)
            if pref:
                pref_active = order_counts.get(pref.id, 0)
                pref_cap = max(1, pref.max_queue_capacity)
                if (pref_active / pref_cap) < 0.8 and pref_active <= (min_active + 1):
                    return pref.id, "food_default"

        chosen = min(pool, key=_score)
        return chosen.id, "workload_balanced"

    if lock_for_assignment and (not db.bind or db.bind.dialect.name != "postgresql"):
        with _COUNTER_ASSIGN_THREAD_LOCK:
            return _compute()
    return _compute()


def assign_order_counter(
    db: Session,
    *,
    order_id: UUID,
    counter_id: UUID,
    actor_user_id: UUID,
) -> dict:
    order = db.scalar(select(Order).where(Order.id == order_id).with_for_update())
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.status in ("COMPLETED", "CANCELLED", "REJECTED"):
        raise HTTPException(status_code=409, detail=f"Cannot reassign counter for order in status {order.status}")

    counter = db.get(Counter, counter_id)
    if not counter or counter.canteen_id != order.canteen_id or not counter.is_active:
        raise HTTPException(status_code=400, detail="Target counter is invalid or inactive for this canteen")

    old_counter = db.get(Counter, order.counter_id)
    order.counter_id = counter.id
    token_row = db.scalar(select(PickupToken).where(PickupToken.order_id == order.id).with_for_update())
    if token_row:
        token_row.counter_id = counter.id
    receipt_row = db.scalar(select(Receipt).where(Receipt.order_id == order.id).with_for_update())
    if receipt_row and isinstance(receipt_row.receipt_snapshot, dict):
        updated_snap = dict(receipt_row.receipt_snapshot)
        updated_snap["counter_name"] = counter.name
        updated_snap["counter_code"] = counter.code
        receipt_row.receipt_snapshot = updated_snap

    record_audit_log(
        db,
        action="queue.counter_reassigned",
        entity_type="order",
        entity_id=order.order_number,
        actor_user_id=actor_user_id,
        details={
            "from_counter_id": str(old_counter.id) if old_counter else None,
            "from_counter_name": old_counter.name if old_counter else None,
            "to_counter_id": str(counter.id),
            "to_counter_name": counter.name,
        },
    )
    db.commit()
    invalidate_board_and_queue(order.canteen_id)
    emit_order_event_sync(
        str(order.canteen_id),
        str(order.id),
        "queue.counter_reassigned",
        {"counter_id": str(counter.id), "counter_name": counter.name},
    )
    return get_live_queue_dashboard(db, order.canteen_id)


def escalate_overdue_orders(
    db: Session,
    *,
    canteen_id: UUID,
    actor_user_id: UUID,
) -> dict:
    canteen = db.get(Canteen, canteen_id)
    if not canteen or not canteen.is_active:
        raise HTTPException(status_code=404, detail="Canteen not found")

    now = datetime.now(timezone.utc)
    candidates = db.scalars(
        select(Order)
        .where(
            Order.canteen_id == canteen_id,
            Order.status.in_(ACTIVE_QUEUE_WAITING_STATUSES),
            Order.is_priority.is_(False),
        )
        .with_for_update()
    ).all()

    escalated_numbers: list[str] = []
    for o in candidates:
        anchor = o.confirmed_at or o.created_at
        if anchor and anchor.tzinfo is None:
            anchor = anchor.replace(tzinfo=timezone.utc)
        elapsed_mins = (now - anchor).total_seconds() / 60.0
        sla_mins = int(o.estimated_prep_minutes or 12) + int(o.delayed_minutes or 0)
        if elapsed_mins > sla_mins:
            o.is_priority = True
            if not o.delay_reason:
                o.delay_reason = "Auto-escalated due to wait exceeding estimated prep window"
            escalated_numbers.append(o.order_number)

    if escalated_numbers:
        record_audit_log(
            db,
            action="queue.overdue_escalated",
            entity_type="canteen",
            entity_id=str(canteen_id),
            actor_user_id=actor_user_id,
            details={"escalated_order_numbers": escalated_numbers},
        )
        db.commit()
        emit_order_event_sync(
            str(canteen_id),
            "queue",
            "queue.escalated",
            {"escalated_count": len(escalated_numbers), "order_numbers": escalated_numbers},
        )

    return {
        "escalated_count": len(escalated_numbers),
        "escalated_order_numbers": escalated_numbers,
        "dashboard": get_live_queue_dashboard(db, canteen_id),
    }


def get_live_queue_dashboard(db: Session, canteen_id: UUID) -> dict:
    cache_ns = f"{NS_QUEUE}:{canteen_id}"
    hit, cached = cache_manager.get_json(cache_ns, "dashboard", l1_ttl=1.0)
    if hit and isinstance(cached, dict):
        return cached

    canteen = db.get(Canteen, canteen_id)
    if not canteen or not canteen.is_active:
        raise HTTPException(status_code=404, detail="Canteen not found")

    now = datetime.now(timezone.utc)
    fifteen_mins_ago = now - timedelta(minutes=15)

    # Fetch live non-completed orders once and derive all queue/status/delay counts in memory
    all_live_orders = list(
        db.scalars(
            select(Order).where(
                Order.canteen_id == canteen_id,
                Order.status.in_(("PAYMENT_CONFIRMED", "PLACED", "ACCEPTED", "PREPARING", "READY")),
            )
        ).all()
    )
    placed_count = sum(1 for o in all_live_orders if o.status == "PLACED")
    accepted_count = sum(1 for o in all_live_orders if o.status == "ACCEPTED")
    preparing_count = sum(1 for o in all_live_orders if o.status == "PREPARING")
    ready_count = sum(1 for o in all_live_orders if o.status == "READY")
    waiting_orders = [o for o in all_live_orders if o.status in ACTIVE_CROWD_STATUSES]
    active_count_pre = len(waiting_orders)
    delayed_count = sum(1 for o in waiting_orders if (o.delayed_minutes or 0) > 0)

    is_open, crowd, base_eta, active_count = compute_canteen_live_status(
        db, canteen, precomputed_active_count=active_count_pre
    )

    recent_15m = db.scalar(
        select(func.count(Order.id)).where(
            Order.canteen_id == canteen_id,
            Order.payment_status == "CONFIRMED",
            Order.created_at >= fifteen_mins_ago,
        )
    ) or 0
    orders_per_min = round(float(recent_15m) / 15.0, 2)
    avg_prep = _canteen_avg_prep_minutes(db, canteen_id, float(canteen.default_prep_time_minutes))
    on_duty_staff = _canteen_on_duty_staff_count(db, canteen_id)

    kitchens = db.scalars(select(Kitchen).where(Kitchen.canteen_id == canteen_id, Kitchen.is_active.is_(True))).all()
    total_kitchen_cap = sum(k.max_active_orders for k in kitchens) or canteen.max_concurrent_orders
    kitchen_workload_pct = round(min(100.0, (active_count / max(1, total_kitchen_cap)) * 100.0), 1)

    counters = db.scalars(select(Counter).where(Counter.canteen_id == canteen_id, Counter.is_active.is_(True)).order_by(Counter.code)).all()
    counter_map = {c.id: c for c in counters}

    active_orders = [o for o in all_live_orders if o.status in ("PLACED", "ACCEPTED", "PREPARING", "READY")]
    active_orders.sort(
        key=lambda o: (
            1 if o.status == "READY" else 0,
            0 if o.is_priority else 1,
            (o.confirmed_at or o.created_at).replace(tzinfo=timezone.utc) if (o.confirmed_at or o.created_at).tzinfo is None else (o.confirmed_at or o.created_at),
            str(o.id),
        )
    )
    active_order_ids = [o.id for o in active_orders]
    item_counts: dict[UUID, int] = {}
    if active_order_ids:
        for oid, q_sum in db.execute(
            select(OrderItem.order_id, func.coalesce(func.sum(OrderItem.quantity), 0))
            .where(OrderItem.order_id.in_(active_order_ids))
            .group_by(OrderItem.order_id)
        ).all():
            item_counts[oid] = int(q_sum or 0)

    metrics_map = compute_order_queue_metrics_map(
        db,
        active_orders,
        precomputed_waiting_by_canteen={canteen_id: waiting_orders},
        precomputed_canteens={canteen_id: canteen},
        precomputed_staff_counts={canteen_id: max(1, on_duty_staff)},
        precomputed_avg_prep={canteen_id: avg_prep},
        precomputed_active_counter_counts={canteen_id: len(counters)},
        precomputed_item_units={oid: max(1, cnt) for oid, cnt in item_counts.items()},
    )

    token_map = (
        {t.order_id: t.token_code for t in db.scalars(select(PickupToken).where(PickupToken.order_id.in_(active_order_ids))).all()}
        if active_order_ids
        else {}
    )
    cust_ids = list({o.customer_id for o in active_orders if o.customer_id is not None})
    user_names = (
        {u.id: u.full_name for u in db.scalars(select(User).where(User.id.in_(cust_ids))).all()}
        if cust_ids
        else {}
    )

    active_orders_queue = []
    delayed_orders = []
    waiting_waits: list[int] = []
    counter_waiting_counts: dict[UUID, int] = {}
    counter_ready_counts: dict[UUID, int] = {}

    for o in active_orders:
        m = metrics_map.get(o.id, {})
        if o.status == "READY":
            counter_ready_counts[o.counter_id] = counter_ready_counts.get(o.counter_id, 0) + 1
        elif o.status in ACTIVE_QUEUE_WAITING_STATUSES:
            counter_waiting_counts[o.counter_id] = counter_waiting_counts.get(o.counter_id, 0) + 1
            if m.get("dynamic_wait_minutes") is not None:
                waiting_waits.append(int(m["dynamic_wait_minutes"]))

        anchor = o.confirmed_at or o.created_at
        if anchor and anchor.tzinfo is None:
            anchor = anchor.replace(tzinfo=timezone.utc)
        elapsed_mins = round(max(0.0, (now - anchor).total_seconds() / 60.0), 1)
        sla_mins = int(o.estimated_prep_minutes or 12) + int(o.delayed_minutes or 0)
        is_overdue = (o.status != "READY") and (elapsed_mins > sla_mins)
        cnt_obj = counter_map.get(o.counter_id)
        cust_label = user_names.get(o.customer_id) or (o.guest_name.strip() if o.guest_name else None) or "Walk-in / Guest"

        entry = {
            "order_id": str(o.id),
            "order_number": o.order_number,
            "token_code": token_map.get(o.id),
            "status": o.status,
            "counter_id": str(o.counter_id),
            "counter_name": cnt_obj.name if cnt_obj else "Counter",
            "counter_type": cnt_obj.counter_type if cnt_obj else "pickup",
            "customer_name": cust_label,
            "is_priority": bool(o.is_priority),
            "queue_position": m.get("queue_position"),
            "orders_ahead_count": m.get("orders_ahead_count"),
            "counter_queue_position": m.get("counter_queue_position"),
            "dynamic_wait_minutes": m.get("dynamic_wait_minutes"),
            "elapsed_minutes": elapsed_mins,
            "estimated_prep_minutes": int(o.estimated_prep_minutes or 12),
            "delayed_minutes": int(o.delayed_minutes or 0),
            "delay_reason": o.delay_reason,
            "is_overdue": is_overdue,
            "item_count": item_counts.get(o.id, 0),
            "created_at": o.created_at.isoformat() if o.created_at else None,
            "confirmed_at": o.confirmed_at.isoformat() if o.confirmed_at else None,
        }
        active_orders_queue.append(entry)
        if o.delayed_minutes > 0 or is_overdue:
            delayed_orders.append(entry)

    counter_workloads = []
    for cnt in counters:
        waiting_cnt = counter_waiting_counts.get(cnt.id, 0)
        ready_cnt = counter_ready_counts.get(cnt.id, 0)
        cnt_total_active = waiting_cnt + ready_cnt
        cap = max(1, cnt.max_queue_capacity)
        util = round(min(100.0, (waiting_cnt / cap) * 100.0), 1)
        counter_workloads.append({
            "counter_id": str(cnt.id),
            "name": cnt.name,
            "code": cnt.code,
            "counter_type": cnt.counter_type,
            "waiting_orders": waiting_cnt,
            "ready_orders": ready_cnt,
            "active_orders": int(cnt_total_active),
            "max_queue_capacity": cnt.max_queue_capacity,
            "utilization_percent": util,
            "is_overloaded": waiting_cnt >= cnt.max_queue_capacity,
        })

    avg_wait_minutes = round(sum(waiting_waits) / len(waiting_waits), 1) if waiting_waits else float(base_eta)
    waiting_available = bool(is_open and not canteen.ordering_paused and crowd != "TEMPORARILY_UNAVAILABLE" and len(counters) > 0)
    waiting_msg = None if waiting_available else "Waiting time currently unavailable."

    congestion_warnings: list[str] = []
    if canteen.ordering_paused:
        congestion_warnings.append(f"Ordering is currently paused ({canteen.pause_reason or 'peak crowd management'}).")
    elif not is_open:
        congestion_warnings.append("Canteen is currently outside operating hours.")
    if crowd in ("HIGH", "VERY_HIGH"):
        congestion_warnings.append(f"Crowd level is {crowd} ({active_count} active orders in queue).")
    if kitchen_workload_pct >= 85.0:
        congestion_warnings.append(f"Kitchen workload is at {kitchen_workload_pct}% of configured capacity.")
    overloaded_counters = [cw["name"] for cw in counter_workloads if cw["is_overloaded"]]
    if overloaded_counters:
        congestion_warnings.append(f"Overloaded pickup counter(s): {', '.join(overloaded_counters)}.")
    if delayed_orders:
        congestion_warnings.append(f"{len(delayed_orders)} order(s) currently delayed or past estimated prep window.")

    result = {
        "canteen_id": str(canteen.id),
        "canteen_name": canteen.name,
        "is_open_now": is_open,
        "ordering_paused": canteen.ordering_paused,
        "pause_reason": canteen.pause_reason,
        "crowd_level": crowd,
        "congestion_warnings": congestion_warnings,
        "data_classification": "estimated",
        "last_updated_at": now.isoformat(),
        "waiting_time_available": waiting_available,
        "waiting_time_message": waiting_msg,
        "active_order_count": active_count,
        "waiting_prep_count": int(placed_count + accepted_count),
        "placed_count": int(placed_count),
        "accepted_count": int(accepted_count),
        "preparing_count": int(preparing_count),
        "ready_count": int(ready_count),
        "delayed_order_count": max(int(delayed_count), len(delayed_orders)),
        "orders_per_minute": orders_per_min,
        "average_prep_time_minutes": avg_prep,
        "average_wait_minutes": avg_wait_minutes if waiting_available else None,
        "estimated_wait_minutes": base_eta if waiting_available else None,
        "kitchen_workload_percent": kitchen_workload_pct,
        "on_duty_staff_count": int(on_duty_staff),
        "max_concurrent_orders": canteen.max_concurrent_orders,
        "auto_throttle_enabled": canteen.auto_throttle_enabled,
        "counter_workloads": counter_workloads,
        "active_orders_queue": active_orders_queue,
        "delayed_orders": delayed_orders,
    }
    cache_manager.set_json(cache_ns, "dashboard", result, ttl_seconds=3, l1_ttl=1.0)
    return result


def estimate_prep_time(db: Session, canteen_id: UUID, item_ids: list[UUID]) -> dict:
    dash = get_live_queue_dashboard(db, canteen_id)
    canteen = db.get(Canteen, canteen_id)
    now_iso = datetime.now(timezone.utc).isoformat()
    if not dash.get("waiting_time_available", True):
        return {
            "canteen_id": str(canteen_id),
            "crowd_level": dash["crowd_level"],
            "data_classification": "estimated",
            "waiting_time_available": False,
            "waiting_time_message": "Waiting time currently unavailable.",
            "estimated_minutes": None,
            "active_order_count": dash["active_order_count"],
            "on_duty_staff_count": dash["on_duty_staff_count"],
            "peak_buffer_minutes": 0,
            "last_updated_at": now_iso,
        }
    max_item_prep = canteen.default_prep_time_minutes if canteen else 5
    complexity_bonus = 0
    if item_ids:
        items = db.scalars(select(FoodItem).where(FoodItem.id.in_(item_ids))).all()
        if items:
            max_item_prep = max(i.prep_time_minutes for i in items)
            complexity_bonus = min(15, max(0, len(items) - 1) * 2)
    staff_factor = max(1, dash["on_duty_staff_count"])
    queue_penalty = int(dash["active_order_count"] / staff_factor) * 2
    peak_buffer = (
        canteen.peak_hour_buffer_minutes
        if (canteen and dash["crowd_level"] in ("HIGH", "VERY_HIGH"))
        else 0
    )
    hist_blend = round(dash["average_prep_time_minutes"]) if dash["active_order_count"] > 0 else max_item_prep
    base_est = dash["estimated_wait_minutes"] or max_item_prep
    estimated = max(
        base_est,
        max(max_item_prep, hist_blend) + complexity_bonus + queue_penalty + peak_buffer,
    )
    return {
        "canteen_id": str(canteen_id),
        "crowd_level": dash["crowd_level"],
        "data_classification": "estimated",
        "waiting_time_available": True,
        "waiting_time_message": None,
        "estimated_minutes": int(estimated),
        "active_order_count": dash["active_order_count"],
        "on_duty_staff_count": dash["on_duty_staff_count"],
        "peak_buffer_minutes": int(peak_buffer),
        "last_updated_at": now_iso,
    }


def record_queue_estimate_for_order(db: Session, order: Order) -> None:
    """Persist initial wait estimate when an order is confirmed for accuracy auditing (never alters Order timestamps)."""
    from app.models.enterprise import QueueEstimateHistory

    existing = db.scalar(select(QueueEstimateHistory.id).where(QueueEstimateHistory.order_id == order.id))
    if existing:
        return
    canteen = db.get(Canteen, order.canteen_id)
    metrics = compute_order_queue_metrics_map(db, [order]).get(order.id, {})
    on_duty = _canteen_on_duty_staff_count(db, order.canteen_id)
    active_cnt = int(
        db.scalar(
            select(func.count(Order.id)).where(
                Order.canteen_id == order.canteen_id,
                Order.status.in_(ACTIVE_QUEUE_WAITING_STATUSES),
            )
        )
        or 0
    )
    est_wait = int(metrics.get("dynamic_wait_minutes") or order.estimated_prep_minutes or 10)
    db.add(
        QueueEstimateHistory(
            canteen_id=order.canteen_id,
            counter_id=order.counter_id,
            order_id=order.id,
            estimated_wait_minutes=est_wait,
            estimated_prep_minutes=int(order.estimated_prep_minutes or 10),
            queue_position_at_creation=int(metrics.get("queue_position") or 1),
            active_orders_at_creation=active_cnt,
            on_duty_staff_at_creation=max(1, on_duty),
            estimated_at=datetime.now(timezone.utc),
            data_classification="estimated",
        )
    )
    if canteen:
        _is_open, crowd, base_eta, _act = compute_canteen_live_status(db, canteen, precomputed_active_count=active_cnt)
        if crowd in ("HIGH", "VERY_HIGH"):
            try:
                from app.services.notification_service import notify_queue_congestion

                notify_queue_congestion(
                    db,
                    canteen_id=canteen.id,
                    canteen_name=canteen.name,
                    crowd_level=crowd,
                    active_orders=active_cnt,
                    est_wait_minutes=int(base_eta or est_wait),
                )
            except Exception:
                pass


def finalize_queue_estimate_for_order(db: Session, order: Order) -> None:
    """Record actual wait & prep duration when order becomes READY without altering historical Order timestamps."""
    from app.models.enterprise import QueueEstimateHistory

    row = db.scalar(select(QueueEstimateHistory).where(QueueEstimateHistory.order_id == order.id))
    if not row:
        return
    ready_at = order.ready_at or datetime.now(timezone.utc)
    if ready_at.tzinfo is None:
        ready_at = ready_at.replace(tzinfo=timezone.utc)
    est_at = row.estimated_at
    if est_at and est_at.tzinfo is None:
        est_at = est_at.replace(tzinfo=timezone.utc)
    confirm_anchor = order.confirmed_at or est_at or order.created_at
    if confirm_anchor and confirm_anchor.tzinfo is None:
        confirm_anchor = confirm_anchor.replace(tzinfo=timezone.utc)
    actual_wait = max(0.0, (ready_at - confirm_anchor).total_seconds() / 60.0)
    prep_anchor = order.preparing_at or confirm_anchor
    if prep_anchor and prep_anchor.tzinfo is None:
        prep_anchor = prep_anchor.replace(tzinfo=timezone.utc)
    actual_prep = max(0.0, (ready_at - prep_anchor).total_seconds() / 60.0)
    row.actual_ready_at = ready_at
    row.actual_wait_minutes = round(actual_wait, 2)
    row.actual_prep_minutes = round(actual_prep, 2)
    row.absolute_error_minutes = round(abs(float(row.estimated_wait_minutes) - actual_wait), 2)


def get_queue_accuracy_metrics(db: Session, canteen_id: UUID, days: int = 30) -> dict:
    """Compute real queue estimate vs actual ready-time error metrics from QueueEstimateHistory (zero fabrication)."""
    from app.models.enterprise import QueueEstimateHistory

    eff_days = max(1, min(days, 365))
    cache_ns = f"{NS_QUEUE}:{canteen_id}"
    cache_key = f"accuracy:{eff_days}"
    hit, cached = cache_manager.get_json(cache_ns, cache_key, l1_ttl=5.0)
    if hit and isinstance(cached, dict):
        return cached

    canteen = db.get(Canteen, canteen_id)
    if not canteen or not canteen.is_active:
        raise HTTPException(status_code=404, detail="Canteen not found")
    since = datetime.now(timezone.utc) - timedelta(days=eff_days)
    rows = db.scalars(
        select(QueueEstimateHistory)
        .join(Order, Order.id == QueueEstimateHistory.order_id)
        .where(
            QueueEstimateHistory.canteen_id == canteen_id,
            QueueEstimateHistory.estimated_at >= since,
            QueueEstimateHistory.actual_wait_minutes.is_not(None),
            Order.status.in_(("READY", "COMPLETED")),
        )
        .order_by(QueueEstimateHistory.estimated_at.desc())
        .limit(1000)
    ).all()
    if not rows:
        out = {
            "canteen_id": str(canteen_id),
            "canteen_name": canteen.name,
            "lookback_days": days,
            "sample_count": 0,
            "data_classification": "calculated",
            "status": "insufficient_data",
            "message": "Insufficient historical data to evaluate queue prediction accuracy.",
            "mae_minutes": None,
            "median_error_minutes": None,
            "within_5_min_percent": None,
            "average_estimated_minutes": None,
            "average_actual_minutes": None,
            "recent_samples": [],
        }
        cache_manager.set_json(cache_ns, cache_key, out, ttl_seconds=60, l1_ttl=5.0)
        return out

    errors = sorted(float(r.absolute_error_minutes or 0.0) for r in rows)
    n = len(errors)
    mae = round(sum(errors) / n, 2)
    median = round(errors[n // 2] if n % 2 == 1 else (errors[n // 2 - 1] + errors[n // 2]) / 2.0, 2)
    within_5 = round((sum(1 for e in errors if e <= 5.0) / n) * 100.0, 1)
    avg_est = round(sum(float(r.estimated_wait_minutes) for r in rows) / n, 2)
    avg_act = round(sum(float(r.actual_wait_minutes or 0.0) for r in rows) / n, 2)
    out = {
        "canteen_id": str(canteen_id),
        "canteen_name": canteen.name,
        "lookback_days": days,
        "sample_count": n,
        "data_classification": "calculated",
        "status": "ok",
        "message": None,
        "mae_minutes": mae,
        "median_error_minutes": median,
        "within_5_min_percent": within_5,
        "average_estimated_minutes": avg_est,
        "average_actual_minutes": avg_act,
        "recent_samples": [
            {
                "order_id": str(r.order_id),
                "estimated_wait_minutes": r.estimated_wait_minutes,
                "actual_wait_minutes": float(r.actual_wait_minutes),
                "absolute_error_minutes": float(r.absolute_error_minutes),
                "queue_position": r.queue_position_at_creation,
                "estimated_at": r.estimated_at.isoformat() if r.estimated_at else None,
                "ready_at": r.actual_ready_at.isoformat() if r.actual_ready_at else None,
            }
            for r in rows[:25]
        ],
    }
    cache_manager.set_json(cache_ns, cache_key, out, ttl_seconds=60, l1_ttl=5.0)
    return out


def update_queue_controls(db: Session, canteen_id: UUID, updates: dict, actor_user_id: UUID) -> dict:
    canteen = db.get(Canteen, canteen_id)
    if not canteen or not canteen.is_active:
        raise HTTPException(status_code=404, detail="Canteen not found")
    allowed = {
        "ordering_paused",
        "pause_reason",
        "max_concurrent_orders",
        "orders_per_slot_capacity",
        "default_prep_time_minutes",
        "peak_hour_buffer_minutes",
        "crowd_moderate_threshold",
        "crowd_high_threshold",
        "crowd_very_high_threshold",
        "auto_throttle_enabled",
    }
    for k, v in updates.items():
        if k in allowed and v is not None:
            setattr(canteen, k, v)
    record_audit_log(
        db,
        action="queue.controls_updated",
        entity_type="canteen",
        entity_id=str(canteen_id),
        actor_user_id=actor_user_id,
        details={k: v for k, v in updates.items() if k in allowed and v is not None},
    )
    db.commit()
    invalidate_board_and_queue(canteen_id)
    return get_live_queue_dashboard(db, canteen_id)


def upsert_pickup_slot(
    db: Session,
    *,
    canteen_id: UUID,
    slot_date: date,
    start_time: time,
    end_time: time,
    capacity: int,
    is_active: bool = True,
) -> PickupSlot:
    if end_time <= start_time:
        raise HTTPException(status_code=400, detail="Pickup slot end_time must be after start_time")
    if is_active and slot_date < today_college():
        raise HTTPException(status_code=400, detail="Cannot create or activate a pickup slot in the past")
    slot = db.scalar(
        select(PickupSlot).where(
            PickupSlot.canteen_id == canteen_id,
            PickupSlot.slot_date == slot_date,
            PickupSlot.start_time == start_time,
        )
    )
    if slot:
        slot.end_time = end_time
        slot.capacity = capacity
        slot.is_active = is_active
    else:
        slot = PickupSlot(
            canteen_id=canteen_id,
            slot_date=slot_date,
            start_time=start_time,
            end_time=end_time,
            capacity=capacity,
            is_active=is_active,
        )
        db.add(slot)
    db.commit()
    db.refresh(slot)
    invalidate_board_and_queue(canteen_id)
    safe_redis(lambda r: r.set(f"cb:slot:{slot.id}:reserved", slot.reserved_count, ex=86400))
    return slot
