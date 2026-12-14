"""
Subscription endpoints (all require sign-in).

REST style: one URL per resource, and the HTTP method says what to do:
    GET    /api/subscriptions        list
    POST   /api/subscriptions        create
    GET    /api/subscriptions/{id}   read one
    PATCH  /api/subscriptions/{id}   change some fields
    DELETE /api/subscriptions/{id}   remove
"""

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.api.schemas import PaymentOut, SubscriptionCreate, SubscriptionOut, SubscriptionUpdate, SummaryOut
from app.core import analytics
from app.core.service_links import cancel_link
from app.db import get_db
from app.deps import category_lookup, get_today, require_api_user
from app.models import Subscription, User
from app.services import subscriptions as service
from app.services.category_lookup import Lookup

router = APIRouter(prefix="/api", tags=["subscriptions"])


def _validation_error(errors: dict) -> HTTPException:
    return HTTPException(status_code=422, detail={"errors": errors})


def _get_owned(db: Session, user: User, subscription_id: int) -> Subscription:
    sub = service.get_subscription(db, user, subscription_id)
    if sub is None:
        raise HTTPException(status_code=404, detail="Subscription not found.")
    return sub


@router.get("/subscriptions", response_model=list[SubscriptionOut])
def list_subscriptions(user: User = Depends(require_api_user), db: Session = Depends(get_db)):
    """All of your subscriptions, sorted by name."""
    return [SubscriptionOut.from_model(s) for s in service.list_subscriptions(db, user)]


@router.post("/subscriptions", status_code=status.HTTP_201_CREATED, response_model=SubscriptionOut)
def create_subscription(body: SubscriptionCreate, user: User = Depends(require_api_user),
                        db: Session = Depends(get_db), lookup: Lookup | None = Depends(category_lookup)):
    """Add a subscription. Leave category empty to detect it from the name
    (your earlier choice, a well-known service, or a short online lookup)."""
    clean, errors = service.validate_fields(body.model_dump())
    if errors:
        raise _validation_error(errors)
    try:
        sub = service.create_subscription(db, user, clean, lookup=lookup)
    except service.DuplicateNameError as error:
        raise HTTPException(status_code=409, detail=str(error)) from None
    return SubscriptionOut.from_model(sub)


@router.get("/subscriptions/{subscription_id}", response_model=SubscriptionOut)
def read_subscription(subscription_id: int, user: User = Depends(require_api_user),
                      db: Session = Depends(get_db)):
    return SubscriptionOut.from_model(_get_owned(db, user, subscription_id))


@router.patch("/subscriptions/{subscription_id}", response_model=SubscriptionOut)
def update_subscription(subscription_id: int, body: SubscriptionUpdate,
                        user: User = Depends(require_api_user), db: Session = Depends(get_db)):
    """Change only the fields you send."""
    sub = _get_owned(db, user, subscription_id)
    clean, errors = service.validate_fields(body.model_dump(exclude_unset=True), partial=True)
    if errors:
        raise _validation_error(errors)
    try:
        service.update_subscription(db, user, sub, clean)
    except service.DuplicateNameError as error:
        raise HTTPException(status_code=409, detail=str(error)) from None
    return SubscriptionOut.from_model(sub)


@router.get("/subscriptions/{subscription_id}/cancel-link")
def subscription_cancel_link(subscription_id: int,
                             user: User = Depends(require_api_user),
                             db: Session = Depends(get_db)):
    """Expose the same cancellation destination as the web UI to native clients.

    This only returns a link; it does not cancel or delete the subscription.
    """
    sub = _get_owned(db, user, subscription_id)
    link = cancel_link(sub.name)
    return {"url": link.url, "official": link.official}


@router.delete("/subscriptions/{subscription_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_subscription(subscription_id: int, user: User = Depends(require_api_user),
                        db: Session = Depends(get_db)):
    service.delete_subscription(db, _get_owned(db, user, subscription_id))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/summary", response_model=SummaryOut)
def summary(days: int = Query(7, ge=0, le=366, description="How many days ahead to list payments"),
            user: User = Depends(require_api_user), db: Session = Depends(get_db),
            today: date = Depends(get_today)):
    """Totals, spending per category, and payments due in the next `days` days."""
    subs = service.list_subscriptions(db, user)
    return SummaryOut(
        count=len(subs),
        total_monthly=analytics.total_monthly(subs),
        total_annual=analytics.total_annual(subs),
        by_category=analytics.spending_by_category(subs),
        upcoming=[
            PaymentOut(date=p.date, subscription_id=p.subscription.id, name=p.subscription.name, amount=p.amount)
            for p in analytics.upcoming_payments(subs, today, days)
        ],
    )
