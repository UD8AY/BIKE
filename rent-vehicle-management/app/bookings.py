import io
import secrets
from datetime import datetime, timedelta

import qrcode
from fastapi import APIRouter, Depends, HTTPException, Response

from .auth import customer, database, staff
from .db import now, stamp, transaction
from .fleet import available_slot, one_vehicle, price, quote_vehicle, time_window
from .payments import move_money
from .schemas import BookingInput, Extension, PenaltyInput, Pickup, PickupConfirmation

router = APIRouter(prefix="/api", tags=["Bookings and penalties"])
BOOKING_SELECT = """SELECT b.*,v.name AS vehicle,v.photo,v.owner_id,u.name AS customer,
                           COALESCE(b.pickup_location,v.location) AS location,
                           COALESCE(b.pickup_map_query,b.pickup_location,v.map_query,v.location) AS map_query,
                           shop.name AS shop
                    FROM bookings b JOIN vehicles v ON v.id=b.vehicle_id
                    JOIN users u ON u.id=b.customer_id JOIN users shop ON shop.id=v.owner_id"""
PENALTY_SELECT = """SELECT p.*,b.customer_id,v.owner_id,v.name AS vehicle,u.name AS customer
                    FROM penalties p JOIN bookings b ON b.id=p.booking_id
                    JOIN vehicles v ON v.id=b.vehicle_id JOIN users u ON u.id=b.customer_id"""


def booking(db, booking_id, user):
    row = db.execute(f"{BOOKING_SELECT} WHERE b.id=?", (booking_id,)).fetchone()
    if not row or (user["role"] == "customer" and user["id"] != row["customer_id"]) or (
        user["role"] == "shopkeeper" and user["id"] != row["owner_id"]
    ):
        raise HTTPException(404, "Booking not found.")
    return row


def penalty(db, penalty_id, user):
    row = db.execute(f"{PENALTY_SELECT} WHERE p.id=?", (penalty_id,)).fetchone()
    if not row or (user["role"] == "customer" and user["id"] != row["customer_id"]) or (
        user["role"] == "shopkeeper" and user["id"] != row["owner_id"]
    ):
        raise HTTPException(404, "Penalty not found.")
    return row


def booking_data(row, user):
    result = dict(row)
    result.pop("pickup_location")
    result.pop("pickup_map_query")
    if user["role"] != "customer" or row["status"] != "confirmed" or row["end_at"] <= stamp(now()):
        result.pop("pickup_code")
    return result


def list_bookings(db, user):
    where, args = {
        "customer": (" WHERE b.customer_id=?", (user["id"],)),
        "shopkeeper": (" WHERE v.owner_id=?", (user["id"],)),
        "admin": ("", ()),
    }[user["role"]]
    return [booking_data(r, user) for r in db.execute(f"{BOOKING_SELECT}{where} ORDER BY b.id DESC", args)]


def list_penalties(db, user):
    where, args = {
        "customer": (" WHERE b.customer_id=?", (user["id"],)),
        "shopkeeper": (" WHERE v.owner_id=?", (user["id"],)),
        "admin": ("", ()),
    }[user["role"]]
    return [dict(r) for r in db.execute(f"{PENALTY_SELECT}{where} ORDER BY p.id DESC", args)]


@router.get("/bookings")
def my_bookings(user=Depends(customer), db=Depends(database)):
    return list_bookings(db, user)


@router.get("/staff/bookings")
def staff_bookings(user=Depends(staff), db=Depends(database)):
    return list_bookings(db, user)


@router.post("/bookings", status_code=201)
def reserve(form: BookingInput, user=Depends(customer), db=Depends(database)):
    user_id = user["id"]
    with transaction(db):
        if not db.execute(
            "SELECT 1 FROM verifications WHERE user_id=? AND status='approved'", (user_id,),
        ).fetchone():
            raise HTTPException(403, "Complete licence and face verification before booking.")
        vehicle = one_vehicle(db, form.vehicle_id)
        start, end, total = quote_vehicle(db, vehicle, form.start_at, form.end_at)
        deposit = vehicle["deposit"]
        if ((form.expected_rate is not None and vehicle["rate"] != form.expected_rate)
                or (form.expected_deposit is not None and deposit != form.expected_deposit)):
            raise HTTPException(409, "The price changed. Review the updated quote before booking.")
        booking_id = db.execute(
            """INSERT INTO bookings(customer_id,vehicle_id,start_at,end_at,rate,total,deposit,pickup_location,
                                    pickup_map_query,status,pickup_code,created_at)
               VALUES(?,?,?,?,?,?,?,?,?,'confirmed',?,?)""",
            (user_id, vehicle["id"], start, end, vehicle["rate"], total, deposit, vehicle["location"],
             vehicle["map_query"], secrets.token_urlsafe(24), stamp(now())),
        ).lastrowid
        move_money(db, user_id, "rental", -total, f"rental:{booking_id}", booking_id)
        if deposit:
            move_money(db, user_id, "deposit_hold", -deposit, f"deposit-hold:{booking_id}", booking_id)
        return booking_data(booking(db, booking_id, user), user)


