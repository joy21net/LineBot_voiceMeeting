import requests
import json
import time

payload = {
    "destination": "Uxxxx",
    "events": [
        {
            "type": "message",
            "message": {
                "type": "text",
                "id": "1234567890",
                "text": "#그림 바나나"
            },
            "webhookEventId": "webhook_event_id",
            "deliveryContext": {
                "isRedelivery": False
            },
            "timestamp": int(time.time() * 1000),
            "source": {
                "type": "user",
                "userId": "U72f1d2cd5fa6bf45f6e398a9aecfd9d4"
            },
            "replyToken": "dummy_token",
            "mode": "active"
        }
    ]
}

# The app has a signature check:
# if not signature: abort(400)
# And then handler.handle(body, signature)
# We can't easily bypass the signature check from outside unless we calculate it.
# Let's calculate the signature!
import hmac
import hashlib
import base64
import os
from dotenv import load_dotenv

load_dotenv("LineBot/.env")
secret = os.getenv("LINE_CHANNEL_SECRET")

body = json.dumps(payload).encode('utf-8')
hash = hmac.new(secret.encode('utf-8'), body, hashlib.sha256).digest()
signature = base64.b64encode(hash).decode('utf-8')

headers = {
    "Content-Type": "application/json",
    "X-Line-Signature": signature
}

res = requests.post("http://localhost:8090/callback", data=body, headers=headers)
print(f"Status: {res.status_code}")
print(f"Text: {res.text}")
