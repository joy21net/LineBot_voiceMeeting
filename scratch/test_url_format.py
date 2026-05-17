import os
from openai import OpenAI
from dotenv import load_dotenv

load_dotenv(dotenv_path="LineBot/.env")

client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
try:
    response = client.images.generate(
        model="gpt-image-2",
        prompt="A cute dog",
        size="1024x1024",
        n=1,
        response_format="url"
    )
    print("Requested URL format")
    print("url:", response.data[0].url)
    print("b64_json:", response.data[0].b64_json)
except Exception as e:
    print("Error:", e)