def release_deposit(db, row):
    if row["deposit"]:
        move_money(db, row["customer_id"], "deposit_release", row["deposit"],
                   f"deposit-release:{row['id']}", row["id"])


def refund_booking(db, booking_id, user):
    with transaction(db):
        row = booking(db, booking_id, user)
        if row["status"] == "cancelled":
            return booking_data(row, user)
        if row["status"] != "confirmed":
            raise HTTPException(409, "Only an uncollected booking can be cancelled.")
        if user["role"] == "customer" and row["start_at"] <= stamp(now()):
            raise HTTPException(409, "Cancellations are available before scheduled pickup.")
        move_money(db, row["customer_id"], "refund", row["total"], f"refund:{booking_id}", booking_id)
        release_deposit(db, row)
        db.execute("DELETE FROM pickup_challenges WHERE booking_id=?", (booking_id,))
        db.execute("UPDATE bookings SET status='cancelled' WHERE id=?", (booking_id,))
        return booking_data(booking(db, booking_id, user), user)


@router.post("/bookings/{booking_id}/cancel")
def cancel(booking_id: int, user=Depends(customer), db=Depends(database)):
    return refund_booking(db, booking_id, user)


@router.post("/staff/bookings/{booking_id}/cancel")
def staff_cancel(booking_id: int, user=Depends(staff), db=Depends(database)):
    return refund_booking(db, booking_id, user)


@router.post("/bookings/{booking_id}/extend")
def extend(booking_id: int, form: Extension, user=Depends(customer), db=Depends(database)):
    with transaction(db):
        row = booking(db, booking_id, user)
        if row["status"] != "active":
            raise HTTPException(409, "Only an active rental can be extended.")
        start = datetime.fromisoformat(row["start_at"])
        _, end = time_window(start, form.end_at, future=False)
        if end == row["end_at"]:
            return booking_data(row, user)
        if end < row["end_at"] or end <= stamp(now()):
            raise HTTPException(422, "Choose a return time later than both the current time and booked return.")
        if not available_slot(db, row["vehicle_id"], row["end_at"], end, exclude=booking_id):
            raise HTTPException(409, "This vehicle has another booking during the extension.")
        total = price(row["rate"], start, form.end_at)
        if total > row["total"]:
            move_money(db, user["id"], "extension", row["total"] - total,
                       f"extension:{booking_id}:{end}", booking_id)
        db.execute("UPDATE bookings SET end_at=?,total=? WHERE id=?", (end, total, booking_id))
        return booking_data(booking(db, booking_id, user), user)


@router.get("/bookings/{booking_id}/pickup-qr", response_class=Response, responses={200: {"content": {"image/png": {}}}})
def pickup_qr(booking_id: int, user=Depends(customer), db=Depends(database)):
    row = booking(db, booking_id, user)
    if row["status"] != "confirmed" or row["end_at"] <= stamp(now()):
        raise HTTPException(409, "The pickup QR is unavailable for this booking.")
    output = io.BytesIO()
    qrcode.make(f"MotoLane:{row['pickup_code']}").save(output, format="PNG")
    return Response(output.getvalue(), media_type="image/png", headers={"Cache-Control": "no-store"})


def require_pickup_window(db, row, current):
    if row["status"] != "confirmed" or not row["start_at"] <= current < row["end_at"]:
        raise HTTPException(409, "Pickup is only available during the booked slot for an uncollected ride.")
    if db.execute(
        "SELECT 1 FROM bookings WHERE vehicle_id=? AND status='active'", (row["vehicle_id"],),
    ).fetchone():
        raise HTTPException(409, "Check in the previous rental before handing over this vehicle.")


def pickup_challenge(db, booking_id):
    return db.execute("SELECT * FROM pickup_challenges WHERE booking_id=?", (booking_id,)).fetchone()


@router.post("/staff/pickup")
def start_pickup(form: Pickup, user=Depends(staff), db=Depends(database)):
    code = form.code.removeprefix("MotoLane:")
    with transaction(db):
        match = db.execute("SELECT id FROM bookings WHERE pickup_code=?", (code,)).fetchone()
        if not match:
            raise HTTPException(404, "Pickup code not found.")
        row = booking(db, match["id"], user)
        current = now()
        current_stamp = stamp(current)
        require_pickup_window(db, row, current_stamp)
        challenge = pickup_challenge(db, row["id"])
        if challenge and challenge["expires_at"] > current_stamp:
            if not challenge["attempts_left"]:
                raise HTTPException(429, "Too many attempts. Rescan after the current OTP expires.")
            expiry = challenge["expires_at"]
        else:
            expiry = min(stamp(current + timedelta(minutes=5)), row["end_at"])
            db.execute(
                """INSERT INTO pickup_challenges(booking_id,otp,expires_at) VALUES(?,?,?)
                   ON CONFLICT(booking_id) DO UPDATE SET otp=excluded.otp,expires_at=excluded.expires_at,
                                                        attempts_left=5""",
                (row["id"], f"{secrets.randbelow(1_000_000):06d}", expiry),
            )
        return {"booking_id": row["id"], "vehicle": row["vehicle"], "expires_at": expiry}


