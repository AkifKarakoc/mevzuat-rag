"""Adım 1: Kanun PDF'lerini mevzuat.gov.tr'den indirir -> data/pdf/"""
from pathlib import Path

import requests

# Kanun numarası -> okunur ad. Yeni kanun eklemek için buraya satır ekle.
KANUNLAR = {
    "4857": "İş Kanunu",
    "6502": "Tüketicinin Korunması Hakkında Kanun",
    "6698": "Kişisel Verilerin Korunması Kanunu",
    # Eski İş Kanunu: 4857 ile yürürlükten kalktı, AMA kıdem tazminatını düzenleyen 14. maddesi
    # hâlâ yürürlükte (4857 m.120). Kıdem tazminatının hesabı yalnızca burada.
    "1475": "1475 sayılı İş Kanunu",
}

URL = "https://www.mevzuat.gov.tr/MevzuatMetin/1.5.{no}.pdf"
HEDEF = Path(__file__).parent / "data" / "pdf"


def main():
    HEDEF.mkdir(parents=True, exist_ok=True)
    for no, ad in KANUNLAR.items():
        dosya = HEDEF / f"{no}.pdf"
        if dosya.exists():
            print(f"[atla] {no} {ad} zaten var")
            continue
        r = requests.get(URL.format(no=no), headers={"User-Agent": "Mozilla/5.0"}, timeout=60)
        r.raise_for_status()
        dosya.write_bytes(r.content)
        print(f"[ok]   {no} {ad} ({len(r.content) // 1024} KB)")


if __name__ == "__main__":
    main()
