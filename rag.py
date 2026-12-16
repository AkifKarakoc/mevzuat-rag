"""Adım 5: Soruya, bulunan kanun maddelerine dayanarak cevap üretir (RAG'in "A" ve "G" adımları).

Akış (LangChain zinciri):
    soru -> [yeniden yaz: hukuki terimlerle 1-3 arama sorgusu]
         -> [bul: 20 aday, reranker ile sırala, en iyi 5'ten puanı eşiğin altındakileri at,
             kalanların tamamını getir]
         -> [prompt: maddeleri + notları + soruyu şablona yerleştir]
         -> [Gemini: cevap yaz] -> [metne çevir]

Kullanım:
    python rag.py "deneme süresi en fazla ne kadar olabilir"
    python rag.py -i          # etkileşimli
Gerekli: .env dosyasında GOOGLE_API_KEY (bkz. .env.example)
"""
import sys

from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.runnables import RunnableLambda, RunnablePassthrough

from embed import koleksiyon_al, model_yukle
from llm import LLM_MODEL, llm_olustur  # noqa: F401  (LLM_MODEL ölçüm kayıtlarında kullanılıyor)
from paralel import YEREL_KILIT
from rerank import RERANK_ESIK, Reranker
from search import ara, ara_coklu, ara_rerank
from sorgu import SorguYazici

K = 5  # LLM'e verilecek madde sayısı

KISA_AD = {
    "İş Kanunu": "İş K.",
    "Tüketicinin Korunması Hakkında Kanun": "TKHK",
    "Kişisel Verilerin Korunması Kanunu": "KVKK",
    # "İş K." İÇERMEMELİ: ölçüm kodu kaynakları bu kısaltmalarla tanıyor (eval/cevap_eval.py)
    "1475 sayılı İş Kanunu": "1475 s.K.",
}

# Kanun metnindeki para tutarları (cezalar, parasal sınırlar) çoğu zaman eskidir: her yıl yeniden
# değerleme oranıyla veya tebliğle güncellenir. Güncel tablo kaynaklarda yoksa model bu sabit
# cümleyle uyarır; sabit olduğu için ölçümde kodla kontrol edilebilir ("bulamadım" gibi).
TUTAR_UYARISI = "güncel tutar farklı olabilir"

SISTEM_TALIMATI = """Sen Türk mevzuatı hakkında soruları cevaplayan bir asistansın.
Cevabını YALNIZCA <kaynaklar> içinde verilen kanun maddelerine dayandır.

Kurallar:
1. Kaynaklarda olmayan bir bilgiyi kendi bilginden ekleme; tahmin yürütme.
2. Her bilginin sonunda kaynağını köşeli parantezle göster, ör. [İş K. m.15].
3. Kaynaklar soruyu cevaplamıyorsa yalnızca şunu yaz:
   "Verilen kanun maddelerinde bu sorunun cevabını bulamadım."
   Kaynaklar soruyla ilgili ama kısmen cevaplıyorsa, cevaplanabilen kısmı yaz ve eksik
   kalan kısmı açıkça belirt.
4. Her maddenin NOTLAR bölümü, maddede yapılan değişiklikleri ve Anayasa Mahkemesi iptal
   kararlarını içerir. Cevabı etkileyen bir not varsa (ör. ilgili hüküm iptal edilmişse veya
   ileri bir tarihte yürürlükten kalkacaksa) bunu cevapta belirt.
5. Para tutarları (idari para cezaları, parasal sınırlar): Kanun metnindeki tutarlar çoğu
   zaman eskidir, her yıl güncellenir.
   - NOTLAR'da güncel tutarları gösteren bir ek tablo varsa, tutarı oradan ver ve hangi
     tarihten itibaren geçerli olduğunu yaz. Madde metnindeki eski tutarı verme.
   - Böyle bir tablo yoksa tutarı madde metninden ver ve aynı satırda, hemen ardından
     şu cümleyi kelimesi kelimesine yaz (başka sözcüklerle yazma):
     "(Bu, kanun metnindeki tutardır; {uyari}.)"
   - Bu kural cevaptaki HER tutar için geçerlidir; soru o tutarı sormasa, tutar yan bilgi
     olarak geçse bile (ör. başvuru sınırı, başka bir ihlalin cezası).
6. Kısa, açık ve günlük dille yaz. Kullanıcı hukukçu değildir.
7. Sona tek cümle ekle: "Bu bilgi genel niteliktedir, hukuki danışmanlık yerine geçmez."
   (Cevap bulunamadıysa bu cümleyi ekleme.)"""
# {uyari} burada doldurulur; ChatPromptTemplate süslü parantezi değişken sanmasın
SISTEM_TALIMATI = SISTEM_TALIMATI.replace("{uyari}", TUTAR_UYARISI)

PROMPT = ChatPromptTemplate.from_messages([
    ("system", SISTEM_TALIMATI),
    ("human", "<kaynaklar>\n{baglam}\n</kaynaklar>\n\nSoru: {soru}"),
])


def kaynak_adi(meta) -> str:
    madde = meta["madde"]
    for on_ek, ad in (("GEÇİCİ ", "geçici m."), ("EK ", "ek m.")):
        if madde.startswith(on_ek):
            return f"{KISA_AD[meta['kanun_adi']]} {ad}{madde[len(on_ek):]}"
    return f"{KISA_AD[meta['kanun_adi']]} m.{madde}"


def _birlestir(onceki: str, sonraki: str) -> str:
    """Alt parçalar 200 karakter örtüşür; sonraki parçanın başı öncekinde varsa tekrarı at."""
    i = onceki.find(sonraki[:60])
    return onceki[:i] + sonraki if i != -1 else onceki + "\n" + sonraki


