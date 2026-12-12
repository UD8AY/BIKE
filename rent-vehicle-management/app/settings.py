import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    database: Path
    gateway: str = "demo"
    razorpay_key: str = ""
    razorpay_secret: str = ""
    webhook_secret: str = ""

    @classmethod
    def from_env(cls):
        return cls(
            database=Path(os.getenv("RIDE_DB", "data/motolane.db")),
            gateway=os.getenv("RIDE_PAYMENTS", "demo"),
            razorpay_key=os.getenv("RAZORPAY_KEY_ID", ""),
            razorpay_secret=os.getenv("RAZORPAY_KEY_SECRET", ""),
            webhook_secret=os.getenv("RAZORPAY_WEBHOOK_SECRET", ""),
        )

    def validate(self):
        if self.gateway not in {"demo", "razorpay", "off"}:
            raise RuntimeError("RIDE_PAYMENTS must be demo, razorpay or off.")
        if self.gateway == "razorpay" and not (
            self.razorpay_key.startswith("rzp_test_") and self.razorpay_secret
        ):
            raise RuntimeError("Set Razorpay test credentials before using the test gateway.")
