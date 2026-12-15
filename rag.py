"""Adım 5: Soruya, bulunan kanun maddelerine dayanarak cevap üretir (RAG'in "A" ve "G" adımları).

Akış (LangChain zinciri):
    soru -> [bul: ilgili 5 maddeyi bul, maddelerin tamamını getir]
         -> [prompt: maddeleri + notları + soruyu şablona yerleştir]
         -> [Gemini: cevap yaz] -> [metne çevir]

Kullanım:
    python rag.py "deneme süresi en fazla ne kadar olabilir"
    python rag.py -i          # etkileşimli
Gerekli: .env dosyasında GOOGLE_API_KEY (bkz. .env.example)
"""
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from langchain_core.output_parsers import StrOutputParser  # noqa: E402
from langchain_core.prompts import ChatPromptTemplate  # noqa: E402
from langchain_core.runnables import RunnableLambda, RunnablePassthrough  # noqa: E402
from langchain_google_genai import ChatGoogleGenerativeAI  # noqa: E402

from embed import koleksiyon_al, model_yukle  # noqa: E402
from search import ara  # noqa: E402

LLM_MODEL = "gemini-3-flash-preview"  # önizleme modeli: adı değişirse yalnızca burayı güncelle
K = 5  # LLM'e verilecek madde sayısı

KISA_AD = {
    "İş Kanunu": "İş K.",
    "Tüketicinin Korunması Hakkında Kanun": "TKHK",
    "Kişisel Verilerin Korunması Kanunu": "KVKK",
}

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
5. Kısa, açık ve günlük dille yaz. Kullanıcı hukukçu değildir.
6. Sona tek cümle ekle: "Bu bilgi genel niteliktedir, hukuki danışmanlık yerine geçmez."
   (Cevap bulunamadıysa bu cümleyi ekleme.)"""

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


def zincir_kur(llm_dondur: bool = False):
    """RAG zincirini kurar. llm_dondur=True ise (zincir, llm) döner (ölçümde hakem için)."""
    load_dotenv(Path(__file__).parent / ".env")
    anahtar = os.getenv("GOOGLE_API_KEY")
    if not anahtar:
        raise SystemExit(".env dosyasında GOOGLE_API_KEY yok (bkz. .env.example)")

    emb_model, kol = model_yukle(), koleksiyon_al()
    llm = ChatGoogleGenerativeAI(model=LLM_MODEL, vertexai=True, google_api_key=anahtar,
                                 temperature=0)

    def bul(soru: str) -> list[dict]:
        sonuclar = []
        for meta, _, skor in ara(emb_model, kol, soru, k=K):
            sonuclar.append({"kimlik": f"{meta['kanun_no']}:{meta['madde']}",
                             "kaynak": kaynak_adi(meta), "baslik": meta.get("baslik", ""),
                             "skor": skor, "metin": madde_tamami(kol, meta),
                             "notlar": meta.get("notlar", "")})
        return sonuclar

    def baglam_olustur(kaynaklar: list[dict]) -> str:
        bloklar = []
        for k in kaynaklar:
            notlar = k["notlar"] or "(yok)"
            bloklar.append(f'<madde kaynak="{k["kaynak"]}">\n{k["metin"]}\nNOTLAR:\n{notlar}\n</madde>')
        return "\n\n".join(bloklar)

    # LCEL zinciri: her adım bir "Runnable", | ile birbirine bağlanır.
    # 1) {"soru": ...} girdisine "kaynaklar" eklenir (arama)
    # 2) kaynaklar metne çevrilip prompt'a, oradan LLM'e gider; sonuç "cevap" olarak eklenir
    cevap_zinciri = (
        RunnableLambda(lambda x: {"baglam": baglam_olustur(x["kaynaklar"]), "soru": x["soru"]})
        | PROMPT
        | llm
        | StrOutputParser()
    )
    zincir = (
        RunnablePassthrough.assign(kaynaklar=RunnableLambda(lambda x: bul(x["soru"])))
        | RunnablePassthrough.assign(cevap=cevap_zinciri)
    )
    return (zincir, llm) if llm_dondur else zincir


def yazdir(sonuc: dict):
    print(f"\n### {sonuc['soru']}\n")
    print(sonuc["cevap"].strip())
    print("\nAranan maddeler:")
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
