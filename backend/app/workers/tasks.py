from app.core.database import SessionLocal
from app.integrations.email_provider import send_email
from app.integrations.sms_provider import send_sms_or_whatsapp
from app.services.maintenance_service import (
    cleanup_expired_auth_artifacts,
    run_scheduled_maintenance,
    scan_inventory_alerts,
)
from app.workers.celery_app import celery_app


@celery_app.task(bind=True, max_retries=3, default_retry_delay=15)
def dispatch_notification_task(self, channel: str, target: str, subject: str, body: str) -> dict:
    try:
        if channel == "email":
            from app.core.config import settings

            if settings.EMAIL_OTP_ONLY:
                return {"ok": False, "status": "email_otp_only_mode"}
            ok, status = send_email(target, subject, body)
        elif channel in ("sms", "whatsapp"):
            ok, status = send_sms_or_whatsapp(target, body, channel=channel)
        else:
            ok, status = True, "in_app"
        return {"ok": ok, "status": status}
    except Exception as exc:
        raise self.retry(exc=exc)


@celery_app.task
def cleanup_expired_auth_artifacts_task() -> dict:
    """Remove expired password reset tokens, refresh tokens, sessions, and stale unpaid slot reservations."""
    with SessionLocal() as db:
        return cleanup_expired_auth_artifacts(db)


@celery_app.task
def scan_inventory_alerts_task() -> dict:
    """Create unread in-app low-stock & expiry alerts for inventory/canteen managers without spamming duplicates."""
    with SessionLocal() as db:
        return scan_inventory_alerts(db)


@celery_app.task
def notify_overdue_cleaning_tasks_task() -> dict:
    """Emit overdue food safety cleaning reminders for all active canteens."""
    from sqlalchemy import select
    from app.models.college import Canteen
    from app.services import food_safety_service

    total = 0
    with SessionLocal() as db:
        for canteen in db.scalars(select(Canteen).where(Canteen.is_active.is_(True))).all():
            res = food_safety_service.notify_overdue_cleaning_tasks(db, canteen.id)
            total += int(res.get("notified_overdue_tasks", 0))
    return {"notified_overdue_tasks": total}


@celery_app.task
def scheduled_backup_and_reconcile_task() -> dict:
    """Run automated financial reconciliation and encrypted database backup when due."""
    with SessionLocal() as db:
        return run_scheduled_maintenance(db, trigger="celery_schedule")


@celery_app.task
def daily_closing_report_task() -> dict:
    """Generate the authoritative end-of-day closing summary and refresh menu popularity scores."""
    from sqlalchemy import select
    from app.models.college import Canteen
    from app.services import command_center_service, menu_service

    with SessionLocal() as db:
        closing = command_center_service.ensure_daily_closing_report_if_due(db, force=True)
        updated = 0
        for canteen in db.scalars(select(Canteen).where(Canteen.is_active.is_(True))).all():
            res = menu_service.recalculate_item_popularity_scores(db, canteen.id)
            updated += int(res.get("updated_items", 0))
        return {"closing": closing, "popularity_items_updated": updated}
