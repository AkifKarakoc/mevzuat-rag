"""Arama kalitesini test setiyle ölçer.

Kullanım:
    python eval/eval.py                      # ölç ve sonuçları yazdır
    python eval/eval.py --kaydet "açıklama"  # sonucu eval/gecmis.csv'ye de ekle
    python eval/eval.py --yeniden-yaz --rerank  # 20 aday + reranker (rerank.py)

Metrikler (sadece cevabı veride olan sorular üzerinden):
    recall@k : Doğru maddelerden en az biri ilk k sonuçta olan soruların oranı.
    MRR      : İlk doğru sonucun sırasının tersinin ortalaması (1. sıra=1, 2.=0.5, 3.=0.33...).
               Doğru madde ilk 10'da yoksa 0 sayılır. recall'dan farklı olarak sıralamayı da ölçer.

Cevabı veride OLMAYAN sorular için (dogru = []) en yüksek benzerlik skoru raporlanır:
ileride "bu skorun altındaysa cevap verme" eşiğini belirlemek için kullanılacak.
"""
import csv
import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from embed import koleksiyon_al, model_yukle  # noqa: E402
from search import ara, ara_coklu, ara_rerank  # noqa: E402

KLASOR = Path(__file__).parent
TEST_SETI = KLASOR / "test_seti.json"
GECMIS = KLASOR / "gecmis.csv"
K_DEGERLERI = (1, 3, 5)
MAKS_K = 10


def main():
    kaydet = "--kaydet" in sys.argv
    aciklama = sys.argv[sys.argv.index("--kaydet") + 1] if kaydet else ""

    # --yeniden-yaz: soruyu LLM ile hukuki terimlere çevirip orijinaliyle birlikte ara.
    # Yazımlar eval/sorgu_onbellek.json'da saklanır; ikinci çalıştırmada LLM çağrılmaz.
    yazici = None
    if "--yeniden-yaz" in sys.argv:
        from sorgu import SorguYazici
        yazici = SorguYazici()

    reranker = None
    if "--rerank" in sys.argv:
        from rerank import Reranker
        reranker = Reranker(kalici_onbellek=True)

    sorular = json.loads(TEST_SETI.read_text(encoding="utf-8"))
    model, kol = model_yukle(), koleksiyon_al()

    # Yeniden yazımlar (LLM çağrısı) önce, paralel olarak; önbellekte olanlar anında gelir
    if yazici:
        from paralel import paralel
        yazim_listesi = paralel(yazici.yaz, [s["soru"] for s in sorular])

    cevapli, cevapsiz, yazim_haritasi = [], [], {}
    for n, s in enumerate(sorular):
        yazimlar = yazim_listesi[n] if yazici else []
        if reranker:
            sonuclar = ara_rerank(model, kol, reranker, s["soru"], yazimlar, k=MAKS_K)
        elif yazimlar:
            sonuclar = list(ara_coklu(model, kol, [s["soru"], *yazimlar], k=MAKS_K))
        else:
            sonuclar = list(ara(model, kol, s["soru"], k=MAKS_K))
        yazim_haritasi[s["soru"]] = yazimlar
        bulunan = [f"{m['kanun_no']}:{m['madde']}" for m, _, _ in sonuclar]
        skorlar = [skor for _, _, skor in sonuclar]
        if not s["dogru"]:
            cevapsiz.append((s, bulunan[0], skorlar[0]))
            continue
        sira = next((i + 1 for i, b in enumerate(bulunan) if b in s["dogru"]), None)
        cevapli.append((s, sira, bulunan, skorlar))

    n = len(cevapli)
    recall = {k: sum(1 for _, sira, _, _ in cevapli if sira and sira <= k) / n for k in K_DEGERLERI}
    mrr = sum(1 / sira for _, sira, _, _ in cevapli if sira) / n

    print(f"\n=== {n} cevaplı soru ===")
    for k in K_DEGERLERI:
        print(f"recall@{k}: {recall[k]:.0%}")
    print(f"MRR:      {mrr:.3f}")

    print("\n--- İlk 5'te doğru madde OLMAYAN veya 1. sırada olmayan sorular ---")
    for s, sira, bulunan, skorlar in cevapli:
        if sira != 1:
            durum = f"{sira}. sırada" if sira else "ilk 10'da YOK"
            print(f"[{durum}] {s['soru']}")
            if yazim_haritasi[s["soru"]]:
                print(f"    yeniden yazım: {yazim_haritasi[s['soru']]}")
            print(f"    beklenen: {s['dogru']}  bulunan ilk 3: {bulunan[:3]}")

    ilk_skorlar = sorted(skorlar[0] for _, _, _, skorlar in cevapli)
    print("\n--- Cevabı veride olmayan sorular (en yüksek skor) ---")
    for s, ilk, skor in cevapsiz:
        print(f"  {skor:.3f}  {s['soru']}  (getirdiği: {ilk})")
    print(f"  Karşılaştırma: cevaplı sorularda en yüksek skor min={ilk_skorlar[0]:.3f}, "
          f"medyan={ilk_skorlar[len(ilk_skorlar) // 2]:.3f}")

    if kaydet:
        yeni = not GECMIS.exists()
        with GECMIS.open("a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if yeni:
                w.writerow(["tarih", "aciklama", "soru_sayisi", "recall@1", "recall@3", "recall@5", "mrr"])
            w.writerow([dt.date.today().isoformat(), aciklama, n,
                        f"{recall[1]:.3f}", f"{recall[3]:.3f}", f"{recall[5]:.3f}", f"{mrr:.3f}"])
        print(f"\nSonuç {GECMIS.relative_to(KLASOR.parent)} dosyasına eklendi.")


if __name__ == "__main__":
    main()
