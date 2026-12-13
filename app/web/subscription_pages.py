"""Pages for listing, adding, editing and deleting subscriptions."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.core.billing import CYCLES, monthly_cost
from app.core.categories import STANDARD_NAMES
from app.db import get_db
from app.deps import category_lookup, get_today, require_web_user
from app.models import Subscription, User
from app.services.category_lookup import Lookup
from app.security import read_form
from app.services import notifications
from app.services import subscriptions as service
from app.web.templating import flash, render

router = APIRouter(prefix="/subscriptions", include_in_schema=False)

# ?sort=... options for the list page: label and how to sort
SORTS = {
    "name": ("Name", lambda row: row["sub"].name_key),
    "cost": ("Monthly cost", lambda row: -row["monthly"]),
    "next": ("Next payment", lambda row: (row["next"], row["sub"].name_key)),
    "category": ("Category", lambda row: (row["sub"].category.lower(), row["sub"].name_key)),
}


def _owned_or_404(db: Session, user: User, subscription_id: int) -> Subscription:
    sub = service.get_subscription(db, user, subscription_id)
    if sub is None:
        raise HTTPException(status_code=404, detail="Subscription not found.")
    return sub


def _category_options(db: Session, user: User) -> list[str]:
    """Standard categories plus any custom ones this user already uses."""
    custom = sorted({s.category for s in service.list_subscriptions(db, user)} - set(STANDARD_NAMES))
    return list(STANDARD_NAMES) + custom


def _form_page(request, db, user, *, values, errors, sub=None, status_code=200):
    return render(request, "subscription_form.html", {
        "values": values, "errors": errors, "sub": sub, "cycles": CYCLES,
        "category_options": _category_options(db, user),
    }, user=user, status_code=status_code)


@router.get("", response_class=HTMLResponse)
def list_page(request: Request, sort: str = "name", q: str = "",
              user: User = Depends(require_web_user), db: Session = Depends(get_db),
              today: date = Depends(get_today)):
    notifications.refresh(db, user, today)       # changes to subscriptions update the reminders
    rows = []
    for sub in service.list_subscriptions(db, user):
        if q and q.lower() not in sub.name.lower() and q.lower() not in sub.category.lower():
            continue
        rows.append({
            "sub": sub,
            "monthly": monthly_cost(sub.cost, sub.billing_cycle),
            "next": service.effective_next_payment(sub, today),
            "trial_days": (sub.trial_ends - today).days if sub.on_trial(today) else None,
        })
    sort = sort if sort in SORTS else "name"
    rows.sort(key=SORTS[sort][1])
    # Free trials get their own section at the top, the one ending soonest first
    trials = sorted((row for row in rows if row["trial_days"] is not None), key=lambda row: row["trial_days"])
    return render(request, "subscriptions_list.html",
                  {"rows": rows, "trials": trials, "sort": sort, "sorts": SORTS, "q": q, "today": today}, user=user)


@router.get("/new", response_class=HTMLResponse)
def new_page(request: Request, user: User = Depends(require_web_user), db: Session = Depends(get_db),
             today: date = Depends(get_today)):
    values = {"name": "", "cost": "", "billing_cycle": "monthly", "category": "",
              "next_payment": today.isoformat(), "trial": "", "notes": ""}
    return _form_page(request, db, user, values=values, errors={})


@router.post("/new", response_class=HTMLResponse)
async def create(request: Request, user: User = Depends(require_web_user), db: Session = Depends(get_db),
                 lookup: Lookup | None = Depends(category_lookup)):
    form = await read_form(request)
    form["trial"] = form.get("trial", "")        # an unticked checkbox is not sent at all
    clean, errors = service.validate_fields(form)
    if not errors:
        try:
            # In a worker thread: an empty category may mean a short wait for an online lookup
            sub = await run_in_threadpool(service.create_subscription, db, user, clean, lookup=lookup)
        except service.DuplicateNameError as error:
            errors["name"] = str(error)
        else:
            flash(request, f"{sub.name} was added ({sub.category}).")
            return RedirectResponse("/subscriptions", status_code=303)
    return _form_page(request, db, user, values=form, errors=errors, status_code=400)


@router.get("/{subscription_id}/edit", response_class=HTMLResponse)
def edit_page(subscription_id: int, request: Request, user: User = Depends(require_web_user),
              db: Session = Depends(get_db), today: date = Depends(get_today)):
    sub = _owned_or_404(db, user, subscription_id)
    # Show the next payment that is still to come (a stored date in the past has been paid)
    next_payment = service.effective_next_payment(sub, today)
    values = {"name": sub.name, "cost": f"{sub.cost:.2f}", "billing_cycle": sub.billing_cycle,
              "category": sub.category, "next_payment": next_payment.isoformat(),
              "trial": "1" if sub.on_trial(today) else "", "notes": sub.notes or ""}
    return _form_page(request, db, user, values=values, errors={}, sub=sub)


@router.post("/{subscription_id}/edit", response_class=HTMLResponse)
async def update(subscription_id: int, request: Request, user: User = Depends(require_web_user),
                 db: Session = Depends(get_db)):
    sub = _owned_or_404(db, user, subscription_id)
    form = await read_form(request)
    form["trial"] = form.get("trial", "")        # an unticked checkbox is not sent at all
    clean, errors = service.validate_fields(form)
    if not errors:
        try:
            service.update_subscription(db, user, sub, clean)
        except service.DuplicateNameError as error:
            errors["name"] = str(error)
        else:
            flash(request, f"{sub.name} was updated.")
            return RedirectResponse("/subscriptions", status_code=303)
    return _form_page(request, db, user, values=form, errors=errors, sub=sub, status_code=400)


@router.post("/{subscription_id}/delete")
async def delete(subscription_id: int, request: Request, user: User = Depends(require_web_user),
                 db: Session = Depends(get_db)):
    sub = _owned_or_404(db, user, subscription_id)
    await read_form(request)
    name = sub.name
    service.delete_subscription(db, sub)
    flash(request, f"{name} was deleted.")
    return RedirectResponse("/subscriptions", status_code=303)


@router.post("/load-samples")
async def load_samples(request: Request, user: User = Depends(require_web_user), db: Session = Depends(get_db)):
    await read_form(request)
    added = service.add_sample_subscriptions(db, user)
    flash(request, f"Added {added} sample subscription(s)." if added else "You already have all the samples.")
    return RedirectResponse("/", status_code=303)
