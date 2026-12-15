"""API anahtarının çalışıp çalışmadığını test eder. Anahtarı ekrana YAZDIRMAZ.

Bizim anahtarımız "Agent Platform API"ye (Vertex AI) kısıtlı. Vertex AI'nin "express mode"unda
API anahtarı ile model LİSTELENEMEZ (401), sadece içerik üretilebilir. Bu yüzden listeleme
yapmadan aday model adlarını doğrudan deniyoruz.
Model tablosu: https://docs.cloud.google.com/vertex-ai/generative-ai/docs/start/express-mode/overview
"""
import os

from dotenv import load_dotenv
from google import genai

ADAY_MODELLER = ["gemini-3-flash-preview", "gemini-3-flash", "gemini-2.5-flash"]

load_dotenv()
anahtar = os.getenv("GOOGLE_API_KEY", "")
if not anahtar or anahtar.startswith("buraya"):
    raise SystemExit(".env dosyasında GOOGLE_API_KEY bulunamadı (bkz. .env.example)")
print(f"Anahtar okundu ({len(anahtar)} karakter)")

client = genai.Client(vertexai=True, api_key=anahtar)
for model in ADAY_MODELLER:
    try:
        cevap = client.models.generate_content(
            model=model, contents="Tek kelimeyle cevap ver: Türkiye'nin başkenti neresi?")
        print(f"OK   {model}: {cevap.text.strip()!r}")
    except Exception as e:
        print(f"HATA {model}: {type(e).__name__}: {str(e)[:220]}")
