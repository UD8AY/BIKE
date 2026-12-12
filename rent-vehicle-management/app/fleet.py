import math
from datetime import datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query

from .auth import database, staff
from .db import now, stamp, transaction
from .schemas import Enabled, VehicleInput

router = APIRouter(prefix="/api", tags=["Fleet"])
OVERLAP = """(
    (start_at < :end AND end_at > :start)
    OR (status='active' AND end_at <= :now)
)"""
VEHICLE_SELECT = """SELECT v.id,v.name,v.kind,v.location,v.transmission,v.fuel,v.rate,v.photo,
                           v.deposit,v.map_query,v.available,v.owner_id,u.name AS shop,u.enabled AS shop_enabled
                    FROM vehicles v JOIN users u ON u.id=v.owner_id"""


def time_window(start, end, *, future=True):
    if start.utcoffset() is None or end.utcoffset() is None:
        raise HTTPException(422, "Provide start and end times with a time zone.")
    if start.second or start.microsecond or end.second or end.microsecond:
        raise HTTPException(422, "Choose pickup and return times to the nearest minute.")
    if future and start < now():
        raise HTTPException(422, "Pickup has to be in the future.")
    if end <= start or end - start > timedelta(days=7):
        raise HTTPException(422, "Choose a duration greater than zero and at most seven days.")
    return stamp(start), stamp(end)


def price(rate, start, end):
    return math.ceil((end - start) / timedelta(hours=1)) * rate


def available_slot(db, vehicle_id, start, end, exclude=0):
    return db.execute(
        f"""SELECT 1 FROM bookings WHERE vehicle_id=:vehicle AND id!=:exclude
            AND status IN ('active','confirmed') AND {OVERLAP} LIMIT 1""",
        {"vehicle": vehicle_id, "start": start, "end": end, "now": stamp(now()), "exclude": exclude},
    ).fetchone() is None


def one_vehicle(db, vehicle_id):
    vehicle = db.execute(f"{VEHICLE_SELECT} WHERE v.id=?", (vehicle_id,)).fetchone()
    if not vehicle:
        raise HTTPException(404, "Vehicle not found.")
    return vehicle


def owned_vehicle(db, vehicle_id, user):
    row = one_vehicle(db, vehicle_id)
    if user["role"] == "shopkeeper" and row["owner_id"] != user["id"]:
        raise HTTPException(404, "Vehicle not found.")
    return row


def quote_vehicle(db, vehicle, start_at, end_at):
    start, end = time_window(start_at, end_at)
    if not (vehicle["available"] and vehicle["shop_enabled"]):
        raise HTTPException(409, "This vehicle is unavailable.")
    if not available_slot(db, vehicle["id"], start, end):
        raise HTTPException(409, "This vehicle is already booked for part of that slot or is overdue.")
    return start, end, price(vehicle["rate"], start_at, end_at)


@router.get("/vehicles")
def vehicles(
    kind: Literal["bike", "scooter"] | None = None,
    location: str = Query("", max_length=80),
    start_at: datetime | None = None,
    end_at: datetime | None = None,
    db=Depends(database),
):
    params = {"location": location.strip(), "kind": kind, "now": stamp(now())}
    conditions = ["v.available=1", "u.enabled=1", "instr(lower(v.location),lower(:location))>0 OR :location=''"]
    if kind:
        conditions.append("v.kind=:kind")
    if (start_at is None) != (end_at is None):
        raise HTTPException(422, "Provide both pickup and return times.")
    if start_at and end_at:
        params["start"], params["end"] = time_window(start_at, end_at)
        conditions.append(f"""NOT EXISTS (SELECT 1 FROM bookings b WHERE b.vehicle_id=v.id
                              AND b.status IN ('active','confirmed') AND {OVERLAP})""")
    else:
        conditions.append("""NOT EXISTS (SELECT 1 FROM bookings b WHERE b.vehicle_id=v.id
                               AND b.status='active' AND b.end_at<=:now)""")
    where = " AND ".join(f"({condition})" for condition in conditions)
    return [dict(row) for row in db.execute(f"{VEHICLE_SELECT} WHERE {where} ORDER BY v.id", params)]


@router.get("/vehicles/{vehicle_id}/quote")
def quote(vehicle_id: int, start_at: datetime, end_at: datetime, db=Depends(database)):
    vehicle = one_vehicle(db, vehicle_id)
    _, _, rental = quote_vehicle(db, vehicle, start_at, end_at)
    return {"rate": vehicle["rate"], "rental": rental, "deposit": vehicle["deposit"],
            "total_due": rental + vehicle["deposit"]}


@router.get("/staff/vehicles")
def staff_vehicles(user=Depends(staff), db=Depends(database)):
    where, args = ("", ()) if user["role"] == "admin" else (" WHERE v.owner_id=?", (user["id"],))
    select = VEHICLE_SELECT.replace("v.id,v.name", "v.id,v.registration,v.name", 1)
    return [dict(row) for row in db.execute(f"{select}{where} ORDER BY v.id", args)]


def vehicle_values(form, deposit, map_query):
    return (
        form.name, form.registration, form.kind, form.location, form.transmission, form.fuel, form.rate,
        deposit, map_query, form.photo or ("activa" if form.kind == "scooter" else "pulsar"), form.available,
    )


def reject_duplicate_registration(db, registration, except_id=0):
    if db.execute("SELECT 1 FROM vehicles WHERE registration=? AND id!=?", (registration, except_id)).fetchone():
        raise HTTPException(409, "A vehicle already uses this registration.")


@router.post("/staff/vehicles", status_code=201)
def add_vehicle(form: VehicleInput, user=Depends(staff), db=Depends(database)):
    if user["role"] != "shopkeeper":
        raise HTTPException(403, "Sign in as a shopkeeper to list a vehicle.")
    with transaction(db):
        reject_duplicate_registration(db, form.registration)
        vehicle_id = db.execute(
            """INSERT INTO vehicles(name,registration,kind,location,transmission,fuel,rate,deposit,map_query,
                                    photo,available,owner_id)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (*vehicle_values(form, form.deposit_amount(), form.map_query), user["id"]),
        ).lastrowid
        return dict(owned_vehicle(db, vehicle_id, user))


@router.put("/staff/vehicles/{vehicle_id}")
def edit_vehicle(vehicle_id: int, form: VehicleInput, user=Depends(staff), db=Depends(database)):
    with transaction(db):
        vehicle = owned_vehicle(db, vehicle_id, user)
        reject_duplicate_registration(db, form.registration, vehicle_id)
        map_query = form.map_query if "map_query" in form.model_fields_set else vehicle["map_query"]
        db.execute(
            """UPDATE vehicles SET name=?,registration=?,kind=?,location=?,transmission=?,fuel=?,
               rate=?,deposit=?,map_query=?,photo=?,available=? WHERE id=?""",
            (*vehicle_values(form, form.deposit_amount(vehicle["deposit"]), map_query), vehicle_id),
        )
        return dict(owned_vehicle(db, vehicle_id, user))


@router.patch("/staff/vehicles/{vehicle_id}/availability")
def vehicle_availability(vehicle_id: int, form: Enabled, user=Depends(staff), db=Depends(database)):
    with transaction(db):
        owned_vehicle(db, vehicle_id, user)
        db.execute("UPDATE vehicles SET available=? WHERE id=?", (form.enabled, vehicle_id))
        return dict(owned_vehicle(db, vehicle_id, user))
