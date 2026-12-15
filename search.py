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
