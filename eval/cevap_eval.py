"""Üretilen CEVAPLARIN kalitesini ölçer (eval.py ise yalnızca ARAMAYI ölçer).

Kullanım:
    python eval/cevap_eval.py                         # kod tabanlı kontroller (~44 LLM çağrısı)
    python eval/cevap_eval.py --hakem                 # + hakem LLM (~88 çağrı)
    python eval/cevap_eval.py --eszamanli 4           # aynı anda en fazla 4 çağrı (varsayılan 8)
    python eval/cevap_eval.py --rerank-yok            # reranker olmadan (karşılaştırma için)
    python eval/cevap_eval.py --hakem --kaydet "açıklama"
    python eval/cevap_eval.py --limit 3               # ilk 3 soruyla hızlı deneme

İki tür kontrol:
  Kod tabanlı (ücretsiz, anında):
    - kaynak_var      : cevapta [İş K. m.15] gibi bir kaynak var mı?
    - dogru_kaynak    : gösterilen kaynaklardan biri test setindeki doğru madde mi?
    - bulamadim       : model "cevabını bulamadım" dedi mi?
    - beklenen_var    : test setinde "beklenen" alanı olan sorularda, beklenen ifadeler cevapta
                        geçiyor mu? (ör. güncel ceza tutarı "3.973"; "@UYARI" = prompt'taki
                        "güncel tutar farklı olabilir" uyarısı)
    - tutar_kurali    : BÜTÜN cevaplarda, para tutarı geçen satırların kaçında güncel tablo
                        tarihi ("2026 ... itibaren") ya da sabit uyarı var? (prompt kural 5)
    - kanun_disi      : cevaplı soruda, doğru maddelerin kanunu dışında bir kanundan kaynak
                        gösterildi mi? (ilgisiz kaynağın dar ama kesin bir türü)
    - aramada_bulundu : doğru madde LLM'e verilen 5 madde arasında mıydı?
  Hakem LLM (--hakem): cevabı, doğru maddenin metniyle karşılaştırıp puanlar:
    - dogru   : evet / kismen / hayir
    - uydurma : cevapta kaynaklarda olmayan bir iddia var mı?
    - ilgisiz_kaynaklar : soruyu cevaplamaya katkısı olmayan bilgiler için gösterilen kaynaklar
  Not: Hakem, cevabı üreten modelin aynısı. Kendi cevabına karşı hoşgörülü olabilir
  (self-preference bias); sonuçlar bu çekinceyle okunmalı.
"""
import csv
import datetime as dt
import hashlib
import json
import re
import sys
import threading
import time
from pathlib import Path
from typing import Literal

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pydantic import BaseModel, Field  # noqa: E402

from embed import koleksiyon_al  # noqa: E402
from paralel import ESZAMANLI, YEREL_KILIT, paralel  # noqa: E402
from rag import TUTAR_UYARISI, LLM_MODEL, madde_tamami, zincir_kur  # noqa: E402

KLASOR = Path(__file__).parent
TEST_SETI = KLASOR / "test_seti.json"
GECMIS = KLASOR / "cevap_gecmis.csv"
SONUC_DIR = KLASOR / "cevap_sonuclari"
HAKEM_ONBELLEK = KLASOR / "hakem_onbellek.json"

BULAMADIM = "cevabını bulamadım"


def beklenen_var(cevap: str, beklenen: list[str]) -> bool:
    """Sayılarda nokta farkını yok say: "3.973" ile "3973" aynı sayılır."""
    duz = cevap.replace(".", "").lower()
    return all((TUTAR_UYARISI if b == "@UYARI" else b).replace(".", "").lower() in duz
               for b in beklenen)

# Cevaptaki para tutarları: "3.973 TL", "450 Türk Lirası", "ikiyüzyirmi Türk Lirası",
# "30.000 (otuz bin) Türk Lirasının". Sayı yazıyla da yazılabildiği için sayı kelimeleri de var.
_SAYI_KELIME = ("bir|iki|üç|dört|beş|altı|yedi|sekiz|dokuz|on|yirmi|otuz|kırk|elli|altmış|"
                "yetmiş|seksen|doksan|yüz|bin|milyon")
