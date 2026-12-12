import hashlib
import hmac
import re
from typing import Annotated
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Request

from .auth import customer, database
from .db import now, stamp, transaction
from .schemas import RazorpayConfirmation, TopUp

router = APIRouter(prefix="/api", tags=["Wallet and payments"])


def balance(db, user_id):
    return db.execute(
        "SELECT COALESCE(SUM(amount),0) AS balance FROM ledger WHERE user_id=?", (user_id,),
    ).fetchone()["balance"]


def move_money(db, user_id, kind, amount, reference, booking_id=None):
    if amount < 0 and balance(db, user_id) < -amount:
        raise HTTPException(409, "Wallet balance is too low. Add funds and try again.")
    db.execute(
        "INSERT INTO ledger(user_id,kind,amount,reference,booking_id,created_at) VALUES(?,?,?,?,?,?)",
        (user_id, kind, amount, reference, booking_id, stamp(now())),
    )


def gateway_call(settings, method, path, **kwargs):
    try:
        response = httpx.request(
            method, f"https://api.razorpay.com/v1/{path}", timeout=6,
            auth=(settings.razorpay_key, settings.razorpay_secret), **kwargs,
        )
        response.raise_for_status()
        return response.json()
    except (httpx.HTTPError, ValueError):
        raise HTTPException(502, "The test payment gateway could not respond. Try again shortly.") from None


def credit_topup(db, topup, payment=None):
    if topup["status"] == "paid":
        return
    if topup["provider"] == "razorpay":
        if not (
            payment and payment.get("order_id") == topup["provider_order"]
            and payment.get("amount") == topup["amount"] and payment.get("currency") == "INR"
            and payment.get("status") == "captured" and not payment.get("amount_refunded")
            and re.fullmatch(r"pay_[A-Za-z0-9]{6,32}", str(payment.get("id", "")))
        ):
            raise HTTPException(409, "The gateway has not confirmed a matching captured test payment.")
        if db.execute("SELECT 1 FROM topups WHERE provider_payment=?", (payment["id"],)).fetchone():
            raise HTTPException(409, "This payment is already recorded.")
    db.execute(
        "UPDATE topups SET status='paid',provider_payment=?,paid_at=? WHERE id=?",
        (payment["id"] if payment else None, stamp(now()), topup["id"]),
    )
    move_money(db, topup["user_id"], "topup", topup["amount"], f"topup:{topup['id']}")


def get_topup(db, key, user_id):
    row = db.execute("SELECT * FROM topups WHERE id=? AND user_id=?", (str(key), user_id)).fetchone()
    if not row:
        raise HTTPException(404, "Payment order not found.")
    return row


def topup_response(db, row, settings):
    return {
        "id": row["id"], "amount": row["amount"], "status": row["status"],
        "provider": row["provider"], "order": row["provider_order"],
        "key": settings.razorpay_key if row["provider"] == "razorpay" else None,
        "balance": balance(db, row["user_id"]),
    }


@router.get("/wallet")
def wallet(request: Request, user=Depends(customer), db=Depends(database)):
    return {
        "balance": balance(db, user["id"]),
        "mode": request.app.state.settings.gateway,
        "transactions": [dict(r) for r in db.execute(
            """SELECT id,kind,amount,booking_id,created_at FROM ledger
               WHERE user_id=? ORDER BY id DESC""", (user["id"],),
        )],
        "pending": [dict(r) for r in db.execute(
            """SELECT id,amount,created_at FROM topups WHERE user_id=? AND provider='razorpay'
               AND status='pending' ORDER BY created_at DESC""", (user["id"],),
        )],
    }


