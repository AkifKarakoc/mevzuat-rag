"""Reranking: aramanın bulduğu adayları, soruyla BİRLİKTE okuyan bir modelle yeniden puanlar.

bge-m3 (bi-encoder) soruyu ve maddeyi AYRI AYRI vektöre çevirip benzerliğe bakar: hızlıdır,
madde vektörleri önceden hesaplanır. Reranker (cross-encoder) ise soru + madde çiftini tek
metin olarak okur ve "bu madde bu soruyla ne kadar ilgili?" puanı (0-1) verir: daha isabetli
olması beklenir ama her çift ayrı hesaplanır. Bu yüzden iki aşama:
    bge-m3 + RRF ile ADAY_SAYISI aday -> reranker puanı -> en iyi k

Ölçtük (CPU, 12 thread): çift başına ~0.3 sn; 20 aday ~6 sn, 10 aday ~3 sn.
Puanlar önbelleğe alınır: ölçümde adaylar her çalıştırmada aynı olduğu için ikinci
çalıştırmadan itibaren reranking anında biter.
"""
import hashlib
import json
import os
import threading
from pathlib import Path

RERANK_MODEL = "BAAI/bge-reranker-v2-m3"  # bge-m3 ailesinden, çok dilli; ~2 GB
ADAY_SAYISI = 20
# En iyi 5'ten puanı bunun altındakiler LLM'e verilmez. Seçim (test setinde, soru + yazımlarla):
# doğru maddelerin en düşük puanı 0.232, diğer adayların %44'ü < 0.1. Eşik, en düşük doğru
# puanın yarısının da altında seçildi (pay bırakmak, test setine fazla uydurmamak için).
# 0.2 daha çok eler ama faydalı yan bilgileri de keser (ör. fiyat etiketi sorusunda m.77 cezası: 0.13).
RERANK_ESIK = 0.1
ONBELLEK = Path(__file__).parent / "eval" / "rerank_onbellek.json"


def sorgu_metni(soru: str, yazimlar: list[str]) -> str:
    return f"{soru} ({'; '.join(yazimlar)})" if yazimlar else soru


class Reranker:
    def __init__(self, kalici_onbellek: bool = False):
        """kalici_onbellek=True yalnızca ölçümde: test soruları dosyaya yazılır.
        rag.py'de False: kullanıcının soruları diske ve git'e yazılmaz."""
        import torch
        from sentence_transformers import CrossEncoder
        # Varsayılan thread sayısı çekirdeklerin yarısı; hepsini kullanmak ~%40 hızlandırdı
        torch.set_num_threads(os.cpu_count() or 4)
        # Parçalarımız en fazla ~400 token; 512 yeterli (uzun dizi = yavaş)
        self.model = CrossEncoder(RERANK_MODEL, max_length=512)
        self.kalici = kalici_onbellek
        self.onbellek = (json.loads(ONBELLEK.read_text(encoding="utf-8"))
                         if kalici_onbellek and ONBELLEK.exists() else {})
        self._kilit = threading.Lock()

    @staticmethod
    def _anahtar(soru: str, metin: str) -> str:
        return hashlib.sha256(f"{RERANK_MODEL}\x1f{soru}\x1f{metin}".encode("utf-8")).hexdigest()

    def puanla(self, soru: str, metinler: list[str]) -> list[float]:
        anahtarlar = [self._anahtar(soru, m) for m in metinler]
        with self._kilit:
            eksik = [i for i, a in enumerate(anahtarlar) if a not in self.onbellek]
            if eksik:
                # Küçük batch: kısa ve uzun parçalar aynı batch'te dolgu (padding) israfı yapmasın
                puanlar = self.model.predict([(soru, metinler[i]) for i in eksik], batch_size=4)
                for i, p in zip(eksik, puanlar):
                    self.onbellek[anahtarlar[i]] = round(float(p), 6)
                if self.kalici:
                    ONBELLEK.write_text(json.dumps(self.onbellek, indent=0), encoding="utf-8")
            return [self.onbellek[a] for a in anahtarlar]

    def sirala(self, soru: str, yazimlar: list[str], adaylar: list) -> list:
        """adaylar: [(meta, metin, cosine), ...] -> [(meta, metin, rerank_puani), ...] puana göre.

        Reranker'a soru, yeniden yazımlarla (hukuki terimlerle) birlikte verilir. Ölçtük:
          yalnızca orijinal soru : recall@1 %76, MRR 0.846 (RRF'nin %93 / 0.959'undan KÖTÜ)
          soru + yeniden yazımlar: recall@1 %100, MRR 1.000
        Günlük dildeki soru ("buzdolabı arızalı") ile kanun dili ("ayıplı mal") arasındaki köprü
        aramada olduğu gibi reranker için de gerekli."""
        puanlar = self.puanla(sorgu_metni(soru, yazimlar), [metin for _, metin, _ in adaylar])
        sirali = sorted(zip(puanlar, adaylar), key=lambda x: -x[0])
        return [(meta, metin, puan) for puan, (meta, metin, _) in sirali]