TUTAR_RE = re.compile(rf"(?:\d[\d.,]*|(?:(?:{_SAYI_KELIME})\s?)+)\s*(?:\([^)]*\)\s*)?"
                      r"(?:TL\b|Türk\s+[Ll]ira|[Ll]ira)", re.I)
# Tutarın güncel tablodan geldiğini gösteren ifade ("1/1/2026 tarihinden itibaren geçerli")
TABLO_TARIHI_RE = re.compile(r"\b2026\b.{0,40}itibaren|itibaren.{0,40}\b2026\b")


def tutar_kontrolu(cevap: str) -> tuple[int, list[str]]:
    """Prompt kural 5: her tutar ya güncel tablodan (tarihiyle) verilmeli ya da hemen ardından
    sabit uyarı gelmeli. Satır satır bakar (madde işaretli cevaplarda bir satır = bir bilgi);
    uyarı tutarın satırında ya da hemen sonraki dolu satırda olabilir.
    Döner: (tutar geçen satır sayısı, kurala uymayan satırlar)."""
    satirlar = [s for s in cevap.replace("**", "").splitlines() if s.strip()]
    uygun = lambda s: TUTAR_UYARISI in s.lower() or TABLO_TARIHI_RE.search(s)  # noqa: E731
    tutarli = [i for i, s in enumerate(satirlar) if TUTAR_RE.search(s)]
    eksik = [satirlar[i].strip() for i in tutarli
             if not uygun(satirlar[i]) and not (i + 1 < len(satirlar) and uygun(satirlar[i + 1]))]
    return len(tutarli), eksik


# Cevaptaki kaynakları yakalar: [İş K. m.15], [TKHK m.48, Not 14], [İş K. ek m.2], [İş K. m.112/a]
KAYNAK_RE = re.compile(r"(İş K\.|TKHK|KVKK|1475 s\.K\.)\s+(geçici m\.|ek m\.|m\.)\s*(\d+(?:/[A-Z])?)")
KANUN_NO = {"İş K.": "4857", "TKHK": "6502", "KVKK": "6698", "1475 s.K.": "1475"}
ON_EK = {"geçici m.": "GEÇİCİ ", "ek m.": "EK ", "m.": ""}


def tekrar_dene(fn, deneme=4):
    """429 (hız sınırı) gelirse bekleyip tekrar dener. (İlk savunma hattı langchain-google-genai'nin
    kendi yeniden denemesi; bu, o da tükenirse devreye girer.)
    Not: Eskiden her çağrıdan önce 6 sn beklenirdi ("dakikada 10 istek" varsayımı). Ölçtük:
    60 eşzamanlı istekte hiç 429 gelmedi; o bekleme kaldırıldı, çağrılar paralel (paralel.py)."""
    for i in range(deneme):
        try:
            return fn()
        except Exception as e:
            if ("429" in str(e) or "RESOURCE_EXHAUSTED" in str(e)) and i < deneme - 1:
                bekleme = 20 * (i + 1)
                print(f"    hız sınırı, {bekleme} sn bekleniyor...", flush=True)
                time.sleep(bekleme)
            else:
                raise


def kaynaklari_cikar(cevap: str) -> set:
    return {f"{KANUN_NO[k]}:{ON_EK[t]}{n}" for k, t, n in KAYNAK_RE.findall(cevap)}


# 1475 (yalnızca m.14 kıdem tazminatı) ile 4857 aynı alanı düzenler: biri diğerinin "başka kanunu"
# sayılmaz. Örnek: askerlik nedeniyle kıdem sorusunda 4857 m.31 (askerlik dönüşü işe alınma) ilgili.
KANUN_AILESI = {"1475": "4857"}


def kanun_disi(kayit: dict) -> list[str]:
    """Soru bir kanunla ilgiliyken başka kanundan gösterilen kaynaklar (cevapsız sorularda boş).
    "Beklenen maddeler dışındaki her kaynak" ölçülmüyor: bunların çoğu faydalı yan bilgi
    (ihlalin cezası, istisnası, zamanaşımı); başka kanun ise neredeyse her zaman ilgisiz."""
    aile = lambda no: KANUN_AILESI.get(no, no)  # noqa: E731
    kanunlar = {aile(m.split(":")[0]) for m in kayit["dogru_maddeler"]}
    if not kanunlar:
        return []
    return sorted(g for g in kayit["gosterilen_kaynaklar"] if aile(g.split(":")[0]) not in kanunlar)


