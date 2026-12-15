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


GOVDE_MIN_PUNTO = 11.5  # kanun metni 12 punto; dipnotlar 11 punto italik, dipnot işaretleri 7-8 punto


def _punto(cm, tm, font_boyutu) -> float:
    # Gerçek yazı boyutu = font boyutu x metin matrisi ölçeği x sayfa (cm) ölçeği
    return font_boyutu * abs(tm[3] or 1) * abs(cm[3] or 1)


DIPNOT_NO_MAKS_PUNTO = 9.0  # dipnot numaraları 6.5-8 punto

# Metin içindeki dipnot işaretleri, kanun metninde şu yer tutucuyla işaretlenir: "aykırılık⟦34⟧"
ISARET_RE = re.compile(r"⟦(\d+)⟧")


def sayfa_ayristir(sayfa, dipnotlar: dict, durum: dict) -> str:
    """Sayfayı kanun metni ve dipnotlar olarak ikiye ayırır.

    Dipnotları regex'le tahmin etmek yerine PDF'in kendi bilgisini kullanıyoruz:
    pypdf her metin parçası için yazı boyutunu ve fontu veriyor.
      - 12 punto düz yazı          -> kanun metni
      - 7-8 punto rakam (metinde)  -> dipnot işareti, metne ⟦n⟧ olarak konur
      - 7-8 punto rakam (sayfa altı) + 11 punto italik -> n numaralı dipnotun metni
    Dönüş: işaretli kanun metni. Dipnotlar `dipnotlar` sözlüğüne {numara: metin} eklenir.
    `durum` sayfalar arası taşınır (bir dipnot sonraki sayfada devam edebilir).
    """
    govde = []
    bekleyen = None  # son düz küçük rakam: (govde'deki yeri, numara, y konumu)

    def dipnot_baslat(no):
        durum["aktif"] = no
        dipnotlar[no] = ""

    def ziyaretci(text, cm, tm, font_dict, font_size):
        nonlocal bekleyen
        if not text.strip():
            govde.append(text)
            if durum["aktif"]:
                dipnotlar[durum["aktif"]] += " "
            return
        italik = "Italic" in (font_dict or {}).get("/BaseFont", "")
        punto = _punto(cm, tm, font_size)
        rakam = text.strip().isdigit()

        y = tm[5] * abs(cm[3] or 1) + cm[5]

        if punto >= GOVDE_MIN_PUNTO and not italik:          # kanun metni
            govde.append(text)
            bekleyen = None
        elif punto < DIPNOT_NO_MAKS_PUNTO and rakam:
            if italik:                                       # italik küçük rakam: kesin dipnot no
                dipnot_baslat(text.strip())
                bekleyen = None
            else:  # düz küçük rakam: metin içi işaret mi, dipnot no mu? Şimdilik işaret say.
                govde.append(f"⟦{text.strip()}⟧")
                bekleyen = (len(govde) - 1, text.strip(), y)
        elif italik and punto < GOVDE_MIN_PUNTO:             # dipnot metni
            # Düz küçük rakamdan hemen sonra AYNI SATIRDA dipnot metni geliyorsa o rakam
            # dipnot numarasıydı (ölçülen fark 3.5-4 punto). Metin içi işaretle sayfa altı
            # dipnot arasında ise 30+ punto var.
            if bekleyen and abs(bekleyen[2] - y) < 10:
                govde[bekleyen[0]] = ""
                dipnot_baslat(bekleyen[1])
            bekleyen = None
            if durum["aktif"]:
                dipnotlar[durum["aktif"]] += text
            else:
                durum.setdefault("sahipsiz", []).append(text)
        # geri kalanı (ör. ek tablodaki 12 punto italik açıklama) atılır

    sayfa.extract_text(visitor_text=ziyaretci)
    return "".join(govde)


def pdf_metni(yol: Path):
    """PDF'i okur. Dönüş: (işaretli kanun metni, {dipnot_no: dipnot metni})"""
    reader = PdfReader(yol)
    dipnotlar, durum = {}, {"aktif": None}
    metin = "\n".join(sayfa_ayristir(sayfa, dipnotlar, durum) for sayfa in reader.pages)
    metin = re.sub(r"[ \t]+", " ", metin)        # fazla boşlukları sadeleştir
    metin = re.sub(r"-\n(?=[a-zçğıöşü])", "", metin)  # satır sonu tirelemesini birleştir
    metin = re.sub(r"\n[ \t]*(?=\n)", "", metin)  # dipnotlardan kalan boş satırları sil
    dipnotlar = {no: " ".join(t.split()) for no, t in dipnotlar.items()}
    if durum.get("sahipsiz"):
        print(f"[uyarı] {yol.name}: numarasız dipnot metni: {''.join(durum['sahipsiz'])[:80]!r}")
    return metin, dipnotlar


