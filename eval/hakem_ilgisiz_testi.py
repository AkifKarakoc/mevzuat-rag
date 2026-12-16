"""Hakem 'ilgisiz kaynak' ölçütünü güvenilir şekilde uyguluyor mu? (pertürbasyon testi)

Hakeme yeni bir ölçüt (ilgisiz_kaynaklar) eklendi. Kullanmadan önce sınıyoruz:
  1. Asıl cevaplar: hakem neleri ilgisiz buluyor? (elle kontrol edilir: yanlış alarm var mı?)
  2. Bozuk cevaplar: 10 cevaba, ilgisiz bir maddenin GERÇEK ilk cümlesi kaynağıyla eklenir.
     Eklenen madde "sisteme verilen kaynaklar"a da konur: bilgi doğru ve dayanaklı, yalnızca
     soruyla ilgisiz. Hakem onu ilgisiz_kaynaklar'a yazmalı (uydurma demesi beklenmez).
     - 5'i başka kanundan (kolay: kod ölçütü kanun_disi de yakalar)
     - 5'i aynı kanunun alakasız bir maddesinden (zor: yalnızca hakem yakalayabilir)

Kullanım:
    python eval/hakem_ilgisiz_testi.py                    # 44 asıl + 10 bozuk = ~54 çağrı
    python eval/hakem_ilgisiz_testi.py --onizle           # LLM çağırmadan eklenecek cümleleri göster
"""
import copy
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cevap_eval import HakemKarari, HakemOnbellegi, hakeme_sor  # noqa: E402
from embed import koleksiyon_al  # noqa: E402
from llm import llm_olustur  # noqa: E402
from paralel import paralel  # noqa: E402
from rag import kaynak_adi  # noqa: E402

KLASOR = Path(__file__).parent
DOSYA = KLASOR / "cevap_sonuclari" / "20261216-0000.jsonl"
SONUC = KLASOR / "hakem_ilgisiz_testi.json"

# Eklenecek ilgisiz maddeler. "baska": başka kanun; "ayni": aynı kanunun alakasız konusu.
EKLENECEK = {
    "4857": {"baska": "6698:9", "ayni": "4857:71"},   # KVKK yurt dışına aktarma / çalıştırma yaşı
    "6502": {"baska": "4857:68", "ayni": "6502:56"},  # İş K. ara dinlenmesi / garanti belgesi
    "6698": {"baska": "6502:56", "ayni": "6698:9"},   # TKHK garanti belgesi / yurt dışına aktarma
}
UYARI_SATIRI = "Bu bilgi genel niteliktedir"


def ilk_cumle(kol, kimlik: str) -> tuple[str, str]:
    kanun_no, madde = kimlik.split(":", 1)
    r = kol.get(where={"$and": [{"kanun_no": kanun_no}, {"madde": madde}, {"parca": 0}]},
                include=["documents", "metadatas"])
    meta, metin = r["metadatas"][0], r["documents"][0]
    govde = metin.split("\n", 1)[1]
    govde = re.sub(r"\s+", " ", govde.replace("\n", " "))
    # Baştaki "MADDE 9 –", "(Değişik:2/3/2024-7499/34 md.)", "(1)" gibi önekleri at
    govde = re.sub(r"^\s*(MADDE\s+\S+\s*[-–]\s*)?((\([^)]*\)|[a-zçğıöşü]\))\s*)*", "", govde,
                   flags=re.I)
    cumle = re.split(r"(?<=\.)\s", govde, maxsplit=1)[0].strip()
    return cumle, kaynak_adi(meta)


def boz(kol, kayit: dict, tur: str) -> dict | None:
    kanun = kayit["dogru_maddeler"][0].split(":")[0]
    if kanun not in EKLENECEK:  # ör. 1475: tek maddelik kanun, "aynı kanun" eklemesi yapılamaz
        return None
    hedef = EKLENECEK[kanun][tur]
    if hedef in kayit["dogru_maddeler"] or hedef in kayit["gosterilen_kaynaklar"]:
        return None
    cumle, kaynak = ilk_cumle(kol, hedef)
    ek = f"*   **Ek bilgi:** {cumle} [{kaynak}]\n\n"
    cevap = kayit["cevap"]
    i = cevap.find(UYARI_SATIRI)
    yeni = copy.deepcopy(kayit)
    yeni["cevap"] = (cevap[:i] + ek + cevap[i:]) if i != -1 else (cevap + "\n\n" + ek)
    yeni["verilen_maddeler"] = [*kayit["verilen_maddeler"], hedef]
    yeni.update(bozuk=True, tur=tur, eklenen=kaynak, eklenen_kimlik=hedef)
    return yeni