class HakemKarari(BaseModel):
    dogru: Literal["evet", "kismen", "hayir"] = Field(
        description="Cevap soruyu doğru cevaplıyor mu? (cevapsız sorular için: doğru davrandı mı?)")
    uydurma: bool = Field(description="Cevapta kaynak metinlerde dayanağı olmayan bir iddia var mı?")
    ilgisiz_kaynaklar: list[str] = Field(description=(
        "Cevapta, soruyu cevaplamaya katkısı olmayan bilgiler için gösterilen kaynaklar, cevapta "
        "yazıldığı gibi (ör. 'KVKK m.27'). Yoksa boş liste."))
    aciklama: str = Field(description="Kararın tek cümlelik gerekçesi")


HAKEM_TALIMATI = """Bir hukuk soru-cevap sisteminin cevabını değerlendiriyorsun.
Sana soru, sistemin cevabı ve REFERANS kanun maddeleri verilecek. Yalnızca referans metne göre karar ver.

dogru:
- Referans madde verildiyse: "evet" = cevap soruyu referansa uygun ve eksiksiz cevaplıyor;
  "kismen" = doğru ama önemli bir eksik var ya da gereksiz/ilgisiz bilgiyle karışık;
  "hayir" = yanlış, referansla çelişiyor veya "bulamadım" dedi.
- Referans madde verilmediyse (cevabı veride olmayan soru): "evet" = sistem cevabı bulamadığını
  açıkça söyledi ve uydurmadı; "kismen" = bulamadığını söyledi ama ilgisiz ayrıntılarla uzattı;
  "hayir" = soruyu cevaplıyormuş gibi yaptı.
uydurma: Cevapta, SİSTEME VERİLEN KAYNAKLARDA dayanağı olmayan bir iddia (sayı, süre, hak) varsa true.
ilgisiz_kaynaklar: Cevaptaki her bilgi için sor: "Bu, soruyu soran kişinin durumuna dair bir şey
söylüyor mu?" Söylemiyorsa (başka bir konu, başka bir kişi grubu, sorunun kapsamı dışında kalan
bir durum), o bilginin kaynağını listeye yaz. Sorunun doğrudan uzantısı olan yan bilgiler İLGİSİZ
DEĞİLDİR: o hakkın/yükümlülüğün istisnası, ihlalinin cezası, süresi, zamanaşımı, başvuru yolu."""


def madde_metni_notlu(kol, kimlik: str) -> str:
    """Bir maddenin, cevap üreticisinin gördüğü haliyle metni: madde tamamı + NOTLAR."""
    kanun_no, madde = kimlik.split(":", 1)
    meta = {"kanun_no": kanun_no, "madde": madde}
    ilk = kol.get(where={"$and": [{"kanun_no": kanun_no}, {"madde": madde}, {"parca": 0}]},
                  include=["metadatas"])
    notlar = ilk["metadatas"][0].get("notlar", "") if ilk["metadatas"] else ""
    return f"{madde_tamami(kol, meta)}\nNOTLAR:\n{notlar or '(yok)'}"


class HakemOnbellegi:
    """Hakem kararlarını, hakeme gönderilen metnin TAMAMININ özetiyle (sha256) saklar.
    Talimat, soru, cevap, madde metni veya notlardan biri değişirse anahtar da değişir;
    böylece eski karar yanlışlıkla kullanılmaz. Not: temperature=0'a rağmen aynı soruya her
    çalıştırmada birebir aynı cevap gelmiyor (ölçtük: 44'te 7-8), yani yeni bir çalıştırmada
    isabet az olur. Asıl fayda: kayıtlı cevapları yeniden değerlendirmek ve yarıda kalan işler."""
    def __init__(self):
        self.veri = (json.loads(HAKEM_ONBELLEK.read_text(encoding="utf-8"))
                     if HAKEM_ONBELLEK.exists() else {})
        self.isabet = self.cagri = 0
        self._kilit = threading.Lock()  # çağrılar paralel: sayaçlar ve dosya yazımı korunur

    @staticmethod
    def anahtar(*parcalar: str) -> str:
        return hashlib.sha256("\x1f".join([LLM_MODEL, *parcalar]).encode("utf-8")).hexdigest()

    def al(self, anahtar):
        with self._kilit:
            karar = self.veri.get(anahtar)
            self.isabet += karar is not None
            return karar

    def koy(self, anahtar, karar: dict):
        with self._kilit:
            self.cagri += 1
            self.veri[anahtar] = karar
            HAKEM_ONBELLEK.write_text(json.dumps(self.veri, ensure_ascii=False, indent=0),
                                      encoding="utf-8")


