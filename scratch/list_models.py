import os
from openai import OpenAI
from dotenv import load_dotenv

load_dotenv(dotenv_path="LineBot/.env")

client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
models = client.models.list()
for m in models.data:
    if "dall" in m.id.lower() or "image" in m.id.lower():
        print(m.id)
print("Done. All models:")
print([m.id for m in models.data])
