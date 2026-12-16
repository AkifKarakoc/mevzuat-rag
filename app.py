"""Adım 6: Tarayıcıda soru-cevap arayüzü (Streamlit).

Zincir rag.py'deki zincirin aynısı; burada yalnızca .invoke() yerine .stream() kullanılıyor.
LCEL zinciri adımları sırayla akıtır: önce arama sorguları, sonra bulunan maddeler, sonra cevap
parça parça. Arayüz her adımı geldiği anda gösterir; beklemenin nerede geçtiği görünür.

Kullanım:
    streamlit run app.py
"""
import time
from itertools import chain

import streamlit as st

from download import KANUNLAR
from rag import zincir_kur

st.set_page_config(page_title="Mevzuat RAG", page_icon="⚖️")

# README'deki uyarının aynısı
UYARI = """**Hukuki dayanağı yoktur.** Bu proje yalnızca öğrenme amaçlı bir yazılım denemesidir. Ürettiği
cevaplar hukuki görüş veya hukuki danışmanlık değildir; hiçbir hukuki işlemde, uyuşmazlıkta,
başvuruda veya kararda dayanak olarak kullanılamaz.

- Cevaplar bir yapay zekâ modeli tarafından üretilir; yanlış, eksik veya yanıltıcı olabilir.
- Yalnızca birkaç kanunu kapsar. Yönetmelikler, tebliğler, içtihatlar ve diğer mevzuat yoktur.
- Kanun metinleri belirli bir tarihte indirilmiştir; sonraki değişiklikler ve güncel tutarlar
  yansımamış olabilir.

Hukuki bir sorununuz varsa bir avukata veya yetkili kuruma başvurun. Güncel ve resmî metin için
[mevzuat.gov.tr](https://www.mevzuat.gov.tr) esas alınmalıdır."""

ORNEK_SORULAR = [
    "İşe yeni başladım, deneme süresi en fazla kaç ay olabilir?",
    "İnternetten aldığım kıyafeti kaç gün içinde iade edebilirim?",
    "Kıdem tazminatı nasıl hesaplanır?",
    "Bir şirketin hakkımda hangi bilgileri tuttuğunu öğrenebilir miyim?",
]


@st.cache_resource(show_spinner="Modeller yükleniyor (bge-m3 ve reranker; ilk açılışta ~30 sn)...")
def zincir_al():
    # Bir kez kurulur, bütün oturumlar paylaşır. Önbellekler kalıcı DEĞİL (kalici_onbellek=False):
    # kullanıcı soruları diske yazılmaz.
    return zincir_kur()


def kaynaklari_goster(kaynaklar: list[dict]):
    if not kaynaklar:
        return
    st.markdown(f"**Kaynaklar** ({len(kaynaklar)} madde)")
    for k in kaynaklar:
        baslik = f" · {k['baslik']}" if k["baslik"] else ""  # geçici maddelerin başlığı yok
        with st.expander(f"{k['kaynak']}{baslik}  —  ilgililik {k['skor']:.2f}"):
            st.text(k["metin"])
            if k["notlar"]:
                st.caption("NOTLAR")
                st.text(k["notlar"])


def sureleri_yaz(sureler: dict) -> str:
    return " · ".join(f"{ad} {sn:.1f} sn" for ad, sn in sureler.items())


def gecmisi_goster(kayit: dict):
    with st.chat_message("user"):
        st.markdown(kayit["soru"])
    with st.chat_message("assistant"):
        st.markdown(kayit["cevap"])
        kaynaklari_goster(kayit["kaynaklar"])
        st.caption(sureleri_yaz(kayit["sureler"]))


def cevapla(zincir, soru: str) -> dict:
    """Zinciri akıtarak çalıştırır; her adımı geldiği anda ekrana yazar."""
    kayit = {"soru": soru, "sorgular": [], "kaynaklar": [], "sureler": {}}
    t0 = onceki = time.perf_counter()

    def sure(ad):
        nonlocal onceki
        simdi = time.perf_counter()
        kayit["sureler"][ad] = simdi - onceki
        onceki = simdi

    akis = iter(zincir.stream({"soru": soru}))
    ilk_parca = ""
    with st.status("Soru hukuki terimlere çevriliyor...", expanded=False) as durum:
        for parca in akis:
            if "sorgular" in parca:
                sure("yeniden yazım")
                kayit["sorgular"] = parca["sorgular"]
                durum.write("Arama sorguları: " + "; ".join(parca["sorgular"]))
                durum.update(label="Kanun maddeleri aranıyor ve sıralanıyor...")
            elif "kaynaklar" in parca:
                sure("arama + reranker")
                kayit["kaynaklar"] = parca["kaynaklar"]
                durum.write("Bulunan maddeler: " + (", ".join(k["kaynak"] for k in parca["kaynaklar"])
                                                    or "eşiği geçen madde yok"))
                durum.update(label="Cevap yazılıyor...")
            elif "cevap" in parca:
                ilk_parca = parca["cevap"]
                sure("ilk kelime")
                break
        durum.update(label=f"{len(kayit['kaynaklar'])} madde bulundu", state="complete")

    kalan = (p["cevap"] for p in akis if "cevap" in p)
    kayit["cevap"] = st.write_stream(chain([ilk_parca], kalan))
    sure("cevabın kalanı")
    kayit["sureler"]["toplam"] = time.perf_counter() - t0
    kaynaklari_goster(kayit["kaynaklar"])
    st.caption(sureleri_yaz(kayit["sureler"]))
    return kayit


def main():
    st.title("⚖️ Mevzuat RAG")
    adlar = [ad if ad.startswith(no) else f"{no} sayılı {ad}" for no, ad in KANUNLAR.items()]
    st.warning(UYARI, icon="⚠️")
    st.caption("Kapsanan kanunlar: " + ", ".join(adlar) + " (yalnızca m.14)"
               + ". Cevaplar yalnızca bu kanunların maddelerine dayanır.")

    zincir = zincir_al()
    gecmis = st.session_state.setdefault("gecmis", [])
    for kayit in gecmis:
        gecmisi_goster(kayit)

    secilen = None
    if not gecmis:
        st.markdown("Örnek sorular:")
        for s in ORNEK_SORULAR:
            if st.button(s, use_container_width=True):
                secilen = s

    soru = st.chat_input("Sorunu yaz...") or secilen
    if soru:
        with st.chat_message("user"):
            st.markdown(soru)
        with st.chat_message("assistant"):
            gecmis.append(cevapla(zincir, soru))
        if secilen:
            st.rerun()  # örnek soru düğmelerini kaldırmak için


main()
