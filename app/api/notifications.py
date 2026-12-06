"""
Notification endpoints: reminders about upcoming payments, and reminder settings.

Reminders are made automatically (every hour while the server runs, and whenever
you look at them); these endpoints read them and change the settings.
"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.api.schemas import MarkReadIn, NotificationListOut, NotificationOut, ReminderSettings
from app.db import get_db
from app.deps import get_today, require_api_user
from app.models import Notification, User
from app.services import notifications as service
from app.services.mailer import MailError

router = APIRouter(prefix="/api/notifications", tags=["notifications"])


def notification_out(n: Notification, today: date) -> NotificationOut:
    return NotificationOut(id=n.id, kind=n.kind, subscription_id=n.subscription_id, name=n.subscription.name,
                           due_date=n.due_date, days_left=(n.due_date - today).days, amount=n.amount,
                           unread=n.unread, emailed=n.emailed_at is not None)


def settings_out(user: User) -> ReminderSettings:
    return ReminderSettings(email=user.email, remind_email=user.remind_email, remind_days=user.remind_days,
                            remind_big=user.remind_big)


@router.get("", response_model=NotificationListOut)
def list_notifications(user: User = Depends(require_api_user), db: Session = Depends(get_db),
                       today: date = Depends(get_today)):
    """Your reminders, newest first (up to 50). Looking does not mark them read."""
    service.refresh(db, user, today)
    return NotificationListOut(unread=service.unread_count(db, user),
                               notifications=[notification_out(n, today) for n in service.list_recent(db, user, today)])


@router.post("/read")
def mark_read(body: MarkReadIn, user: User = Depends(require_api_user), db: Session = Depends(get_db)):
    """Mark some (ids) or all of your reminders as read."""
    return {"marked": service.mark_read(db, user, body.ids), "unread": service.unread_count(db, user)}


@router.get("/settings", response_model=ReminderSettings)
def get_settings(user: User = Depends(require_api_user)):
    return settings_out(user)


@router.put("/settings", response_model=ReminderSettings)
def put_settings(body: ReminderSettings, user: User = Depends(require_api_user), db: Session = Depends(get_db),
                 today: date = Depends(get_today)):
    errors = service.update_settings(db, user, email=body.email, remind_email=body.remind_email,
                                     remind_days=body.remind_days, remind_big=body.remind_big)
    if errors:
        raise HTTPException(status_code=422, detail=errors)
    service.refresh(db, user, today)
    return settings_out(user)


@router.post("/test-email")
def test_email(request: Request, user: User = Depends(require_api_user)):
    """Send a test email to your saved address."""
    try:
        service.send_test_email(user, request.app.state.mailer, request.app.state.settings.base_url)
    except MailError as error:
        raise HTTPException(status_code=400, detail=str(error)) from None
    return {"sent_to": user.email, "how": request.app.state.mailer.description}
