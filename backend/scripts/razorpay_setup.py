"""Create the two Razorpay subscription plans (monthly and yearly) and print their ids.

    RAZORPAY_KEY_ID=rzp_... RAZORPAY_KEY_SECRET=... python -m scripts.razorpay_setup

Prices come from PRICE_MONTHLY and PRICE_YEARLY (rupees, defaults 149 and 999), the same values the app shows.
Run it once per Razorpay mode (test, then live) and put the printed ids in RAZORPAY_PLAN_MONTHLY / RAZORPAY_PLAN_YEARLY.
A Razorpay plan's price cannot be edited later; to change prices, create new plans and update the env vars.
"""
import os
import sys

import requests

key, secret = os.getenv("RAZORPAY_KEY_ID", ""), os.getenv("RAZORPAY_KEY_SECRET", "")
if not (key and secret):
    sys.exit("Set RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET first.")

PLANS = {
    "RAZORPAY_PLAN_MONTHLY": ("monthly", int(os.getenv("PRICE_MONTHLY", "149")), "Ten Sankalps Pro (monthly)"),
    "RAZORPAY_PLAN_YEARLY": ("yearly", int(os.getenv("PRICE_YEARLY", "999")), "Ten Sankalps Pro (yearly)"),
}
for env, (period, rupees, name) in PLANS.items():
    r = requests.post("https://api.razorpay.com/v1/plans", auth=(key, secret), timeout=30, json={
        "period": period, "interval": 1,
        "item": {"name": name, "amount": rupees * 100, "currency": "INR", "description": "Ten Sankalps Pro"}})
    if r.status_code >= 400:
        sys.exit(f"{env}: Razorpay said {r.status_code}: {r.text}")
    print(f"{env}={r.json()['id']}   # {name}, Rs {rupees}")