def isareti_coz(isaret: str, mevcut: dict) -> list:
    """Yan yana dipnot işaretleri PDF'ten tek parça gelebilir: "252627" -> 25, 26, 27.
    Dipnotlar ardışık numaralı olduğu için, mevcut numaralarla ardışık bir bölünme ararız."""
    if isaret in mevcut:
        return [isaret]
    for i in range(1, len(isaret)):
        dizi, kalan = [isaret[:i]], isaret[i:]
        if dizi[0] not in mevcut:
            continue
        while kalan:
            sonraki = str(int(dizi[-1]) + 1)
            if not (kalan.startswith(sonraki) and sonraki in mevcut):
                break
            dizi.append(sonraki)
            kalan = kalan[len(sonraki):]
        if not kalan:
            return dizi
    return []  # çözülemedi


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
    """Uzun metni MAX_KARAKTER'lik parçalara böler. Kelimenin ortasından kesmemek için
    pencerenin ikinci yarısında sırasıyla fıkra başı "(n)", cümle sonu, boşluk arar."""
    if len(metin) <= MAX_KARAKTER:
        return [metin]
    parcalar, bas = [], 0
    while len(metin) - bas > MAX_KARAKTER:
        pencere = metin[bas:bas + MAX_KARAKTER]
        kes = bas + MAX_KARAKTER  # hiçbir sınır bulunamazsa
        for desen, kayma in (("\n(", 0), (". ", 1), (" ", 0)):
            i = pencere.rfind(desen, MAX_KARAKTER // 2)
            if i != -1:
                kes = bas + i + kayma
                break
        parcalar.append(metin[bas:kes].strip())
        # Örtüşme: kesimden ORTUSME karakter geri git, bir sonraki kelime başına hizala
        hedef = kes - ORTUSME
        j = metin.find(" ", hedef, kes)
        bas = j + 1 if j != -1 else hedef
    parcalar.append(metin[bas:].strip())
    return parcalar


def baslik_ayir(madde_metni: str):
    """'Deneme süreli iş sözleşmesi\\nMadde 15 - ...' -> ('Deneme süreli iş sözleşmesi', 'Madde 15 - ...')"""
    ilk, _, geri = madde_metni.partition("\n")
    if MADDE_RE.match(ilk):  # başlıksız madde
        return "", madde_metni
    return ilk.strip(), geri.strip()


def madde_adi(madde_no: str) -> str:
    for on_ek, ad in (("GEÇİCİ ", "Geçici Madde "), ("EK ", "Ek Madde ")):
        if madde_no.startswith(on_ek):
            return ad + madde_no[len(on_ek):]
    return "Madde " + madde_no


def baglam_etiketi(kanun_adi: str, madde_no: str, baslik: str) -> str:
    """Her parçanın başına eklenen etiket (contextual chunk header).
    Alt parçalar böylece hangi kanunun hangi maddesine ait olduklarını 'bilir':
        [Tüketicinin Korunması Hakkında Kanun - Madde 48: Mesafeli sözleşmeler]"""
    etiket = f"{kanun_adi} - {madde_adi(madde_no)}"
    return f"[{etiket}: {baslik}]" if baslik else f"[{etiket}]"


def main():
    toplam = 0
    with CIKTI.open("w", encoding="utf-8") as f:
        for no, ad in KANUNLAR.items():
            yol = PDF_DIR / f"{no}.pdf"
            if not yol.exists():
                print(f"[uyarı] {yol.name} yok, önce download.py çalıştır")
                continue
            metin, dipnotlar = pdf_metni(yol)
            sayac, bagli, cozulemeyen = 0, set(), []
            for madde_no, madde_metni in maddelere_bol(metin):
                # Maddedeki dipnot işaretlerini topla, notları bağla, işaretleri metinden sil
                notlar = []
                for isaret in ISARET_RE.findall(madde_metni):
                    numaralar = isareti_coz(isaret, dipnotlar)
                    if not numaralar:
                        cozulemeyen.append(f"m.{madde_no}:{isaret}")
                    for n in numaralar:
                        if n not in bagli:
                            notlar.append(f"[{n}] {dipnotlar[n]}")
                            bagli.add(n)
                madde_metni = ISARET_RE.sub("", madde_metni)

                baslik, govde = baslik_ayir(madde_metni)
                etiket = baglam_etiketi(ad, madde_no, baslik)
                for j, parca in enumerate(uzunsa_bol(govde)):
                    kayit = {
                        "id": f"{no}-m{madde_no}-{j}",
                        "kanun_no": no,
                        "kanun_adi": ad,
                        "madde": madde_no,
                        "baslik": baslik,
                        "parca": j,
                        "metin": f"{etiket}\n{parca}",
                        # Dipnotlar embedding'e girmez (aramayı bozmasın) ama cevap üretirken
                        # LLM'e verilir: değişiklik geçmişi, Anayasa Mahkemesi iptal kararları vb.
                        "notlar": notlar,
                    }
                    f.write(json.dumps(kayit, ensure_ascii=False) + "\n")
                    sayac += 1
            yetim = sorted(set(dipnotlar) - bagli, key=int)
            print(f"{ad}: {len(metin):,} karakter -> {sayac} parça | "
                  f"{len(dipnotlar)} dipnot, {len(bagli)} bağlandı"
                  + (f", bağlanamayan: {yetim}" if yetim else "")
                  + (f", çözülemeyen işaret: {cozulemeyen}" if cozulemeyen else ""))
            toplam += sayac
    print(f"\nToplam {toplam} parça -> {CIKTI.relative_to(KOK)}")


if __name__ == "__main__":
    main()
