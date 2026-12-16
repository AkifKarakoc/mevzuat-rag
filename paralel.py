"""LLM çağrılarını paralel çalıştırmak için ortak yardımcı.

Neden? Bir LLM çağrısının süresinin neredeyse tamamı ağ ve sunucuda beklemek. Çağrıları
sırayla yapınca 88 çağrılık ölçüm ~9 dk sürüyordu (çağrılar arasında "dakikada 10 istek"
varsayımıyla 6 sn bekleniyordu). Ölçtük: 60 eşzamanlı küçük istekte hiç 429 gelmedi; o
varsayım yanlıştı. Aynı anda ESZAMANLI kadar çağrı göndermek süreyi kabaca o kadar kısaltır.

Thread'ler (iş parçacıkları) kullanılıyor: beklemenin çoğu ağ olduğu için Python'un GIL'i
sorun olmaz. Paylaşılan durum (önbellek dosyaları, embedding modeli, Chroma) kilitle korunur.
429 (hız sınırı) gelirse langchain-google-genai kendisi yeniden dener (max_retries=6).
"""
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed

ESZAMANLI = 8  # aynı anda en fazla kaç çağrı

# Yerel, paylaşılan kaynaklar (bge-m3 modeli, Chroma) için ortak kilit. Bunlar hızlı
# (soru başına ~0.1-0.5 sn), sırayla çalışmaları süreyi pek etkilemez ama thread
# güvenliği garanti olmadığı için aynı anda tek thread kullanır.
YEREL_KILIT = threading.Lock()


def paralel(fn, ogeler: list, eszamanli: int = ESZAMANLI, ilerleme=None) -> list:
    """fn'i her öğe için paralel çalıştırır; sonuçları GİRİŞ SIRASIYLA döndürür.
    ilerleme(n_biten, indeks, sonuc): her iş bittiğinde (bitiş sırasıyla) çağrılır.
    Bir iş hata verirse hata yükseltilir."""
    sonuclar = [None] * len(ogeler)
    with ThreadPoolExecutor(max_workers=eszamanli) as ex:
        isler = {ex.submit(fn, o): i for i, o in enumerate(ogeler)}
        for n, is_ in enumerate(as_completed(isler), 1):
            i = isler[is_]
            sonuclar[i] = is_.result()
            if ilerleme:
                ilerleme(n, i, sonuclar[i])
    return sonuclar