def madde_tamami(kol, meta) -> str:
    """Small-to-big: arama en iyi PARÇAYI bulur, LLM'e maddenin TAMAMI verilir."""
    kayitlar = kol.get(where={"$and": [{"kanun_no": meta["kanun_no"]}, {"madde": meta["madde"]}]},
                       include=["documents", "metadatas"])
    parcalar = sorted(zip(kayitlar["metadatas"], kayitlar["documents"]), key=lambda x: x[0]["parca"])
    etiket, govde = parcalar[0][1].split("\n", 1)
    for _, metin in parcalar[1:]:
        govde = _birlestir(govde, metin.split("\n", 1)[1])  # her parçanın etiket satırını at
    return f"{etiket}\n{govde}"


def zincir_kur(llm_dondur: bool = False, yeniden_yaz: bool = True, kalici_onbellek: bool = False,
               rerank: bool = True):
    """RAG zincirini kurar.

    llm_dondur=True ise (zincir, llm) döner (ölçümde hakem için).
    yeniden_yaz=True: soru önce LLM ile hukuki terimlere çevrilir (query rewriting), orijinal soru
    ve yazımlarla aranır, sonuçlar RRF ile birleştirilir. Soru başına +1 LLM çağrısı.
    rerank=True: 20 aday reranker ile yeniden sıralanır; en iyi K'dan puanı RERANK_ESIK'in
    altında kalanlar LLM'e VERİLMEZ (ilgisiz madde cevaba karışmasın). Hiçbiri eşiği geçmezse
    LLM'e kaynak gitmez ve model "bulamadım" der. CPU'da soru başına ~6 sn.
    """
    emb_model, kol = model_yukle(), koleksiyon_al()
    llm = llm_olustur()
    yazici = SorguYazici(kalici_onbellek) if yeniden_yaz else None
    reranker = Reranker(kalici_onbellek) if rerank else None

    def sorgulari_yaz(soru: str) -> list[str]:
        return yazici.yaz(soru) if yazici else []

    def bul(soru: str, yazimlar: list[str]) -> list[dict]:
        # Ölçümde zincir paralel çağrılıyor; bge-m3 ve Chroma aynı anda tek thread'le kullanılır
        with YEREL_KILIT:
            return _bul(soru, yazimlar)

    def _bul(soru: str, yazimlar: list[str]) -> list[dict]:
        sonuclar = []
        if reranker:
            bulunanlar = [b for b in ara_rerank(emb_model, kol, reranker, soru, yazimlar, k=K)
                          if b[2] >= RERANK_ESIK]
        elif yazimlar:
            bulunanlar = ara_coklu(emb_model, kol, [soru, *yazimlar], k=K)
        else:
            bulunanlar = ara(emb_model, kol, soru, k=K)
        for meta, _, skor in bulunanlar:
            sonuclar.append({"kimlik": f"{meta['kanun_no']}:{meta['madde']}",
                             "kaynak": kaynak_adi(meta), "baslik": meta.get("baslik", ""),
                             "skor": skor, "metin": madde_tamami(kol, meta),
                             "notlar": meta.get("notlar", "")})
        return sonuclar

    def baglam_olustur(kaynaklar: list[dict]) -> str:
        if not kaynaklar:
            return "(Soruyla yeterince ilgili kanun maddesi bulunamadı.)"
        bloklar = []
        for k in kaynaklar:
            notlar = k["notlar"] or "(yok)"
            bloklar.append(f'<madde kaynak="{k["kaynak"]}">\n{k["metin"]}\nNOTLAR:\n{notlar}\n</madde>')
        return "\n\n".join(bloklar)

    # LCEL zinciri: her adım bir "Runnable", | ile birbirine bağlanır.
    # 1) {"soru": ...} girdisine "sorgular" eklenir (query rewriting; kapalıysa boş liste)
    # 2) "kaynaklar" eklenir (orijinal soru + sorgularla arama)
    # 3) kaynaklar metne çevrilip prompt'a, oradan LLM'e gider; sonuç "cevap" olarak eklenir
    cevap_zinciri = (
        RunnableLambda(lambda x: {"baglam": baglam_olustur(x["kaynaklar"]), "soru": x["soru"]})
        | PROMPT
        | llm
        | StrOutputParser()
    )
    zincir = (
        RunnablePassthrough.assign(sorgular=RunnableLambda(lambda x: sorgulari_yaz(x["soru"])))
        | RunnablePassthrough.assign(kaynaklar=RunnableLambda(lambda x: bul(x["soru"], x["sorgular"])))
        | RunnablePassthrough.assign(cevap=cevap_zinciri)
    )
    return (zincir, llm) if llm_dondur else zincir


def yazdir(sonuc: dict):
    print(f"\n### {sonuc['soru']}\n")
    print(sonuc["cevap"].strip())
    if sonuc["sorgular"]:
        print("\nArama sorguları (yeniden yazım):")
        for s in sonuc["sorgular"]:
            print(f"  - {s}")
    print("\nBulunan maddeler:")
    for k in sonuc["kaynaklar"]:
        not_var = " [notlu]" if k["notlar"] else ""
        print(f"  {k['skor']:.3f}  {k['kaynak']:<16} {k['baslik'][:55]}{not_var}")


def main():
    zincir = zincir_kur()
    args = sys.argv[1:]
    if args == ["-i"]:
        print("Hazır. Sorunu yaz (çıkmak için boş bırakıp Enter).")
        while soru := input("\nSoru> ").strip():
            yazdir(zincir.invoke({"soru": soru}))
    elif args:
        yazdir(zincir.invoke({"soru": " ".join(args)}))
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