@router.post("/wallet/topups", status_code=201)
def top_up(form: TopUp, request: Request, key: Annotated[UUID, Header(alias="Idempotency-Key")],
           user=Depends(customer), db=Depends(database)):
    settings = request.app.state.settings
    if settings.gateway == "off":
        raise HTTPException(409, "Top-ups are disabled.")
    with transaction(db):
        existing = db.execute("SELECT * FROM topups WHERE id=?", (str(key),)).fetchone()
        if existing:
            if existing["user_id"] != user["id"] or existing["amount"] != form.amount:
                raise HTTPException(409, "Use a fresh payment request for this amount.")
            return topup_response(db, existing, settings)
        provider_order = None
        if settings.gateway == "razorpay":
            result = gateway_call(settings, "POST", "orders", json={
                "amount": form.amount, "currency": "INR", "receipt": key.hex,
            })
            provider_order = result.get("id")
            if not provider_order:
                raise HTTPException(502, "The gateway did not return a payment order.")
        db.execute(
            """INSERT INTO topups(id,user_id,amount,provider,provider_order,status,created_at)
               VALUES(?,?,?,?,?,'pending',?)""",
            (str(key), user["id"], form.amount, settings.gateway, provider_order, stamp(now())),
        )
        row = get_topup(db, key, user["id"])
        if settings.gateway == "demo":
            credit_topup(db, row)
        return topup_response(db, get_topup(db, key, user["id"]), settings)


def verify_signature(secret, data, received):
    digest = hmac.new(secret.encode(), data, hashlib.sha256).hexdigest()
    return received.isascii() and hmac.compare_digest(digest, received)


@router.post("/wallet/topups/{key}/confirm")
def confirm_topup(key: UUID, form: RazorpayConfirmation, request: Request, user=Depends(customer),
                  db=Depends(database)):
    settings = request.app.state.settings
    row = get_topup(db, key, user["id"])
    order = row["provider_order"]
    data = f"{order}|{form.razorpay_payment_id}".encode()
    if not (
        settings.gateway == "razorpay" and order == form.razorpay_order_id
        and verify_signature(settings.razorpay_secret, data, form.razorpay_signature)
    ):
        raise HTTPException(400, "Invalid payment confirmation.")
    payment = gateway_call(settings, "GET", f"payments/{form.razorpay_payment_id}") if row["status"] == "pending" else None
    with transaction(db):
        credit_topup(db, get_topup(db, key, user["id"]), payment)
        return topup_response(db, get_topup(db, key, user["id"]), settings)


@router.post("/wallet/topups/{key}/recheck")
def recheck_topup(key: UUID, request: Request, user=Depends(customer), db=Depends(database)):
    settings = request.app.state.settings
    row = get_topup(db, key, user["id"])
    if settings.gateway != "razorpay" or row["provider"] != "razorpay":
        raise HTTPException(409, "This order does not use the test gateway.")
    if row["status"] == "paid":
        return topup_response(db, row, settings)
    result = gateway_call(settings, "GET", f"orders/{row['provider_order']}/payments")
    payment = next((p for p in result.get("items", []) if p.get("status") == "captured"), None)
    if payment:
        with transaction(db):
            credit_topup(db, get_topup(db, key, user["id"]), payment)
    return topup_response(db, get_topup(db, key, user["id"]), settings)


@router.post("/payments/razorpay/webhook")
async def payment_webhook(request: Request, signature: Annotated[str, Header(alias="X-Razorpay-Signature")] = ""):
    settings = request.app.state.settings
    if settings.gateway != "razorpay" or not settings.webhook_secret:
        raise HTTPException(404, "Payment webhook is disabled.")
    body = await request.body()
    if not verify_signature(settings.webhook_secret, body, signature):
        raise HTTPException(400, "Invalid webhook signature.")
    try:
        event = await request.json()
        if event.get("event") != "payment.captured":
            return {"received": True}
        payment = event["payload"]["payment"]["entity"]
        order = payment["order_id"]
    except (ValueError, AttributeError, KeyError, TypeError):
        raise HTTPException(400, "Invalid payment event.") from None
    from starlette.concurrency import run_in_threadpool

    await run_in_threadpool(credit_webhook, settings, order, payment)
    return {"received": True}


def credit_webhook(settings, order, payment):
    from contextlib import closing
    from .db import connect

    with closing(connect(settings.database)) as db, transaction(db):
        row = db.execute("SELECT * FROM topups WHERE provider='razorpay' AND provider_order=?", (order,)).fetchone()
        if row:
            credit_topup(db, row, payment)
