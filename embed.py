"""Adım 3: Parçaları bge-m3 ile vektöre çevirir ve Chroma'ya yükler -> data/chroma/

Embedding: bir metni anlamını temsil eden sayı dizisine (bge-m3'te 1024 boyutlu)
çevirmek. Anlamca yakın metinlerin vektörleri de birbirine yakın olur; arama da
soru vektörüne en yakın parça vektörlerini bulmaktan ibarettir.
"""
import json
import os
import time
from pathlib import Path

# Modeller daha önce indirildiyse Hugging Face'i çevrimdışı moda al: açılışta internete
# gitmez, daha hızlı açılır. (Kütüphane import edilmeden ÖNCE ayarlanmalı.) İkisi de
# indirilmiş olmalı: biri eksikse çevrimdışı mod onun indirilmesini engellerdi.
_HUB = Path.home() / ".cache" / "huggingface" / "hub"
if all((_HUB / d).exists() for d in ("models--BAAI--bge-m3", "models--BAAI--bge-reranker-v2-m3")):
    os.environ.setdefault("HF_HUB_OFFLINE", "1")

import chromadb  # noqa: E402
from sentence_transformers import SentenceTransformer  # noqa: E402

KOK = Path(__file__).parent
CHUNKS = KOK / "data" / "chunks.jsonl"
CHROMA_DIR = KOK / "data" / "chroma"
KOLEKSIYON = "mevzuat"
MODEL_ADI = "BAAI/bge-m3"


def model_yukle() -> SentenceTransformer:
    model = SentenceTransformer(MODEL_ADI)  # ilk seferde ~2 GB indirir, sonra önbellekten
    model.max_seq_length = 1024  # parçalarımız en fazla 1500 karakter, bu yeterli
    return model


def koleksiyon_al(sifirla: bool = False):
    client = chromadb.PersistentClient(path=str(CHROMA_DIR))
    if sifirla and KOLEKSIYON in [c.name for c in client.list_collections()]:
        client.delete_collection(KOLEKSIYON)
    # cosine: vektörler arası açıya bakar; normalize edilmiş embedding'lerde standart seçim
    return client.get_or_create_collection(KOLEKSIYON, configuration={"hnsw": {"space": "cosine"}})


def main():
    kayitlar = [json.loads(l) for l in CHUNKS.open(encoding="utf-8")]
    print(f"{len(kayitlar)} parça okundu, model yükleniyor...")
    model = model_yukle()

    t0 = time.time()
    vektorler = model.encode(
        [k["metin"] for k in kayitlar],
        batch_size=8,
        normalize_embeddings=True,
        show_progress_bar=True,
    )
    print(f"Embedding süresi: {time.time() - t0:.0f} sn, boyut: {vektorler.shape}")

    kol = koleksiyon_al(sifirla=True)  # her çalıştırmada baştan kur (tekrar eklemeyi önler)
    kol.add(
        ids=[k["id"] for k in kayitlar],
        embeddings=vektorler.tolist(),
        documents=[k["metin"] for k in kayitlar],
        metadatas=[{"kanun_no": k["kanun_no"], "kanun_adi": k["kanun_adi"],
                    "madde": k["madde"], "baslik": k["baslik"], "parca": k["parca"],
                    # Chroma metadata'sı liste tutamaz; notları satır satır birleştiriyoruz.
                    # Notlar embedding'e girmez, sadece cevap üretirken LLM'e verilecek.
                    "notlar": "\n".join(k["notlar"])} for k in kayitlar],
    )
    print(f"Chroma'ya {kol.count()} kayıt yüklendi -> {CHROMA_DIR.relative_to(KOK)}")


if __name__ == "__main__":
    main()