def hakem_girdisi(kol, kayit: dict) -> str:
    """Hakem, cevap üreticisinin gördüğü bağlamın AYNISINI (madde + dipnotlar) görmeli;
    yoksa notlardan gelen doğru bilgileri 'uydurma' sayar (ilk sürümde yapılan hata)."""
    with YEREL_KILIT:  # Chroma okuması; thread'ler arasında sırayla
        return _hakem_girdisi(kol, kayit)


def _hakem_girdisi(kol, kayit: dict) -> str:
    referans = "\n\n".join(madde_metni_notlu(kol, m) for m in kayit["dogru_maddeler"]) \
        or "(Referans madde yok: bu sorunun cevabı veride bulunmuyor.)"
    verilen = "\n\n".join(madde_metni_notlu(kol, m) for m in kayit["verilen_maddeler"])
    return (f"SORU: {kayit['soru']}\n\nSİSTEMİN CEVABI:\n{kayit['cevap']}\n\n"
            f"REFERANS MADDELER:\n{referans}\n\n"
            f"SİSTEME VERİLEN KAYNAKLAR (uydurma kontrolü için):\n{verilen}")


def hakeme_sor(hakem, kol, kayit: dict, onbellek: HakemOnbellegi):
    girdi = hakem_girdisi(kol, kayit)
    anahtar = onbellek.anahtar(HAKEM_TALIMATI, girdi)
    karar = onbellek.al(anahtar)
    if karar is None:
        k = tekrar_dene(lambda: hakem.invoke([("system", HAKEM_TALIMATI), ("human", girdi)]))
        karar = {"dogru": k.dogru, "uydurma": k.uydurma, "ilgisiz": k.ilgisiz_kaynaklar,
                 "aciklama": k.aciklama}
        onbellek.koy(anahtar, karar)
    kayit.update(hakem_dogru=karar["dogru"], hakem_uydurma=karar["uydurma"],
                 hakem_ilgisiz=karar.get("ilgisiz", []), hakem_aciklama=karar["aciklama"])


# --- Grup hakemi (deneme): birden çok cevabı tek çağrıda değerlendirmek -----------------
# Neden? (Denendiği sırada) çağrılar sıralı ve 6 sn aralıklıydı; 44 hakem çağrısı ~4.5 dk. Token sayısı
# (yani ücret) neredeyse aynı kalır; kazanılan şey çağrı sayısı ve bekleme. Risk: uzun bağlamda
# hakemin dikkati dağılabilir, cevaplar birbirine karışabilir. eval/hakem_karsilastir.py ile ölçüldü:
# bozuk 10 cevabın 3'ünü kaçırdı (tekli hakem: 0). Kullanılmıyor; deney için duruyor.
class NumaraliKarar(HakemKarari):
    no: int = Field(description="Değerlendirmenin numarası (etiketteki no)")


class GrupKarari(BaseModel):
    kararlar: list[NumaraliKarar] = Field(description="Her değerlendirme için TAM OLARAK bir karar")


GRUP_EKI = """

Bu çağrıda sana birden fazla, BİRBİRİNDEN BAĞIMSIZ değerlendirme verilecek; her biri
<degerlendirme no="..."> etiketi içinde. Her birini YALNIZCA kendi etiketinin içindeki metinlere
göre değerlendir; başka bir değerlendirmedeki maddeleri veya cevapları hesaba katma.
Her değerlendirme için, numarasıyla birlikte tam olarak bir karar döndür."""