@router.get("/bookings/{booking_id}/pickup-otp")
def rider_pickup_otp(booking_id: int, user=Depends(customer), db=Depends(database)):
    row = booking(db, booking_id, user)
    challenge = pickup_challenge(db, booking_id)
    if row["status"] != "confirmed" or row["end_at"] <= stamp(now()):
        return {"status": "unavailable"}
    if not challenge:
        return {"status": "waiting"}
    if challenge["expires_at"] <= stamp(now()) or not challenge["attempts_left"]:
        return {"status": "expired", "expires_at": challenge["expires_at"]}
    return {"status": "ready", "otp": challenge["otp"], "expires_at": challenge["expires_at"]}


@router.post("/staff/bookings/{booking_id}/pickup/confirm")
def confirm_pickup(booking_id: int, form: PickupConfirmation, user=Depends(staff), db=Depends(database)):
    with transaction(db):
        row = booking(db, booking_id, user)
        current = stamp(now())
        require_pickup_window(db, row, current)
        challenge = pickup_challenge(db, booking_id)
        if not challenge or challenge["expires_at"] <= current:
            raise HTTPException(409, "Scan the pickup QR to issue a fresh OTP.")
        remaining = challenge["attempts_left"]
        if not remaining:
            raise HTTPException(429, "Too many attempts. Rescan after the current OTP expires.")
        if secrets.compare_digest(form.otp, challenge["otp"]):
            db.execute("UPDATE bookings SET status='active',picked_up_at=? WHERE id=?", (current, booking_id))
            db.execute("DELETE FROM pickup_challenges WHERE booking_id=?", (booking_id,))
            return booking_data(booking(db, booking_id, user), user)
        db.execute("UPDATE pickup_challenges SET attempts_left=attempts_left-1 WHERE booking_id=?", (booking_id,))
    # Persist an incorrect attempt before sending the error response.
    if remaining == 1:
        raise HTTPException(429, "Too many attempts. Rescan after the current OTP expires.")
    raise HTTPException(422, f"Incorrect OTP. Attempts remaining: {remaining - 1}.")


def add_penalty(db, booking_id, amount, reason):
    return db.execute(
        "INSERT INTO penalties(booking_id,amount,reason,created_at) VALUES(?,?,?,?)",
        (booking_id, amount, reason, stamp(now())),
    ).lastrowid


@router.post("/staff/bookings/{booking_id}/return")
def return_vehicle(booking_id: int, user=Depends(staff), db=Depends(database)):
    with transaction(db):
        row = booking(db, booking_id, user)
        if row["status"] == "completed":
            return booking_data(row, user)
        if row["status"] != "active":
            raise HTTPException(409, "Pick up the vehicle before recording a return.")
        current = now()
        end = datetime.fromisoformat(row["end_at"])
        if current > end:
            add_penalty(db, booking_id, price(row["rate"], end, current), "Late return")
        release_deposit(db, row)
        db.execute("UPDATE bookings SET status='completed',returned_at=? WHERE id=?",
                   (stamp(current), booking_id))
        return booking_data(booking(db, booking_id, user), user)


@router.get("/penalties")
def my_penalties(user=Depends(customer), db=Depends(database)):
    return list_penalties(db, user)


@router.get("/staff/penalties")
def staff_penalties(user=Depends(staff), db=Depends(database)):
    return list_penalties(db, user)


@router.post("/staff/bookings/{booking_id}/penalties", status_code=201)
def manual_penalty(booking_id: int, form: PenaltyInput, user=Depends(staff), db=Depends(database)):
    with transaction(db):
        row = booking(db, booking_id, user)
        if row["status"] not in {"active", "completed"}:
            raise HTTPException(409, "Penalties apply to picked-up rentals.")
        existing = db.execute(
            "SELECT id FROM penalties WHERE booking_id=? AND amount=? AND reason=? COLLATE NOCASE",
            (booking_id, form.amount, form.reason),
        ).fetchone()
        penalty_id = existing["id"] if existing else add_penalty(db, booking_id, form.amount, form.reason)
        return dict(penalty(db, penalty_id, user))


@router.post("/penalties/{penalty_id}/pay")
def pay_penalty(penalty_id: int, user=Depends(customer), db=Depends(database)):
    with transaction(db):
        row = penalty(db, penalty_id, user)
        if row["status"] == "pending":
            move_money(db, user["id"], "penalty", -row["amount"], f"penalty:{penalty_id}", row["booking_id"])
            db.execute("UPDATE penalties SET status='paid',paid_at=? WHERE id=?", (stamp(now()), penalty_id))
        return dict(penalty(db, penalty_id, user))
