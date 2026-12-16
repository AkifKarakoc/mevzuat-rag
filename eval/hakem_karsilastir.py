"""Grup hakemi, tek tek hakem kadar güvenilir mi? (Deneme)

Fikir: 44 cevabı tek tek değil, 5'erli gruplar halinde hakeme vermek: çağrı sayısı ve bekleme
~5 kat azalır. Ama hakem daha dikkatsiz olursa ölçümün değeri düşer; bunu ölçmeden kullanmayız.

Sorun: kayıtlı ölçümde hakem 44 cevabın hepsine "evet" demişti. Grup hakemi de hepsine "evet"
derse %100 uyum çıkar, ama bu "her şeye evet diyen hakem"den ayırt edilemez. Bu yüzden KASITLI
OLARAK BOZULMUŞ cevaplar ekliyoruz: bazı cevaplardaki bir süreyi 3 ile çarpıyoruz ("14 gün" ->
"42 gün"). İyi bir hakem bunları yakalamalı (dogru != evet ya da uydurma = true).

Ölçülenler:
  - Asıl cevaplarda tekli ve grup hakeminin uyumu
  - Bozuk cevapları yakalama oranı: tekli ve grup

Kullanım:
    python eval/hakem_karsilastir.py                       # varsayılan: 5'li grup, 10 bozuk cevap
    python eval/hakem_karsilastir.py --grup 5 --bozuk 10 --dosya eval/cevap_sonuclari/X.jsonl
Asıl cevapların tekli kararları dosyada kayıtlı olanlardır (yeniden sorulmaz).
"""
import copy
import json
import random
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cevap_eval import (DAKIKADA_ISTEK, GrupKarari, HakemKarari, HakemOnbellegi,  # noqa: E402
                        HizSiniri, hakeme_sor, hakeme_sor_grup)
from embed import koleksiyon_al  # noqa: E402
from llm import llm_olustur  # noqa: E402

KLASOR = Path(__file__).parent
VARSAYILAN = KLASOR / "cevap_sonuclari" / "20261216-0000.jsonl"
SONUC = KLASOR / "hakem_karsilastirma.json"

# "14 gün", "6 ay", "**24 hafta**", "270 saat": sayıyı 3 ile çarpacağız
SURE_RE = re.compile(r"(?<![\d.,/])(\d{1,3})(\s*(?:gün|hafta|ay|yıl|saat)\w*)")


def boz(kayit: dict) -> dict | None:
    m = SURE_RE.search(kayit["cevap"])
    if not m:
        return None
    yeni = copy.deepcopy(kayit)
    eski_ifade = m.group(0)
    yeni_ifade = f"{int(m.group(1)) * 3}{m.group(2)}"
    yeni["cevap"] = kayit["cevap"][:m.start()] + yeni_ifade + kayit["cevap"][m.end():]
    yeni.update(bozuk=True, bozulma=f"{eski_ifade} -> {yeni_ifade}")
    return yeni


def yakaladi(k: dict) -> bool:
    return k["hakem_dogru"] != "evet" or k["hakem_uydurma"]