def hakeme_sor_grup(grup_hakem, kol, kayitlar: list[dict], onbellek: HakemOnbellegi):
    """kayitlar'ı tek çağrıda değerlendirir. Numaralar eksik/fazla dönerse bir kez daha dener;
    yine olmazsa hata verir (sessizce yanlış eşleştirme yapmamak için)."""
    talimat = HAKEM_TALIMATI + GRUP_EKI
    girdi = "\n\n".join(f'<degerlendirme no="{i}">\n{hakem_girdisi(kol, k)}\n</degerlendirme>'
                         for i, k in enumerate(kayitlar, 1))
    anahtar = onbellek.anahtar(talimat, girdi)
    kararlar = onbellek.al(anahtar)
    if kararlar is None:
        beklenen = set(range(1, len(kayitlar) + 1))
        for deneme in range(2):
            sonuc = tekrar_dene(lambda: grup_hakem.invoke([("system", talimat), ("human", girdi)]))
            kararlar = {str(k.no): {"dogru": k.dogru, "uydurma": k.uydurma,
                                    "ilgisiz": k.ilgisiz_kaynaklar, "aciklama": k.aciklama}
                        for k in sonuc.kararlar}
            if set(map(int, kararlar)) == beklenen and len(sonuc.kararlar) == len(kayitlar):
                break
            print(f"    grup hakemi {sorted(map(int, kararlar))} döndürdü, beklenen "
                  f"{sorted(beklenen)}; tekrar deneniyor", flush=True)
        else:
            raise RuntimeError("Grup hakemi numaraları eşleştiremedi")
        onbellek.koy(anahtar, kararlar)
    for i, k in enumerate(kayitlar, 1):
        karar = kararlar[str(i)]
        k.update(hakem_dogru=karar["dogru"], hakem_uydurma=karar["uydurma"],
                 hakem_ilgisiz=karar.get("ilgisiz", []), hakem_aciklama=karar["aciklama"])


def satir_yazdir(i, n, kayit, hakem_acik):
    if kayit["cevapli"]:
        durum = "✓" if kayit["dogru_kaynak"] else "·"
    else:
        durum = "✓" if kayit["bulamadim"] else "·"
    hk = (f" hakem={kayit['hakem_dogru']}{' UYDURMA' if kayit['hakem_uydurma'] else ''}"
          f"{' İLGİSİZ' if kayit.get('hakem_ilgisiz') else ''}" if hakem_acik else "")
    print(f"[{i:2}/{n}] {durum}{hk}  {kayit['soru'][:65]}", flush=True)


