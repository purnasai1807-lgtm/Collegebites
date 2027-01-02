from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.api.pickup.routes import get_public_pickup_board
from app.schemas.operations import PublicPickupBoardResponse

from app.api.admin.routes import router as admin_router
from app.api.ai_assistant.routes import router as ai_assistant_router
from app.api.auth.routes import router as auth_router
from app.api.backups.routes import router as backups_router
from app.api.campus_intelligence.routes import router as campus_intelligence_router
from app.api.canteens.routes import router as canteens_router
from app.api.carts.routes import router as carts_router
from app.api.command_center.routes import router as command_center_router
from app.api.customers.routes import router as customers_router
from app.api.events.routes import router as events_router
from app.api.food_safety.routes import router as food_safety_router
from app.api.forecasting.routes import router as forecasting_router
from app.api.inventory.routes import router as inventory_router
from app.api.invoices.routes import router as invoices_router
from app.api.kiosk.routes import router as kiosk_router
from app.api.kitchen.routes import router as kitchen_router
from app.api.meal_plans.routes import router as meal_plans_router
from app.api.menus.routes import router as menus_router
from app.api.notifications.routes import router as notifications_router
from app.api.orders.routes import router as orders_router
from app.api.payments.routes import router as payments_router
from app.api.pickup.routes import router as pickup_router
from app.api.pos.routes import router as pos_router
from app.api.printing.routes import router as printing_router
from app.api.production.routes import router as production_router
from app.api.promotions.routes import router as promotions_router
from app.api.qr.routes import router as qr_router
from app.api.queue.routes import router as queue_router
from app.api.realtime.routes import router as realtime_router
from app.api.refunds.routes import router as refunds_router
from app.api.reordering.routes import router as reordering_router
from app.api.reports.routes import router as reports_router
from app.api.security.routes import router as security_router
from app.api.staff.routes import router as staff_router
from app.api.stock_protection.routes import router as stock_protection_router
from app.api.support.routes import router as support_router
from app.api.sync.routes import router as sync_router
from app.api.tokens.routes import router as tokens_router
from app.api.traceability.routes import router as traceability_router
from app.api.wallet.routes import router as wallet_router
from app.api.ws.routes import router as ws_router
from app.payments.routes.custom_qr_routes import custom_qr_router

api_router = APIRouter()
api_router.include_router(auth_router)
api_router.include_router(canteens_router)
api_router.include_router(admin_router)
api_router.include_router(menus_router)
api_router.include_router(customers_router)
api_router.include_router(qr_router)
api_router.include_router(carts_router)
api_router.include_router(orders_router)
api_router.include_router(payments_router)
api_router.include_router(stock_protection_router)
api_router.include_router(wallet_router)
api_router.include_router(refunds_router)
api_router.include_router(custom_qr_router)
api_router.include_router(tokens_router)
api_router.include_router(printing_router)
api_router.include_router(kitchen_router)
api_router.include_router(pickup_router)
api_router.include_router(pos_router)
api_router.include_router(queue_router)
api_router.include_router(inventory_router)
api_router.include_router(staff_router)
api_router.include_router(promotions_router)
api_router.include_router(notifications_router)
api_router.include_router(support_router)
api_router.include_router(reports_router)
api_router.include_router(security_router)
api_router.include_router(backups_router)
api_router.include_router(kiosk_router)
api_router.include_router(meal_plans_router)
api_router.include_router(events_router)
api_router.include_router(invoices_router)
api_router.include_router(realtime_router)
api_router.include_router(ws_router)
api_router.include_router(food_safety_router)
api_router.include_router(traceability_router)
api_router.include_router(production_router)
api_router.include_router(reordering_router)
api_router.include_router(forecasting_router)
api_router.include_router(ai_assistant_router)
api_router.include_router(campus_intelligence_router)
api_router.include_router(command_center_router)
api_router.include_router(sync_router)


@api_router.get("/board", response_model=PublicPickupBoardResponse, tags=["Pickup & Token Board"])
def get_public_board_alias(
    request: Request,
    response: Response,
    canteen_id: Optional[UUID] = Query(default=None),
    db: Session = Depends(get_db),
):
    """Canonical public PII-free pickup board alias matching the /board TV display route."""
    return get_public_pickup_board(request=request, response=response, canteen_id=canteen_id, db=db)
