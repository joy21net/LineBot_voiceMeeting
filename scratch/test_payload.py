import os
from openai import OpenAI
from dotenv import load_dotenv

load_dotenv(dotenv_path="LineBot/.env")

client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
response = client.images.generate(
    model="gpt-image-2",
    prompt="A cute cat",
    size="1024x1024",
    n=1
)
print("url:", response.data[0].url)
print("b64_json starts with:", str(response.data[0].b64_json)[:50] if response.data[0].b64_json else None)