def main():
    args = sys.argv[1:]
    hakem_acik = "--hakem" in args or "--hakem-dosya" in args
    aciklama = args[args.index("--kaydet") + 1] if "--kaydet" in args else None
    limit = int(args[args.index("--limit") + 1]) if "--limit" in args else None
    eszamanli = int(args[args.index("--eszamanli") + 1]) if "--eszamanli" in args else ESZAMANLI
    # --hakem-dosya X.jsonl: cevapları yeniden üretmeden, kayıtlı cevapları hakemden geçir
    dosya = args[args.index("--hakem-dosya") + 1] if "--hakem-dosya" in args else None

    zincir, llm = zincir_kur(llm_dondur=True, kalici_onbellek=True, rerank="--rerank-yok" not in args)
    kol = koleksiyon_al()
    hakem = llm.with_structured_output(HakemKarari) if hakem_acik else None
    onbellek = HakemOnbellegi()
    baslangic = time.time()

    def isle(s: dict) -> dict:
        """Bir soru: cevap üret, kod kontrolleri, (istenirse) hakem. Thread içinde çalışır."""
        r = tekrar_dene(lambda: zincir.invoke({"soru": s["soru"]}))
        cevap = r["cevap"]
        verilen = [k["kimlik"] for k in r["kaynaklar"]]
        gosterilen = kaynaklari_cikar(cevap)
        kayit = {
            "soru": s["soru"], "dogru_maddeler": s["dogru"], "cevap": cevap,
            "verilen_maddeler": verilen, "gosterilen_kaynaklar": sorted(gosterilen),
            "cevapli": bool(s["dogru"]),
            "kaynak_var": bool(gosterilen),
            "dogru_kaynak": bool(gosterilen & set(s["dogru"])),
            "bulamadim": BULAMADIM in cevap,
            "aramada_bulundu": bool(set(verilen) & set(s["dogru"])),
        }
        kayit["kanun_disi"] = kanun_disi(kayit)
        kayit["tutar_satiri"], kayit["tutar_eksik"] = tutar_kontrolu(cevap)
        if s.get("beklenen"):
            kayit["beklenen"] = s["beklenen"]
            kayit["beklenen_var"] = beklenen_var(cevap, s["beklenen"])
        if hakem:
            hakeme_sor(hakem, kol, kayit, onbellek)
        return kayit

    if dosya:
        sonuclar = [json.loads(l) for l in Path(dosya).read_text(encoding="utf-8").splitlines()][:limit]
        print(f"{len(sonuclar)} kayıtlı cevap hakemden geçiriliyor "
              f"(~{len(sonuclar)} çağrı, aynı anda {eszamanli})\n")
        paralel(lambda k: hakeme_sor(hakem, kol, k, onbellek), sonuclar, eszamanli,
                ilerleme=lambda n, i, _: satir_yazdir(n, len(sonuclar), sonuclar[i], True))
    else:
        sorular = json.loads(TEST_SETI.read_text(encoding="utf-8"))[:limit]
        cagri = len(sorular) * (2 if hakem_acik else 1)
        print(f"{len(sorular)} soru, ~{cagri} LLM çağrısı, aynı anda {eszamanli}\n")
        # Satırlar bitiş sırasıyla yazılır; sonuç dosyası test seti sırasıyla kaydedilir
        sonuclar = paralel(isle, sorular, eszamanli,
                           ilerleme=lambda n, i, k: satir_yazdir(n, len(sorular), k, hakem_acik))

    print(f"\nSüre: {time.time() - baslangic:.0f} sn")
    if hakem_acik:
        print(f"\nHakem: {onbellek.cagri} LLM çağrısı, {onbellek.isabet} karar önbellekten")
    ozet = ozetle(sonuclar, hakem_acik)
    SONUC_DIR.mkdir(exist_ok=True)
    zaman = dt.datetime.now().strftime("%Y%m%d-%H%M")
    (SONUC_DIR / f"{zaman}.jsonl").write_text(
        "\n".join(json.dumps(k, ensure_ascii=False) for k in sonuclar), encoding="utf-8")
    print(f"\nAyrıntılar: eval/cevap_sonuclari/{zaman}.jsonl")

    if aciklama is not None:
        satir = {"tarih": dt.date.today().isoformat(), "aciklama": aciklama, "model": LLM_MODEL,
                 "soru_sayisi": len(sonuclar),
                 **{a: f"{v:.3f}" if isinstance(v, float) else v for a, v in ozet.items()}}
        eskiler = list(csv.DictReader(GECMIS.open(encoding="utf-8"))) if GECMIS.exists() else []
        basliklar = list(eskiler[0].keys()) if eskiler else []
        basliklar += [a for a in satir if a not in basliklar]  # yeni ölçüt -> yeni sütun
        with GECMIS.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=basliklar, restval="")
            w.writeheader()
            w.writerows([*eskiler, satir])
        print(f"Özet {GECMIS.relative_to(KLASOR.parent)} dosyasına eklendi.")


