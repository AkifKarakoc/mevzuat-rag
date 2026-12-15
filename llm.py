"""LLM bağlantısı tek yerde: hem cevap üretimi (rag.py) hem sorgu yeniden yazımı (sorgu.py) kullanır."""
import os
from pathlib import Path

from dotenv import load_dotenv
from langchain_google_genai import ChatGoogleGenerativeAI

LLM_MODEL = "gemini-3-flash-preview"  # önizleme modeli: adı değişirse yalnızca burayı güncelle


def llm_olustur(temperature: float = 0) -> ChatGoogleGenerativeAI:
    load_dotenv(Path(__file__).parent / ".env")
    anahtar = os.getenv("GOOGLE_API_KEY")
    if not anahtar:
        raise SystemExit(".env dosyasında GOOGLE_API_KEY yok (bkz. .env.example)")
    # vertexai=True: anahtar Agent Platform (Vertex AI) API'sine kısıtlı; express mode
    return ChatGoogleGenerativeAI(model=LLM_MODEL, vertexai=True, google_api_key=anahtar,
                                  temperature=temperature)