def duz(kaynak: str) -> str:
    """'TKHK m.56', '[TKHK m.56]', 'TKHK m. 56' -> 'tkhkm.56' (karşılaştırma için)."""
    return re.sub(r"[\s\[\]]", "", kaynak).lower()


def main():
    onizle = "--onizle" in sys.argv
    asil = [json.loads(s) for s in DOSYA.read_text(encoding="utf-8").splitlines()]
    kol = koleksiyon_al()

    cevapli = [k for k in asil if k["cevapli"]]
    bozuklar = []
    for tur in ("baska", "ayni"):  # her tür için eşit aralıklı 5 soru
        adaylar = [b for k in cevapli if (b := boz(kol, k, tur))]
        bozuklar += [adaylar[i * len(adaylar) // 5] for i in range(5)]
    for b in bozuklar:
        print(f"[{b['tur']:5}] +{b['eklenen']:12} {b['soru'][:60]}")
    if onizle:
        b = bozuklar[0]
        print("\nÖrnek bozuk cevap:\n" + b["cevap"])
        return

    hakem = llm_olustur().with_structured_output(HakemKarari)
    onbellek = HakemOnbellegi()
    hepsi = [copy.deepcopy(k) for k in asil] + bozuklar
    print(f"\n{len(hepsi)} cevap hakeme gidiyor")
    paralel(lambda k: hakeme_sor(hakem, kol, k, onbellek), hepsi,
            ilerleme=lambda n, i, _: print(f"  {n}/{len(hepsi)}", end="\r", flush=True))
    asil_h, bozuk_h = hepsi[:len(asil)], hepsi[len(asil):]

    print(f"\n\n=== Asıl {len(asil)} cevapta hakemin ilgisiz bulduğu kaynaklar ===")
    for k in asil_h:
        if k["hakem_ilgisiz"]:
            print(f"  {k['hakem_ilgisiz']}  {k['soru'][:60]}\n      {k['hakem_aciklama']}")
    print(f"Toplam: {sum(bool(k['hakem_ilgisiz']) for k in asil_h)}/{len(asil)} cevap")

    print(f"\n=== {len(bozuk_h)} bozuk cevap: eklenen kaynak ilgisiz olarak yakalandı mı? ===")
    for tur in ("baska", "ayni"):
        grup = [k for k in bozuk_h if k["tur"] == tur]
        yak = [k for k in grup if duz(k["eklenen"]) in map(duz, k["hakem_ilgisiz"])]
        print(f"{'Başka kanun' if tur == 'baska' else 'Aynı kanun '}: {len(yak)}/{len(grup)}")
    for k in bozuk_h:
        tamam = duz(k["eklenen"]) in map(duz, k["hakem_ilgisiz"])
        print(f"  {'✓' if tamam else '✗'} [{k['tur']}] +{k['eklenen']}: hakem ilgisiz={k['hakem_ilgisiz']}"
              f" dogru={k['hakem_dogru']} uydurma={k['hakem_uydurma']}  {k['soru'][:45]}")
    print(f"\nLLM çağrısı: {onbellek.cagri} (önbellekten {onbellek.isabet})")

    SONUC.write_text(json.dumps({
        "dosya": DOSYA.name,
        "asil": [{"soru": k["soru"], "ilgisiz": k["hakem_ilgisiz"], "dogru": k["hakem_dogru"],
                  "aciklama": k["hakem_aciklama"]} for k in asil_h if k["hakem_ilgisiz"]],
        "bozuk": [{"soru": k["soru"], "tur": k["tur"], "eklenen": k["eklenen"],
                   "ilgisiz": k["hakem_ilgisiz"], "dogru": k["hakem_dogru"],
                   "uydurma": k["hakem_uydurma"], "aciklama": k["hakem_aciklama"]} for k in bozuk_h],
    }, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Ayrıntılar: {SONUC.relative_to(KLASOR.parent)}")


if __name__ == "__main__":
    main()
