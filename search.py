"""Adım 4: Bir soruya en yakın kanun maddelerini bulur (RAG'deki "R": retrieval).

Kullanım:
    python search.py "yıllık izin kaç gün"   # tek soru
    python search.py -i                      # etkileşimli: model bir kez yüklenir, istediğin kadar sor
    python search.py                         # örnek sorularla dener
"""
import sys

# torch/sentence-transformers yüklemesi uzun sürebilir (özellikle kurulumdan sonraki ilk
# açılışta). Kullanıcı programın takıldığını sanmasın diye önce bunu yazdırıyoruz.
print("Kütüphaneler ve model yükleniyor (ilk açılışta 1-2 dakika sürebilir)...", flush=True)

from embed import koleksiyon_al, model_yukle  # noqa: E402

ORNEK_SORULAR = [
    "Yıllık ücretli izin kaç gündür?",
    "Aldığım ürün bozuk çıktı, ne yapabilirim?",
    "İnternetten aldığım ürünü kaç gün içinde iade edebilirim?",
    "Kişisel verilerim hangi durumlarda rızam olmadan işlenebilir?",
    "Kıdem tazminatı nasıl hesaplanır?",
    "İşveren fazla mesai ücretini ne kadar ödemek zorunda?",
]


ADAY_CARPANI = 4  # tekilleştirmeden sonra k sonuç kalsın diye k*4 parça çekilir


def ara(model, kol, soru: str, k: int = 5, tekillestir: bool = True):
    """Soruya en yakın k sonucu döndürür: (metadata, metin, benzerlik).

    tekillestir=True: Uzun maddeler birden çok parçaya bölündüğü için aynı madde ilk
    sonuçları kaplayabilir (ör. m.112'nin 3 parçası). Her maddeden yalnızca en yüksek
    skorlu parçası tutulur; böylece k sonucun hepsi farklı maddeler olur.
    """
    vektor = model.encode([soru], normalize_embeddings=True).tolist()
    n = min(k * ADAY_CARPANI if tekillestir else k, kol.count())
    sonuc = kol.query(query_embeddings=vektor, n_results=n)
    goruldu = set()
    for meta, metin, mesafe in zip(sonuc["metadatas"][0], sonuc["documents"][0], sonuc["distances"][0]):
        anahtar = (meta["kanun_no"], meta["madde"])
        if tekillestir and anahtar in goruldu:
            continue  # sonuçlar skora göre sıralı geldiği için ilk görülen en iyisidir
        goruldu.add(anahtar)
        yield meta, metin, 1 - mesafe  # cosine benzerliği = 1 - cosine mesafesi
        if len(goruldu) == k:
            return


RRF_K = 60  # RRF sabiti; literatürdeki standart değer


def ara_coklu(model, kol, sorgular: list[str], k: int = 5, birlestirme: str = "rrf"):
    """Birden çok sorguyla arar, sonuçları madde bazında birleştirir (query rewriting için).

    Sorgulardan biri her zaman kullanıcının orijinal sorusudur: yeniden yazım kötü olsa bile
    orijinal aramanın bulduğu maddeler kaybolmaz.

    birlestirme:
      "max": her maddenin sorgular arasındaki EN YÜKSEK benzerliği. Sorun: tek bir genel sorgu
             ("kişisel veriler ...") birçok maddeye yüksek skor verip sıralamaya hâkim olabiliyor.
      "rrf": Reciprocal Rank Fusion. Skor yerine SIRAYA bakar: puan = Σ 1/(RRF_K + sıra).
             Birçok sorguda üst sıralarda çıkan madde öne geçer.
    Döndürülen skor her durumda en yüksek cosine benzerliğidir (gösterim için); sıralama
    seçilen yönteme göredir.
    """
    vektorler = model.encode(sorgular, normalize_embeddings=True).tolist()
    sonuc = kol.query(query_embeddings=vektorler, n_results=min(k * ADAY_CARPANI, kol.count()))
    en_iyi, rrf = {}, {}  # (kanun_no, madde) -> (skor, meta, metin) / rrf puanı
    for metalar, metinler, mesafeler in zip(sonuc["metadatas"], sonuc["documents"], sonuc["distances"]):
        sira = 0
        goruldu = set()
        for meta, metin, mesafe in zip(metalar, metinler, mesafeler):
            anahtar = (meta["kanun_no"], meta["madde"])
            if anahtar in goruldu:  # bu sorguda maddenin daha iyi bir parçası zaten sayıldı
                continue
            goruldu.add(anahtar)
            sira += 1
            rrf[anahtar] = rrf.get(anahtar, 0) + 1 / (RRF_K + sira)
            if anahtar not in en_iyi or 1 - mesafe > en_iyi[anahtar][0]:
                en_iyi[anahtar] = (1 - mesafe, meta, metin)
    siralama = (lambda a: -rrf[a]) if birlestirme == "rrf" else (lambda a: -en_iyi[a][0])
    for anahtar in sorted(en_iyi, key=siralama)[:k]:
        skor, meta, metin = en_iyi[anahtar]
        yield meta, metin, skor


def ara_rerank(model, kol, reranker, soru: str, yazimlar: list[str], k: int = 5) -> list:
    """bge-m3 (+ yeniden yazımlar varsa RRF) ile ADAY_SAYISI aday bulur, reranker ile yeniden
    sıralar, en iyi k'yı döndürür: [(meta, metin, rerank_puani), ...]."""
    from rerank import ADAY_SAYISI
    adaylar = (list(ara_coklu(model, kol, [soru, *yazimlar], k=ADAY_SAYISI)) if yazimlar
               else list(ara(model, kol, soru, k=ADAY_SAYISI)))
    return reranker.sirala(soru, yazimlar, adaylar)[:k]


def yazdir(model, kol, soru: str):
    print(f"\n### {soru}")
    for meta, metin, skor in ara(model, kol, soru):
        baslik = (meta.get("baslik") or "(başlıksız)")[:60]
        parca = f" (parça {meta['parca'] + 1})" if meta["parca"] else ""
        print(f"  {skor:.3f}  {meta['kanun_adi'][:22]:22} m.{meta['madde']:<10} {baslik}{parca}")


def main():
    model, kol = model_yukle(), koleksiyon_al()
    args = sys.argv[1:]
    if args == ["-i"]:
        print("Hazır. Sorunu yaz (çıkmak için boş bırakıp Enter).")
        while soru := input("\nSoru> ").strip():
            yazdir(model, kol, soru)
    else:
        for soru in ([" ".join(args)] if args else ORNEK_SORULAR):
            yazdir(model, kol, soru)


if __name__ == "__main__":
    main()