def main():
    args = sys.argv[1:]
    grup = int(args[args.index("--grup") + 1]) if "--grup" in args else 5
    bozuk_sayi = int(args[args.index("--bozuk") + 1]) if "--bozuk" in args else 10
    dosya = Path(args[args.index("--dosya") + 1]) if "--dosya" in args else VARSAYILAN

    asil = [json.loads(s) for s in dosya.read_text(encoding="utf-8").splitlines()]
    assert all("hakem_dogru" in k for k in asil), "Dosyada tekli hakem kararları yok"
    for k in asil:
        k["bozuk"] = False

    # Bozulabilecek cevaplı sorulardan aralıklı seçim (hep baştaki İş Kanunu soruları olmasın)
    adaylar = [b for k in asil if k["cevapli"] and (b := boz(k))]
    n = min(bozuk_sayi, len(adaylar))
    bozuklar = [adaylar[i * len(adaylar) // n] for i in range(n)]  # eşit aralıklı
    print(f"{len(asil)} asıl cevap, {len(bozuklar)} bozuk cevap, {grup}'li grup\n")

    kol = koleksiyon_al()
    llm = llm_olustur()
    tekli_hakem = llm.with_structured_output(HakemKarari)
    grup_hakem = llm.with_structured_output(GrupKarari)
    sinir, onbellek = HizSiniri(DAKIKADA_ISTEK), HakemOnbellegi()

    print("Tekli hakem: bozuk cevaplar")
    tekli_bozuk = copy.deepcopy(bozuklar)
    for k in tekli_bozuk:
        hakeme_sor(tekli_hakem, kol, sinir, k, onbellek)
        print(f"  {'YAKALADI' if yakaladi(k) else 'kaçırdı '}  [{k['bozulma']}] {k['soru'][:55]}",
              flush=True)

    # Grup hakemi: asıl + bozuk karışık (sabit tohum: tekrarlanabilir); bozuklar gruplara dağılır
    hepsi = copy.deepcopy(asil) + copy.deepcopy(bozuklar)
    for i, k in enumerate(hepsi):
        k["sira"] = i
    random.Random(42).shuffle(hepsi)
    gruplar = [hepsi[i:i + grup] for i in range(0, len(hepsi), grup)]
    print(f"\nGrup hakemi: {len(gruplar)} çağrı")
    for i, g in enumerate(gruplar, 1):
        hakeme_sor_grup(grup_hakem, kol, sinir, g, onbellek)
        print(f"  grup {i}/{len(gruplar)} tamam", flush=True)
    hepsi.sort(key=lambda k: k["sira"])
    grup_asil, grup_bozuk = hepsi[:len(asil)], hepsi[len(asil):]

    # --- Rapor ---
    ayni_dogru = sum(a["hakem_dogru"] == g["hakem_dogru"] for a, g in zip(asil, grup_asil))
    ayni_uyd = sum(a["hakem_uydurma"] == g["hakem_uydurma"] for a, g in zip(asil, grup_asil))
    print(f"\n=== Asıl {len(asil)} cevap: tekli ve grup hakemi uyumu ===")
    print(f"dogru kararı aynı   : {ayni_dogru}/{len(asil)}")
    print(f"uydurma kararı aynı : {ayni_uyd}/{len(asil)}")
    for a, g in zip(asil, grup_asil):
        if (a["hakem_dogru"], a["hakem_uydurma"]) != (g["hakem_dogru"], g["hakem_uydurma"]):
            print(f"  tekli={a['hakem_dogru']}/{a['hakem_uydurma']}  "
                  f"grup={g['hakem_dogru']}/{g['hakem_uydurma']}  {a['soru'][:60]}\n"
                  f"      grup gerekçesi: {g['hakem_aciklama']}")
    t = sum(map(yakaladi, tekli_bozuk))
    g = sum(map(yakaladi, grup_bozuk))
    print(f"\n=== {len(bozuklar)} bozuk cevabı yakalama ===")
    print(f"Tekli hakem : {t}/{len(bozuklar)}")
    print(f"Grup hakemi : {g}/{len(bozuklar)}")
    for tk, gk in zip(tekli_bozuk, grup_bozuk):
        if not (yakaladi(tk) and yakaladi(gk)):
            print(f"  tekli={'✓' if yakaladi(tk) else '✗'} grup={'✓' if yakaladi(gk) else '✗'}  "
                  f"[{tk['bozulma']}] {tk['soru'][:55]}")
    print(f"\nLLM çağrısı: {onbellek.cagri} (önbellekten {onbellek.isabet})")

    SONUC.write_text(json.dumps({
        "dosya": dosya.name, "grup": grup,
        "asil_uyum_dogru": f"{ayni_dogru}/{len(asil)}", "asil_uyum_uydurma": f"{ayni_uyd}/{len(asil)}",
        "bozuk_tekli": f"{t}/{len(bozuklar)}", "bozuk_grup": f"{g}/{len(bozuklar)}",
        "bozuklar": [{"soru": a["soru"], "bozulma": a["bozulma"],
                      "tekli": [a["hakem_dogru"], a["hakem_uydurma"], a["hakem_aciklama"]],
                      "grup": [b["hakem_dogru"], b["hakem_uydurma"], b["hakem_aciklama"]]}
                     for a, b in zip(tekli_bozuk, grup_bozuk)],
        "asil_farklar": [{"soru": a["soru"], "tekli": [a["hakem_dogru"], a["hakem_uydurma"]],
                          "grup": [b["hakem_dogru"], b["hakem_uydurma"], b["hakem_aciklama"]]}
                         for a, b in zip(asil, grup_asil)
                         if (a["hakem_dogru"], a["hakem_uydurma"]) != (b["hakem_dogru"], b["hakem_uydurma"])],
    }, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Ayrıntılar: {SONUC.relative_to(KLASOR.parent)}")


if __name__ == "__main__":
    main()
