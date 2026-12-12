PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('customer', 'shopkeeper', 'admin')),
    enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS vehicles (
    id INTEGER PRIMARY KEY,
    owner_id INTEGER NOT NULL REFERENCES users(id),
    name TEXT NOT NULL,
    registration TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL CHECK (kind IN ('bike', 'scooter')),
    location TEXT NOT NULL,
    transmission TEXT NOT NULL,
    fuel TEXT NOT NULL,
    rate INTEGER NOT NULL CHECK (rate >= 100),
    deposit INTEGER NOT NULL DEFAULT 50000 CHECK (deposit BETWEEN 0 AND 5000000),
    map_query TEXT,
    photo TEXT NOT NULL,
    available INTEGER NOT NULL DEFAULT 1 CHECK (available IN (0, 1))
);
CREATE TABLE IF NOT EXISTS challenges (
    user_id INTEGER PRIMARY KEY REFERENCES users(id),
    token TEXT NOT NULL,
    phrase TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS verifications (
    user_id INTEGER PRIMARY KEY REFERENCES users(id),
    licence_hint TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending', 'approved', 'rejected')),
    phrase TEXT,
    licence_image BLOB,
    video BLOB,
    video_type TEXT,
    submitted_at TEXT NOT NULL,
    reviewed_at TEXT,
    reviewed_by INTEGER REFERENCES users(id),
    notes TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS bookings (
    id INTEGER PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES users(id),
    vehicle_id INTEGER NOT NULL REFERENCES vehicles(id),
    start_at TEXT NOT NULL,
    end_at TEXT NOT NULL CHECK (end_at > start_at),
    rate INTEGER NOT NULL CHECK (rate >= 100),
    total INTEGER NOT NULL CHECK (total > 0),
    deposit INTEGER NOT NULL DEFAULT 0 CHECK (deposit BETWEEN 0 AND 5000000),
    pickup_location TEXT,
    pickup_map_query TEXT,
    status TEXT NOT NULL CHECK (status IN ('confirmed', 'active', 'completed', 'cancelled')),
    pickup_code TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    picked_up_at TEXT,
    returned_at TEXT
);
CREATE INDEX IF NOT EXISTS bookings_vehicle_slot ON bookings(vehicle_id, status, start_at, end_at);
CREATE INDEX IF NOT EXISTS bookings_customer ON bookings(customer_id, id);
CREATE TABLE IF NOT EXISTS pickup_challenges (
    booking_id INTEGER PRIMARY KEY REFERENCES bookings(id) ON DELETE CASCADE,
    otp TEXT NOT NULL CHECK (length(otp)=6),
    expires_at TEXT NOT NULL,
    attempts_left INTEGER NOT NULL DEFAULT 5 CHECK (attempts_left BETWEEN 0 AND 5)
);
CREATE TABLE IF NOT EXISTS penalties (
    id INTEGER PRIMARY KEY,
    booking_id INTEGER NOT NULL REFERENCES bookings(id),
    amount INTEGER NOT NULL CHECK (amount > 0),
    reason TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'paid')),
    created_at TEXT NOT NULL,
    paid_at TEXT
);
CREATE TABLE IF NOT EXISTS ledger (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    kind TEXT NOT NULL CHECK (kind IN ('topup', 'rental', 'extension', 'refund', 'penalty',
                                     'deposit_hold', 'deposit_release')),
    amount INTEGER NOT NULL CHECK (amount != 0),
    reference TEXT NOT NULL UNIQUE,
    booking_id INTEGER REFERENCES bookings(id),
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ledger_customer ON ledger(user_id, id);
CREATE TABLE IF NOT EXISTS topups (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    amount INTEGER NOT NULL CHECK (amount >= 100),
    provider TEXT NOT NULL CHECK (provider IN ('demo', 'razorpay')),
    provider_order TEXT UNIQUE,
    provider_payment TEXT UNIQUE,
    status TEXT NOT NULL CHECK (status IN ('pending', 'paid')),
    created_at TEXT NOT NULL,
    paid_at TEXT
);
