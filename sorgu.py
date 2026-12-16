"""Query rewriting: kullanıcının günlük dildeki sorusunu, kanun metninin diline yakın arama
sorgularına çevirir.

Neden? Kullanıcı "internetten aldığım ürünü iade" der, kanun "mesafeli sözleşmede cayma hakkı" der.
Embedding modeli bu iki ifadeyi yeterince yakın bulamıyor (ölçtük: 0.55'e karşı 0.73). LLM ise
hukuki terimleri biliyor; soruyu kanunun diline çevirmesini istiyoruz.

Dikkat (test sızıntısı): Talimata test setindeki örnekleri ("iade -> cayma hakkı" gibi) YAZMIYORUZ.
Yazsaydık test sonucu iyileşirdi ama bu, sistemin gerçekten iyileştiğini değil, test sorularını
ezberlediğini gösterirdi.

Yeniden yazımlar önbelleğe (eval/sorgu_onbellek.json) kaydedilir: aynı soru için ikinci kez LLM
çağrılmaz; ölçümler ucuz ve tekrarlanabilir olur.
"""
import json
import threading
from pathlib import Path

from langchain_core.prompts import ChatPromptTemplate
from pydantic import BaseModel, Field

from llm import LLM_MODEL, llm_olustur

SURUM = "v1"  # talimat değişince artır: önbellek anahtarı değişir, eski yazımlar kullanılmaz
ONBELLEK = Path(__file__).parent / "eval" / "sorgu_onbellek.json"

TALIMAT = """Bir kullanıcı Türk mevzuatı (İş Kanunu, Tüketicinin Korunması Hakkında Kanun, Kişisel
Verilerin Korunması Kanunu) hakkında günlük dille bir soru soruyor. Görevin, bu soruyla ilgili
kanun maddelerini bir arama motorunda bulmak için 1-3 kısa arama sorgusu yazmak.

- Kullanıcının günlük ifadelerini, kanun metinlerinde geçmesi muhtemel resmi hukuki terimlere çevir.
- Soruda birden fazla hukuki kavram varsa her biri için ayrı sorgu yazabilirsin.
- Her sorgu kısa olsun (bir cümle veya anahtar ifade).
- Soruyu CEVAPLAMA, madde numarası yazma; yalnızca arama sorgusu yaz."""


class Sorgular(BaseModel):
    sorgular: list[str] = Field(description="1-3 kısa arama sorgusu, hukuki terimlerle")


class SorguYazici:
    def __init__(self, kalici_onbellek: bool = True):
        """kalici_onbellek=False: yazımlar yalnızca bellekte tutulur (rag.py'de kullanıcının
        soruları diske ve git'e yazılmasın diye). Ölçümde True: test soruları tekrar yazılmaz."""
        self.zincir = (ChatPromptTemplate.from_messages([("system", TALIMAT), ("human", "{soru}")])
                       | llm_olustur().with_structured_output(Sorgular))
        self.kalici = kalici_onbellek
        self.onbellek = (json.loads(ONBELLEK.read_text(encoding="utf-8"))
                         if kalici_onbellek and ONBELLEK.exists() else {})
        self._kilit = threading.Lock()  # ölçümde paralel çağrılır: sözlük ve dosya korunur

    def yaz(self, soru: str) -> list[str]:
        anahtar = f"{LLM_MODEL}|{SURUM}|{soru}"
        with self._kilit:
            if anahtar in self.onbellek:
                return self.onbellek[anahtar]
        # LLM çağrısı kilit dışında: diğer thread'ler beklemeden kendi çağrılarını yapabilir
        yazimlar = self.zincir.invoke({"soru": soru}).sorgular[:3]
        with self._kilit:
            self.onbellek[anahtar] = yazimlar
            if self.kalici:
                ONBELLEK.write_text(json.dumps(self.onbellek, ensure_ascii=False, indent=1),
                                    encoding="utf-8")
        return yazimlar
