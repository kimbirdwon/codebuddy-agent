import base64
import hashlib
import hmac
import json
import os
import time

import boto3
import requests
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding


def secret(name):
    return boto3.client("secretsmanager").get_secret_value(
        SecretId=os.environ[name]
    )["SecretString"]


def accept(event):
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    raw = event.get("body") or ""
    raw = base64.b64decode(raw, validate=True) if event.get("isBase64Encoded") else raw.encode()
    signature = "sha256=" + hmac.new(secret("WEBHOOK_SECRET").encode(), raw, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature, headers.get("x-hub-signature-256", "")):
        raise PermissionError
    if headers.get("x-github-event") != "pull_request":
        return None
    data = json.loads(raw)
    if data["repository"]["full_name"] != os.environ["REPOSITORY"] or str(
        data["installation"]["id"]
    ) != os.environ["INSTALLATION_ID"]:
        raise PermissionError
    pr = data["pull_request"]
    if data["action"] not in {"opened", "synchronize", "reopened", "ready_for_review"} or pr.get("draft"):
        return None
    expected = f"https://github.com/{os.environ['REPOSITORY']}/pull/{int(pr['number'])}"
    if pr["html_url"] != expected or not pr["head"]["sha"]:
        raise ValueError("Invalid PR")
    return {"repository": {"full_name": os.environ["REPOSITORY"]}, "pull_request": pr}


def encode(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=")


def installation_token():
    key = serialization.load_pem_private_key(secret("APP_KEY").encode(), password=None)
    now = int(time.time())
    claims = {"iat": now - 60, "exp": now + 540, "iss": os.environ["APP_ID"]}
    signed = encode(b'{"alg":"RS256","typ":"JWT"}') + b"." + encode(json.dumps(claims).encode())
    jwt = signed + b"." + encode(key.sign(signed, padding.PKCS1v15(), hashes.SHA256()))
    installation = os.environ["INSTALLATION_ID"]
    response = requests.post(
        f"https://api.github.com/app/installations/{installation}/access_tokens",
        headers={"Authorization": "Bearer " + jwt.decode()},
        json={"repositories": [os.environ["REPOSITORY"].split("/")[1]]},
        timeout=10,
    )
    response.raise_for_status()
    return response.json()["token"]
