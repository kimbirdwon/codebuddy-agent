"""Bind gateway writes to one verified webhook without Classic session attributes."""
import hashlib
import hmac
import os
import time

from shared import app


def signature(kind, value):
    data = f"codebuddy:{os.environ['REPOSITORY']}:{kind}:{value}"
    return hmac.new(app.secret("WEBHOOK_SECRET").encode(), data.encode(), hashlib.sha256).hexdigest()[:32]


def review_scope(number):
    value = f"{int(number)}.{int(time.time()) + 600}"
    return value + "." + signature("review", value)


def verify_scope(token):
    number, expiry, mac = token.split(".")
    if int(expiry) <= time.time() or not hmac.compare_digest(mac, signature("review", number + "." + expiry)):
        raise PermissionError("Invalid or expired review scope")
    return int(number)
