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
print(response)
