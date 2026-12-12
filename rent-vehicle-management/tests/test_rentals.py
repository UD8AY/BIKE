import hashlib
import hmac
import io
import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from PIL import Image

from app.db import DEMO_PASSWORD, connect, now, seed_demo, stamp, transaction
from app.main import create_app
from app.settings import Settings


class RentalTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "test.db"
        seed_demo(self.path)
        self.client = TestClient(create_app(Settings(self.path)))
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.rider = self.login("rider@motolane.test")
        self.shop = self.login("shop@motolane.test")
        self.admin = self.login("admin@motolane.test")
        self.start = now().replace(second=0) + timedelta(hours=2)
        self.end = self.start + timedelta(hours=1)

    def login(self, email, password=DEMO_PASSWORD):
        response = self.client.post("/api/auth/login", json={"email": email, "password": password})
        self.assertEqual(response.status_code, 200, response.text)
        return {"Authorization": f"Bearer {response.json()['token']}"}

    def request(self, method, path, user=None, expected=200, **kwargs):
        response = self.client.request(method, f"/api{path}", headers=user or {}, **kwargs)
        self.assertEqual(response.status_code, expected, response.text)
        return response

    def slot(self, start=None, end=None):
        return {"start_at": stamp(start or self.start), "end_at": stamp(end or self.end)}

    def reserve(self, expected=201, start=None, end=None, vehicle=1, user=None):
        return self.request(
            "POST", "/bookings", user or self.rider, expected,
            json={"vehicle_id": vehicle, **self.slot(start, end)},
        ).json()

    def balance(self):
        return self.request("GET", "/wallet", self.rider).json()["balance"]

    def registered(self, email="new@motolane.test"):
        data = {"name": "New User", "email": email, "password": DEMO_PASSWORD}
        token = self.request("POST", "/auth/register", expected=201, json=data).json()["token"]
        return {"Authorization": f"Bearer {token}"}

    def funded_rider(self):
        rider = self.registered("second-rider@motolane.test")
        rider_id = self.request("GET", "/me", rider).json()["id"]
        with closing(connect(self.path)) as db, transaction(db):
            db.execute("""INSERT INTO verifications(user_id,licence_hint,status,submitted_at)
                          VALUES(?,'1234','approved',?)""", (rider_id, stamp(now())))
        self.request("POST", "/wallet/topups", {**rider, "Idempotency-Key": str(uuid4())}, 201,
                     json={"amount": 75000})
        return rider

    def pickup(self, booking):
        ride = booking["id"]
        self.request("POST", "/staff/pickup", self.shop, json={"code": booking["pickup_code"]})
        otp = self.request("GET", f"/bookings/{ride}/pickup-otp", self.rider).json()["otp"]
        return self.request("POST", f"/staff/bookings/{ride}/pickup/confirm", self.shop, json={"otp": otp}).json()

    def test_reservation_availability_and_refund(self):
        for kind, count in (("bike", 6), ("scooter", 4)):
            self.assertEqual(len(self.request("GET", "/vehicles", params={"kind": kind}).json()), count)
        self.assertEqual(len(self.request("GET", "/vehicles", params=self.slot()).json()), 10)
        second = self.funded_rider()
        booked = self.reserve()
        self.assertEqual(booked["total"], 6900)
        self.assertEqual(booked["deposit"], 50000)
        self.assertEqual(self.balance(), 18100)
        self.reserve(expected=409, user=second)
        self.request("GET", "/vehicles/1/quote", expected=409, params=self.slot())
        available = self.request("GET", "/vehicles", params=self.slot()).json()
        self.assertNotIn(1, [v["id"] for v in available])
        adjacent = self.reserve(start=self.end, end=self.end + timedelta(hours=1), user=second)
        self.assertEqual(adjacent["total"], 6900)
        booking_id = booked["id"]
        self.request("POST", f"/bookings/{booking_id}/cancel", self.rider)
        self.request("POST", f"/bookings/{booking_id}/cancel", self.rider)
        self.assertEqual(self.balance(), 75000)
        self.request("POST", f"/staff/bookings/{adjacent['id']}/cancel", self.shop)
        self.assertEqual(self.request("GET", "/wallet", second).json()["balance"], 75000)
        wallet = self.request("GET", "/wallet", self.rider).json()
        self.assertEqual([t["kind"] for t in wallet["transactions"]].count("deposit_release"), 1)

    def test_parallel_reservations_and_failed_debit_are_atomic(self):
        second = self.funded_rider()
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda rider: self.client.post(
                "/api/bookings", headers=rider, json={"vehicle_id": 1, **self.slot()},
            ), [self.rider, second]))
        self.assertEqual(sorted(r.status_code for r in responses), [201, 409])
        winner = self.rider if responses[0].status_code == 201 else second
        other = second if winner == self.rider else self.rider
        self.reserve(expected=409, vehicle=2, end=self.start + timedelta(hours=3), user=other)
        bookings = self.request("GET", "/staff/bookings", self.shop).json()
        self.assertEqual(len(bookings), 1)
        self.assertEqual(self.request("GET", "/wallet", winner).json()["balance"], 18100)
        self.assertEqual(self.request("GET", "/wallet", other).json()["balance"], 75000)

    def test_pickup_extension_return_penalties_and_scope(self):
        booking = self.reserve()
        ride = booking["id"]
        qr = self.request("GET", f"/bookings/{ride}/pickup-qr", self.rider)
        self.assertTrue(qr.content.startswith(b"\x89PNG"))
        self.assertNotIn("pickup_code", self.request("GET", "/staff/bookings", self.shop).json()[0])
        club = self.registered()
        self.request("GET", f"/bookings/{ride}/pickup-qr", club, 404)
        data = {"name": "Second Shop", "email": "other-shop@motolane.test", "password": DEMO_PASSWORD}
        self.request("POST", "/admin/shopkeepers", self.admin, 201, json=data)
        other_shop = self.login(data["email"])
        pickup = {"code": f"MotoLane:{booking['pickup_code']}"}
        self.request("POST", "/staff/pickup", self.shop, 409, json=pickup)
        self.request("POST", "/staff/pickup", other_shop, 404, json=pickup)
        extension = {"end_at": stamp(self.end + timedelta(hours=1))}
        with patch("app.bookings.now", return_value=self.start + timedelta(minutes=10)):
            start = self.request("POST", "/staff/pickup", self.shop, json=pickup).json()
            self.assertNotIn("otp", start)
            self.assertEqual(self.request("POST", "/staff/pickup", self.shop, json=pickup).json(), start)
            self.assertEqual(self.request("GET", "/staff/bookings", self.shop).json()[0]["status"], "confirmed")
            self.request("GET", f"/bookings/{ride}/pickup-otp", self.shop, 403)
            self.request("GET", f"/bookings/{ride}/pickup-otp", club, 404)
            result = self.pickup(booking)
            self.assertEqual(result["status"], "active")
            extended = self.request("POST", f"/bookings/{ride}/extend", self.rider, json=extension).json()
            self.request("POST", f"/bookings/{ride}/extend", self.rider, json=extension)
            self.assertEqual(extended["total"], 13800)
            self.assertEqual(self.balance(), 11200)
        with patch("app.bookings.now", return_value=self.end + timedelta(hours=1, minutes=3)):
            self.request("POST", f"/staff/bookings/{ride}/return", self.shop)
            self.request("POST", f"/staff/bookings/{ride}/return", self.shop)
        penalty = self.request("GET", "/penalties", self.rider).json()
        self.assertEqual([(p["reason"], p["amount"]) for p in penalty], [("Late return", 6900)])
        charge = {"amount": 15000, "reason": "Missing helmet"}
        self.request("POST", f"/staff/bookings/{ride}/penalties", self.shop, 201, json=charge)
        self.request("POST", f"/penalties/{penalty[0]['id']}/pay", self.rider)
        self.request("POST", f"/penalties/{penalty[0]['id']}/pay", self.rider)
        self.assertEqual(self.balance(), 54300)

    def test_extension_conflict_preserves_balance(self):
        booking = self.reserve()
        self.reserve(start=self.end, end=self.end + timedelta(hours=1), user=self.funded_rider())
        with patch("app.bookings.now", return_value=self.start + timedelta(minutes=3)):
            self.pickup(booking)
            self.request("POST", f"/bookings/{booking['id']}/extend", self.rider, 409,
                         json={"end_at": stamp(self.end + timedelta(minutes=20))})
        self.assertEqual(self.balance(), 18100)

    def test_pickup_otp_attempt_limit_expiry_and_rescan(self):
        booking = self.reserve()
        ride = booking["id"]
        issue = {"code": booking["pickup_code"]}
        confirmation = f"/staff/bookings/{ride}/pickup/confirm"
        with patch("app.bookings.now", return_value=self.start):
            self.request("POST", confirmation, self.shop, 409, json={"otp": "654321"})
            with patch("app.bookings.secrets.randbelow", return_value=123):
                self.request("POST", "/staff/pickup", self.shop, json=issue)
            for expected in [422, 422, 422, 422, 429]:
                self.request("POST", confirmation, self.shop, expected, json={"otp": "654321"})
            self.request("POST", confirmation, self.shop, 429, json={"otp": "000123"})
            self.request("POST", "/staff/pickup", self.shop, 429, json=issue)
        with (patch("app.bookings.now", return_value=self.start + timedelta(minutes=5)),
              patch("app.bookings.secrets.randbelow", return_value=456)):
            self.request("POST", confirmation, self.shop, 409, json={"otp": "000123"})
            self.request("POST", "/staff/pickup", self.shop, json=issue)
            self.request("POST", confirmation, self.shop, 422, json={"otp": "000123"})
            self.request("POST", confirmation, self.shop, json={"otp": "000456"})
            self.request("POST", confirmation, self.shop, 409, json={"otp": "000456"})

    def test_configured_deposit_quote_and_pickup_location_snapshot(self):
        listing = {
            "name": "Example Ride", "registration": "TEST-DP-100", "kind": "bike",
            "location": "MP Nagar, Bhopal", "map_query": "23.23, 77.43", "transmission": "Manual",
            "fuel": "Petrol", "rate": 20000, "deposit": 50000,
        }
        vehicle = self.request("POST", "/staff/vehicles", self.shop, 201, json=listing).json()["id"]
        quote = self.request("GET", f"/vehicles/{vehicle}/quote", params=self.slot()).json()
        self.assertEqual(quote, {"rental": 20000, "deposit": 50000, "total_due": 70000, "rate": 20000})
        self.request("POST", "/bookings", self.rider, 409,
                     json={"vehicle_id": vehicle, **self.slot(), "expected_deposit": 40000})
        booked = self.reserve(vehicle=vehicle)
        self.assertEqual(self.balance(), 5000)
        self.request("PUT", f"/staff/vehicles/{vehicle}", self.shop,
                     json={**listing, "map_query": "New Market, Bhopal", "deposit": 0})
        history = self.request("GET", "/bookings", self.rider).json()[0]
        self.assertEqual((history["map_query"], history["deposit"]), ("23.23, 77.43", 50000))
        with patch("app.bookings.now", return_value=self.start):
            self.pickup(booked)
            self.request("POST", f"/staff/bookings/{booked['id']}/return", self.shop)
            self.request("POST", f"/staff/bookings/{booked['id']}/return", self.shop)
        self.assertEqual(self.balance(), 55000)

    def test_identity_review_and_role_separation(self):
        user = self.registered()
        self.reserve(expected=403, user=user)
        self.request("GET", "/admin/users", self.shop, 403)
        self.request("GET", "/staff/bookings", user, 403)
        challenge = self.request("POST", "/verification/challenge", user).json()
        test_image = io.BytesIO()
        Image.new("RGB", (100, 100)).save(test_image, "PNG")
        # This fixture checks request handling. Reviewers assess actual camera footage.
        files = {"licence": ("sample.png", test_image.getvalue(), "image/png"),
                 "face": ("sample.webm", b"\x1a\x45\xdf\xa3" + b"\x00" * 1100, "video/webm")}
        data = {"licence_number": "DEMO123456", "consent": "true", "challenge_token": challenge["token"]}
        self.request("POST", "/verification", user, 201, files=files, data=data)
        account = self.request("GET", "/me", user).json()
        self.assertEqual(account["verification"]["licence_hint"], "3456")
        artifact = f"/admin/verifications/{account['id']}"
        self.request("GET", f"{artifact}/licence", self.shop, 403)
        photo = self.request("GET", f"{artifact}/licence", self.admin)
        self.assertEqual(photo.headers["Cache-Control"], "no-store")
        self.request("POST", f"{artifact}/review", self.admin, json={"decision": "approved"})
        self.request("GET", f"{artifact}/face", self.admin, 404)
        self.assertEqual(self.request("GET", "/me", user).json()["verification"]["status"], "approved")

    def test_idempotent_demo_topup_and_disabled_account(self):
        request = {**self.rider, "Idempotency-Key": str(uuid4())}
        for _ in range(2):
            self.request("POST", "/wallet/topups", request, 201, json={"amount": 20000})
        self.assertEqual(self.balance(), 95000)
        self.request("POST", "/wallet/topups", request, 409, json={"amount": 10000})
        self.reserve()
        account_id = self.request("GET", "/me", self.rider).json()["id"]
        self.request("PATCH", f"/admin/users/{account_id}", self.admin, 409, json={"enabled": False})
        user = self.registered()
        other_id = self.request("GET", "/me", user).json()["id"]
        self.request("PATCH", f"/admin/users/{other_id}", self.admin, json={"enabled": False})
        self.request("GET", "/me", user, 401)

    def test_razorpay_signature_capture_and_webhook_reconciliation(self):
        settings = Settings(self.path, "razorpay", "rzp_test_sample", "test-secret", "webhook-secret")
        order_id, pay_id = "order_abc123xyz", "pay_abc123xyz"
        payment = {"id": pay_id, "order_id": order_id, "amount": 25000, "currency": "INR", "status": "captured"}
        with TestClient(create_app(settings)) as client, patch("app.payments.gateway_call") as gateway:
            gateway.return_value = {"id": order_id}
            created = client.post("/api/wallet/topups",
                                  headers={**self.rider, "Idempotency-Key": str(uuid4())}, json={"amount": 25000})
            self.assertEqual(created.status_code, 201, created.text)
            self.assertEqual(created.json()["status"], "pending")
            path = f"/api/wallet/topups/{created.json()['id']}/confirm"
            form = {"razorpay_order_id": order_id, "razorpay_payment_id": pay_id, "razorpay_signature": "0" * 64}
            self.assertEqual(client.post(path, headers=self.rider, json=form).status_code, 400)
            form["razorpay_signature"] = hmac.new(
                b"test-secret", f"{order_id}|{pay_id}".encode(), hashlib.sha256,
            ).hexdigest()
            gateway.return_value = {**payment, "amount": 1}
            self.assertEqual(client.post(path, headers=self.rider, json=form).status_code, 409)
            event = json.dumps({"event": "payment.captured", "payload": {"payment": {"entity": payment}}}).encode()
            webhook = hmac.new(b"webhook-secret", event, hashlib.sha256).hexdigest()
            for _ in range(2):
                response = client.post("/api/payments/razorpay/webhook", content=event,
                                       headers={"X-Razorpay-Signature": webhook})
                self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(client.post(path, headers=self.rider, json=form).status_code, 200)
        self.assertEqual(self.balance(), 100000)


if __name__ == "__main__":
    unittest.main()
