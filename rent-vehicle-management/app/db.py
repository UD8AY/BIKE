import hashlib
import os
import secrets
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DEMO_PASSWORD = "RideDemo123!"
DEFAULT_DEPOSIT = 50000
DEMO_FLEET = (
    ("Honda Activa 6G", "DEMO-SC-001", "scooter", "MP Nagar, Bhopal", "Automatic", 6900, "activa"),
    ("Bajaj Pulsar 150", "DEMO-BK-002", "bike", "New Market, Bhopal", "Manual", 8900, "pulsar"),
    ("Royal Enfield Hunter 350", "DEMO-BK-003", "bike", "MP Nagar, Bhopal", "Manual", 11900, "hunter"),
    ("Hero Splendor Plus", "DEMO-BK-004", "bike", "Arera Colony, Bhopal", "Manual", 5900, "splendor"),
    ("Honda Shine 125", "DEMO-BK-005", "bike", "New Market, Bhopal", "Manual", 6900, "shine"),
    ("TVS Raider 125", "DEMO-BK-006", "bike", "Kolar Road, Bhopal", "Manual", 7900, "raider"),
    ("Yamaha FZ-S FI", "DEMO-BK-007", "bike", "Shahpura, Bhopal", "Manual", 9900, "fzs"),
    ("TVS Jupiter 110", "DEMO-SC-008", "scooter", "Arera Colony, Bhopal", "Automatic", 6500, "jupiter"),
    ("Suzuki Access 125", "DEMO-SC-009", "scooter", "Kolar Road, Bhopal", "Automatic", 7500, "access"),
    ("TVS NTorq 125", "DEMO-SC-010", "scooter", "Shahpura, Bhopal", "Automatic", 8500, "ntorq"),
)


def now():
    return datetime.now(UTC).replace(microsecond=0)


def stamp(value):
    return value.astimezone(UTC).isoformat(timespec="seconds")


def password_hash(password, salt=None):
    salt = salt or secrets.token_hex(16)
    result = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=16384, r=8, p=1)
    return f"{salt}:{result.hex()}"


def connect(path):
    db = sqlite3.connect(path, timeout=10, check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    db.execute("PRAGMA secure_delete = ON")
    return db


@contextmanager
def transaction(db):
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise


def initialize(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        descriptor = os.open(path, os.O_CREAT | os.O_WRONLY, 0o600)
        os.close(descriptor)
    schema = (ROOT / "schema.sql").read_text(encoding="utf-8")
    with closing(connect(path)) as db:
        db.executescript(schema)
        migrate_booking_fields(db, schema)


def migrate_booking_fields(db, schema):
    with transaction(db):
        if db.execute("PRAGMA user_version").fetchone()[0] >= 2:
            return
        vehicle_columns = {row["name"] for row in db.execute("PRAGMA table_info(vehicles)")}
        if "deposit" not in vehicle_columns:
            db.execute("""ALTER TABLE vehicles ADD COLUMN deposit INTEGER NOT NULL DEFAULT 50000
                          CHECK (deposit BETWEEN 0 AND 5000000)""")
            db.execute("ALTER TABLE vehicles ADD COLUMN map_query TEXT")
            db.execute("""ALTER TABLE bookings ADD COLUMN deposit INTEGER NOT NULL DEFAULT 0
                          CHECK (deposit BETWEEN 0 AND 5000000)""")
            db.execute("ALTER TABLE bookings ADD COLUMN pickup_location TEXT")
            db.execute("ALTER TABLE bookings ADD COLUMN pickup_map_query TEXT")
            db.execute("ALTER TABLE ledger RENAME TO ledger_v1")
            db.execute("DROP INDEX ledger_customer")
            # Use the same ledger definition for fresh and upgraded databases.
            start = schema.index("CREATE TABLE IF NOT EXISTS ledger (")
            end = schema.index("CREATE TABLE IF NOT EXISTS topups (", start)
            for statement in schema[start:end].strip().split(";"):
                if statement.strip():
                    db.execute(statement)
            db.execute("""INSERT INTO ledger(id,user_id,kind,amount,reference,booking_id,created_at)
                          SELECT id,user_id,kind,amount,reference,booking_id,created_at FROM ledger_v1""")
            db.execute("DROP TABLE ledger_v1")
        db.execute("PRAGMA user_version = 2")


def create_account(db, name, email, password, role):
    return db.execute(
        "INSERT INTO users(name,email,password_hash,role,created_at) VALUES(?,?,?,?,?)",
        (name, email.lower(), password_hash(password), role, stamp(now())),
    ).lastrowid


def seed_demo(path):
    initialize(path)
    with closing(connect(path)) as db, transaction(db):
        if db.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            raise SystemExit("Demo seeding needs an empty database. Set RIDE_DB to a separate file.")
        admin = create_account(db, "Demo Admin", "admin@motolane.test", DEMO_PASSWORD, "admin")
        shop = create_account(db, "Arjun Rentals", "shop@motolane.test", DEMO_PASSWORD, "shopkeeper")
        customer = create_account(db, "Demo Rider", "rider@motolane.test", DEMO_PASSWORD, "customer")
        current = stamp(now())
        db.execute(
            """INSERT INTO verifications(user_id,licence_hint,status,submitted_at,reviewed_at,reviewed_by)
               VALUES(?,?,'approved',?,?,?)""",
            (customer, "0421", current, current, admin),
        )
        db.execute(
            "INSERT INTO ledger(user_id,kind,amount,reference,created_at) VALUES(?,'topup',75000,'demo-seed',?)",
            (customer, current),
        )
        insert_demo_vehicles(db, shop)


def insert_demo_vehicles(db, shop):
    return db.executemany(
        """INSERT INTO vehicles(owner_id,name,registration,kind,location,transmission,rate,photo,fuel)
           VALUES(?,?,?,?,?,?,?,?,'Petrol') ON CONFLICT(registration) DO NOTHING""",
        [(shop, *vehicle) for vehicle in DEMO_FLEET],
    ).rowcount


def expand_demo_fleet(path):
    initialize(path)
    with closing(connect(path)) as db, transaction(db):
        shop = db.execute(
            """SELECT u.id FROM users u WHERE u.email='shop@motolane.test' AND u.role='shopkeeper'
               AND EXISTS(SELECT 1 FROM ledger WHERE reference='demo-seed')""",
        ).fetchone()
        if not shop:
            raise SystemExit("Demo accounts are missing. Seed a new demo database first.")
        return insert_demo_vehicles(db, shop["id"])
