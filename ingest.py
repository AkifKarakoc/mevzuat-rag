"""Adım 2: PDF'leri okur, MADDE bazında parçalara (chunk) böler -> data/chunks.jsonl

Neden madde bazında? Kanunlarda anlam birimi "madde"dir. Sabit 500 karakterlik
parçalar bir maddeyi ortadan bölebilir; madde bazlı bölme hem daha anlamlı
parçalar verir hem de cevapta "İş Kanunu m.53" gibi kaynak göstermeyi sağlar.
"""
import json
import re
from pathlib import Path

from pypdf import PdfReader

from download import KANUNLAR

KOK = Path(__file__).parent
PDF_DIR = KOK / "data" / "pdf"
CIKTI = KOK / "data" / "chunks.jsonl"

MAX_KARAKTER = 1500  # bundan uzun maddeler alt parçalara bölünür
ORTUSME = 200        # alt parçalar arası örtüşme (overlap)

# "MADDE 12 –", "Madde 12-", "GEÇİCİ MADDE 3 –", "EK MADDE 1 –" gibi başlıkları yakalar.
# Mülga maddelerde tire olmayabilir: "Madde 87 (Mülga: ...)" -> tire yerine "(" da kabul.
MADDE_RE = re.compile(
    r"^\s*((?:GEÇİCİ|Geçici|EK|Ek)\s+)?(?:MADDE|Madde)\s+(\d+(?:/[A-Za-z])?)\s*(?:[-–—]|(?=\())",
    re.MULTILINE,
)

# PDF'lerin sonundaki ek tablolar ("4857 SAYILI KANUNA EK VE DEĞİŞİKLİK GETİREN ...")
# veya "(I) SAYILI CETVEL" gibi başlayabilir.
EK_TABLO_RE = re.compile(r"\n\s*(?:\d{4}|\([IVX\d]+\))\s+SAYILI\s")


def turkce_buyuk(s: str) -> str:
    # Python'da "i".upper() == "I" olur, Türkçede doğrusu "İ"
    return s.replace("i", "İ").upper()


def pdf_metni(yol: Path) -> str:
    reader = PdfReader(yol)
    metin = "\n".join(sayfa.extract_text() or "" for sayfa in reader.pages)
    metin = re.sub(r"[ \t]+", " ", metin)        # fazla boşlukları sadeleştir
    metin = re.sub(r"-\n(?=[a-zçğıöşü])", "", metin)  # satır sonu tirelemesini birleştir
    return metin


def baslik_dahil_bas(metin: str, bas: int) -> int:
    """Kanunlarda madde başlığı maddeden ÖNCEKİ satırdadır:
        Yıllık ücretli izin hakkı ve izin süreleri
        Madde 53 - ...
    Başlığı maddenin parçasına dahil etmek için başlangıcı bir satır geri çeker."""
    onceki = metin[:bas].rstrip()
    satir_bas = onceki.rfind("\n") + 1
    satir = onceki[satir_bas:].strip()
    # Başlıklar kısa olur ve noktalama ile bitmez; madde metni satırları genelde biter.
    if satir and len(satir) < 100 and not satir.endswith((".", ";", ":", ",", ")")):
        return satir_bas
    return bas


def maddelere_bol(metin: str):
    eslesmeler = list(MADDE_RE.finditer(metin))
    baslar = [baslik_dahil_bas(metin, m.start()) for m in eslesmeler]
    for i, m in enumerate(eslesmeler):
        bas = baslar[i]
        if i + 1 < len(eslesmeler):
            son = baslar[i + 1]
        else:  # son madde: varsa ek tablodan önce kes
            tablo = EK_TABLO_RE.search(metin, m.start())
            son = tablo.start() if tablo else len(metin)
        on_ek = turkce_buyuk((m.group(1) or "").strip())
        madde_no = f"{on_ek} {m.group(2)}".strip()
        yield madde_no, metin[bas:son].strip()


def uzunsa_bol(metin: str):
    if len(metin) <= MAX_KARAKTER:
        return [metin]
    parcalar, i = [], 0
    while i < len(metin):
        parcalar.append(metin[i:i + MAX_KARAKTER])
        i += MAX_KARAKTER - ORTUSME
    return parcalar


def main():
    toplam = 0
    with CIKTI.open("w", encoding="utf-8") as f:
        for no, ad in KANUNLAR.items():
            yol = PDF_DIR / f"{no}.pdf"
            if not yol.exists():
                print(f"[uyarı] {yol.name} yok, önce download.py çalıştır")
                continue
            metin = pdf_metni(yol)
            sayac = 0
            for madde_no, madde_metni in maddelere_bol(metin):
                for j, parca in enumerate(uzunsa_bol(madde_metni)):
                    kayit = {
                        "id": f"{no}-m{madde_no}-{j}",
                        "kanun_no": no,
                        "kanun_adi": ad,
                        "madde": madde_no,
                        "parca": j,
                        "metin": parca,
                    }
                    f.write(json.dumps(kayit, ensure_ascii=False) + "\n")
                    sayac += 1
            print(f"{ad}: {len(metin):,} karakter -> {sayac} parça")
            toplam += sayac
    print(f"\nToplam {toplam} parça -> {CIKTI.relative_to(KOK)}")


if __name__ == "__main__":
    main()
