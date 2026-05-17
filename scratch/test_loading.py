import os
from linebot.v3 import WebhookHandler
from linebot.v3.messaging import Configuration, ApiClient, MessagingApi
from linebot.v3.messaging.models import ShowLoadingAnimationRequest
from dotenv import load_dotenv

load_dotenv("LineBot/.env")

channel_access_token = os.getenv("LINE_CHANNEL_ACCESS_TOKEN")
configuration = Configuration(access_token=channel_access_token)

user_id = "U72f1d2cd5fa6bf45f6e398a9aecfd9d4"

with ApiClient(configuration) as api_client:
    line_bot_api = MessagingApi(api_client)
    try:
        line_bot_api.show_loading_animation(ShowLoadingAnimationRequest(chat_id=user_id, loading_seconds=5))
        print("Success!")
    except Exception as e:
        print(f"Error: {e}")
