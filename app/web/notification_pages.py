"""The notifications page: reminders about upcoming payments (the bell in the top bar)."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import get_today, require_web_user
from app.models import User
from app.services import notifications as service
from app.web.templating import render

router = APIRouter(include_in_schema=False)


@router.get("/notifications", response_class=HTMLResponse)
def notifications_page(request: Request, user: User = Depends(require_web_user),
                       db: Session = Depends(get_db), today: date = Depends(get_today)):
    service.refresh(db, user, today)
    items = [{"n": n, "days_left": (n.due_date - today).days, "when": service.when((n.due_date - today).days),
              "new": n.unread} for n in service.list_recent(db, user, today)]
    # Seeing the list counts as reading it: mark everything read, but this page
    # still shows which ones were new
    service.mark_read(db, user)
    return render(request, "notifications.html", {"items": items, "today": today}, user=user)
