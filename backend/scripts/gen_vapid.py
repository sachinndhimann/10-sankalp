"""Print a new VAPID key pair for Web Push: python -m scripts.gen_vapid"""
from app import webpush

key = webpush.generate_private_key()
print("VAPID_PRIVATE_KEY=" + key)
import os
os.environ["VAPID_PRIVATE_KEY"] = key
from app.config import Settings  # noqa: E402
webpush.settings = Settings()
print("(public key, shown for reference: " + webpush.public_key() + ")")
print("VAPID_SUBJECT=mailto:you@example.com   # a contact address push services can reach")
