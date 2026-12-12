# MotoLane · Rent Vehicle Management System

MotoLane is a full-stack FastAPI and SQLite project for booking bikes and scooters by the hour. FastAPI serves a responsive HTML, CSS and JavaScript frontend, plus the JSON API. It runs locally with one terminal and needs no Node.js build step.

## Run on Windows

Extract the ZIP and open the `rent-vehicle-management` folder in a PowerShell terminal. Use Python 3.11 or later.

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m app.manage seed-demo
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

Open [MotoLane](http://127.0.0.1:8000) in your browser. The [API documentation](http://127.0.0.1:8000/docs) is served by the same process. Run `seed-demo` once per empty database. Later, run only the Uvicorn command to start the app.

## Run on Linux or macOS

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m app.manage seed-demo
.venv/bin/python -m uvicorn app.main:app --reload
```

## Demo accounts

Use the shortcut buttons under **Sign in**, or log in with the email below and the shared password `RideDemo123!`.

| Portal | Email | Starting state |
| --- | --- | --- |
| Customer | `rider@motolane.test` | Approved for rentals with ₹750 in demo funds |
| Shopkeeper | `shop@motolane.test` | Six bikes and four scooters with sample pickup locations in Bhopal |
| Admin | `admin@motolane.test` | Access to every portal’s administrative records |

The sample vehicle photos are illustrative. Each portal uses a separate signed-in session. For a side-by-side demonstration, open private windows or separate browser profiles.

## Demo walkthrough

1. **Customer** — Sign in as the demo rider. Search by location, pickup and return to see the units available for that slot. Open **Google Maps** from a listing or **Get directions** from a booking. At checkout, the wallet pays the rental and refundable security deposit together. A ₹200 rental with a ₹500 deposit is ₹700 due now.
2. **Shopkeeper** — Open **Bookings → Verify pickup QR** during the booked slot. Scan the QR from **My bookings → Pickup QR** on the rider’s screen, upload a QR image, or enter the fallback QR code. This issues an OTP to the rider’s signed-in Pickup QR dialog. The rider reads it to the shopkeeper. Enter those six digits in **Enter pickup OTP** to change the booking to **Active**. The app does not use SMS.
3. **Customer** — From the active booking, extend the return time if the vehicle is free. The wallet pays any extra rental charge. To test cancellation, make another booking and cancel before pickup. The app credits both the rental charge and the deposit to the wallet.
4. **Shopkeeper** — Record the return to refund the deposit. A late return creates a separate penalty, and staff can add other charges from the booking. Under **My fleet**, set the deposit and pickup location per listing. An optional Google Maps address or latitude and longitude gives more precise directions.
5. **Admin** — Use **Accounts** to create shopkeeper accounts or change account access. Review vehicle listings, bookings, payment orders, wallet activity and penalties from the navigation.
6. **Identity review** — Register a fresh customer. On the **Verification** page, enter a sample licence number, upload a sample image, and record a short webcam clip while saying the displayed digits. The admin can play the clip and view the document from **Verifications**, then approve or reject. The review is manual. The app does not perform government database lookups, automated face matching, or automated liveness detection.

## Time, pricing, and cancellations

- The UI uses Indian Standard Time. The database stores UTC. The API accepts timestamps with a time-zone offset.
- Each started hour is charged at the rate shown at booking. Rentals can run for up to seven days. An individual vehicle, identified by its unique registration, cannot have overlapping reservations even if two customers submit at once. Adjacent reservations and separate vehicles of the same model are allowed. A vehicle with an overdue active rental cannot be booked until that rental is returned or extended.
- A ₹500 security deposit is the demo default. Shopkeepers can set a different amount per listing. The deposit is charged when the booking is confirmed and is returned in full after a recorded return or eligible cancellation. Changes to a listing’s deposit apply to future bookings only. The wallet ledger records the hold and refund separately.
- Pickup starts at the scheduled time. A rider can cancel beforehand. A shopkeeper or admin can cancel any uncollected booking and credit the rental charge and deposit. If a rider misses pickup, staff can issue the refund by cancelling from **Bookings**.
- The customer sees the OTP only after an authorized shopkeeper or admin scans the QR. It is valid for up to five minutes and allows at most five incorrect attempts. Scanning again during that window reuses the current challenge. Once it expires, scan again for a fresh code.
- Each late started hour costs the rental’s existing hourly rate. Late fees and other penalties are separate from the deposit.
- Demo pickup locations point to Bhopal neighbourhoods in Google Maps. Add an exact address or coordinates to a listing to direct riders to a specific pickup point. [Google Maps URL format](https://developers.google.com/maps/documentation/urls/get-started)
- The licence image and face clip are accessible to administrators while review is pending. Review clears the media from the application records. Evidence older than seven days becomes inaccessible and is cleared at startup or the next review-queue or challenge cleanup. Use sample documents for local demonstrations. Camera features require a browser with permission on localhost or HTTPS.

## Optional Razorpay test checkout

The default `demo` mode credits simulated wallet funds locally. Razorpay **test** mode opens hosted checkout for wallet top-ups. Rental charges, extensions, penalties and cancellation credits still use the project’s wallet. Bank or card refunds and real-money checkout are outside this implementation.

Set test credentials in the same terminal before starting Uvicorn. For PowerShell:

```powershell
$env:RIDE_PAYMENTS = "razorpay"
$env:RAZORPAY_KEY_ID = "rzp_test_YOUR_KEY"
$env:RAZORPAY_KEY_SECRET = "YOUR_TEST_SECRET"
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

In Bash or Zsh, use `export` in place of `$env:` and run the Linux/macOS start command. Use a fresh database when switching between simulated funds and Razorpay test orders. This keeps the test histories distinct.

The server checks the payment signature and provider status before crediting the wallet. If checkout closes before a payment is confirmed, **Wallet → Pending top-ups → Check status** rechecks the order. The optional `payment.captured` webhook uses `RAZORPAY_WEBHOOK_SECRET` and the path `/api/payments/razorpay/webhook` at an HTTPS endpoint reachable by Razorpay. The test suite uses a simulated provider response to check the integration logic. A transaction against a Razorpay account has not been exercised in this project.

[Razorpay web checkout docs](https://razorpay.com/docs/payments/payment-gateway/web-integration/standard/integration-steps/) · [Webhook setup and testing](https://razorpay.com/docs/webhooks/validate-test/)

## Source map

| File or folder | Responsibility |
| --- | --- |
| `app/main.py` | App startup, router registration and frontend serving |
| `app/auth.py` | Account registration, password checking, sessions and role checks |
| `app/fleet.py` | Listings, availability and rental quote calculations |
| `app/bookings.py` | Reservations, security deposits, refunds, QR and OTP pickup, extensions, returns and penalties |
| `app/payments.py` | Wallet ledger, mock top-ups and optional Razorpay test checkout |
| `app/verification.py` | Camera challenges, licence upload and manual review |
| `app/admin.py` | Customer and shop access, payment monitoring |
| `app/schema.sql`, `app/db.py` | SQLite schema, transactions, and demo data |
| `app/static/` | Responsive frontend, illustration assets, and local jsQR decoder |
| `tests/test_rentals.py` | API workflow and transaction tests |

## Database and tests

The app creates `data/motolane.db` when it first runs. Set `RIDE_DB` to use another path. To start with real account names and an empty fleet, use a fresh database and run `python -m app.manage create-admin admin@example.com` with your virtual-environment interpreter. The CLI prompts for a password. Sign in as the new admin and create a shopkeeper. Set `RIDE_PAYMENTS=off` to disable top-ups.

If you already have a MotoLane database, the new app upgrades it on startup. Existing bookings keep their original charges. To add the seven new vehicles to a previously seeded demo database, run `python -m app.manage expand-demo-fleet` with the same interpreter and `RIDE_DB` setting. It keeps existing listings, accounts and wallet history.

Run automated tests from the project folder with the same virtual-environment Python:

```bash
python -m unittest discover -s tests -v
```

The app is a local project implementation. Before handling real customer data, plan deployment safeguards, retention and backup controls, a production payment integration, and an approved identity-verification workflow. The bundled QR decoder is jsQR 1.4.0. Its license is in `app/static/vendor/jsQR-LICENSE.txt`.