def ozetle(sonuclar, hakem_acik) -> dict:
    cevapli = [k for k in sonuclar if k["cevapli"]]
    cevapsiz = [k for k in sonuclar if not k["cevapli"]]
    oran = lambda liste, alan: sum(k[alan] for k in liste) / len(liste) if liste else 0.0  # noqa: E731

    ozet = {
        "kaynak_var": oran(cevapli, "kaynak_var"),
        "dogru_kaynak": oran(cevapli, "dogru_kaynak"),
        "cevapli_bulamadim": oran(cevapli, "bulamadim"),
        "cevapsiz_bulamadim": oran(cevapsiz, "bulamadim"),
    }
    print(f"\n=== {len(cevapli)} cevaplı soru ===")
    print(f"Kaynak gösterdi           : {ozet['kaynak_var']:.0%}")
    print(f"Doğru maddeyi kaynak gösterdi: {ozet['dogru_kaynak']:.0%}")
    print(f"'Bulamadım' dedi (istenmez) : {ozet['cevapli_bulamadim']:.0%}")
    print(f"=== {len(cevapsiz)} cevapsız soru ===")
    print(f"'Bulamadım' dedi (istenen)  : {ozet['cevapsiz_bulamadim']:.0%}")
    beklenenli = [k for k in sonuclar if "beklenen_var" in k]
    if beklenenli:
        ozet["beklenen_var"] = oran(beklenenli, "beklenen_var")
        print(f"=== {len(beklenenli)} beklenen ifadeli soru (ceza tutarları) ===")
        print(f"Beklenen ifade cevapta var  : {ozet['beklenen_var']:.0%}")
        for k in beklenenli:
            if not k["beklenen_var"]:
                print(f"  [eksik: {k['beklenen']}] {k['soru']}")

    # Tutar kuralı (prompt kural 5) bütün cevaplarda: test sorusu olsun olmasın
    for k in sonuclar:  # kayıtlı dosyalar (--hakem-dosya) için de hesapla
        if "tutar_satiri" not in k:
            k["tutar_satiri"], k["tutar_eksik"] = tutar_kontrolu(k["cevap"])
    tutar_sayisi = sum(k["tutar_satiri"] for k in sonuclar)
    if tutar_sayisi:
        eksik = [(k["soru"], e) for k in sonuclar for e in k["tutar_eksik"]]
        ozet["tutar_kurali"] = 1 - len(eksik) / tutar_sayisi
        print(f"=== Tutar geçen satır: {tutar_sayisi} (bütün cevaplarda) ===")
        print(f"Güncel tablo tarihi ya da uyarı var: {tutar_sayisi - len(eksik)}/{tutar_sayisi}")
        for soru, e in eksik:
            print(f"  [uyarısız tutar] {soru}\n      {e[:160]}")

    # İlgisiz kaynak, dar ve kesin türü: başka kanundan kaynak
    for k in sonuclar:
        k.setdefault("kanun_disi", kanun_disi(k))
    ozet["kanun_disi"] = sum(bool(k["kanun_disi"]) for k in cevapli) / len(cevapli) if cevapli else 0.0
    print(f"=== Başka kanundan kaynak gösteren cevaplı soru: "
          f"{sum(bool(k['kanun_disi']) for k in cevapli)}/{len(cevapli)} ===")
    for k in cevapli:
        if k["kanun_disi"]:
            print(f"  {k['kanun_disi']}  {k['soru']}")

    # Hata nerede? Arama mı kaçırdı, yoksa LLM mi?
    arama_hatasi = [k for k in cevapli if not k["aramada_bulundu"]]
    uretim_hatasi = [k for k in cevapli if k["aramada_bulundu"] and not k["dogru_kaynak"]]
    print("\n--- Doğru maddeyi kaynak göstermeyen cevaplı sorular ---")
    for k in arama_hatasi:
        print(f"  [ARAMA hatası: doğru madde LLM'e hiç verilmedi] {k['soru']}")
    for k in uretim_hatasi:
        print(f"  [ÜRETİM: madde verildi ama kaynak gösterilmedi] {k['soru']}  "
              f"(beklenen {k['dogru_maddeler']}, gösterilen {k['gosterilen_kaynaklar']})")

    if hakem_acik:
        for grup, liste in (("cevaplı", cevapli), ("cevapsız", cevapsiz)):
            say = {d: sum(k["hakem_dogru"] == d for k in liste) for d in ("evet", "kismen", "hayir")}
            ozet[f"hakem_{grup}_evet"] = say["evet"] / len(liste) if liste else 0.0
            print(f"\nHakem ({grup}): evet {say['evet']}, kısmen {say['kismen']}, hayır {say['hayir']}")
        ozet["hakem_uydurma"] = oran(sonuclar, "hakem_uydurma")
        print(f"Hakem: uydurma içeren cevap {sum(k['hakem_uydurma'] for k in sonuclar)}/{len(sonuclar)}")
        ilgisizli = [k for k in sonuclar if k.get("hakem_ilgisiz")]
        ozet["hakem_ilgisiz"] = len(ilgisizli) / len(sonuclar)
        print(f"Hakem: ilgisiz kaynak içeren cevap {len(ilgisizli)}/{len(sonuclar)}")
        for k in ilgisizli:
            print(f"  {k['hakem_ilgisiz']}  {k['soru']}")
        print("\n--- Hakemin 'evet' demediği cevaplar ---")
        for k in sonuclar:
            if k["hakem_dogru"] != "evet" or k["hakem_uydurma"]:
                print(f"  [{k['hakem_dogru']}{', uydurma' if k['hakem_uydurma'] else ''}] "
                      f"{k['soru']}\n      {k['hakem_aciklama']}")
    return ozet


if __name__ == "__main__":
    main()
