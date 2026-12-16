# Mevzuat RAG nasıl çalışır?

Bu belge projenin her adımını kod parçalarıyla birlikte anlatır. Kısa özet için
[README](../README.md) dosyasına bakın.

Bir RAG (Retrieval-Augmented Generation) sistemi üç adımdan oluşur:

| | Adım | Bu projede |
|---|---|---|
| **R** | Retrieval: soruyla ilgili belgeleri bul | `download.py` → `ingest.py` → `embed.py` → `search.py` |
| **A** | Augmentation: bulunan belgeleri soruyla birlikte LLM'e ver | `rag.py` |
| **G** | Generation: LLM belgeleri okuyup cevap yazsın | `rag.py` |

## Büyük resim

```
download.py  →  ingest.py          →  embed.py            →  search.py         →  eval/eval.py
PDF indir       Metni çıkar,           Parçaları vektöre      Soruya en yakın      Aramanın ne kadar
                maddelere böl,         çevir, Chroma'ya       maddeleri bul        iyi olduğunu ölç
                dipnotları ayır        kaydet
   ↓                 ↓                      ↓
data/pdf/      data/chunks.jsonl       data/chroma/
```

Her adım bir öncekinin ürettiği dosyayı okur. Bir adım değişince sonrakiler yeniden
çalıştırılmalıdır (ör. `ingest.py` değişince `embed.py` de).

---

## 1. `download.py`: PDF'leri indirme

```python
KANUNLAR = {
    "4857": "İş Kanunu",
    "6502": "Tüketicinin Korunması Hakkında Kanun",
    "6698": "Kişisel Verilerin Korunması Kanunu",
    "1475": "1475 sayılı İş Kanunu",   # yalnızca m.14 (kıdem tazminatı) yürürlükte
}
URL = "https://www.mevzuat.gov.tr/MevzuatMetin/1.5.{no}.pdf"
```

- `KANUNLAR` projenin kapsamını tanımlar; diğer dosyalar kanun adlarını buradan alır.
  Yeni kanun eklemek için bir satır eklemek yeterlidir. Ama adı ayırt edici olmalı: 1475'in
  adı da "İş Kanunu"; kaynak etiketleri adla üretildiği için "1475 sayılı İş Kanunu" ve kısa
  etiket "1475 s.K." kullanılıyor. Kısa etiketin içinde "İş K." geçmemeli: ölçüm kodu
  kaynakları bu kısaltmalarla tanıyor, yoksa 1475 kaynakları 4857 sanılırdı.
- mevzuat.gov.tr'de her kanunun PDF adresi aynı kalıptadır. Dosya `data/pdf/4857.pdf`
  gibi kaydedilir; zaten varsa tekrar indirilmez.

---

## 2. `ingest.py`: PDF'i anlamlı parçalara bölme

### 2a. Metni çıkarırken dipnotları ayırmak

PDF'te kanun metni, dipnot işaretleri ve dipnotlar iç içedir. Bunları regex'le tahmin
etmek yerine **yazı boyutu, font ve konumla** ayırıyoruz. pypdf metni çıkarırken her
parça için bir "ziyaretçi" (visitor) fonksiyonu çağırır ve o parçanın boyutunu/fontunu verir:

```python
def ziyaretci(text, cm, tm, font_dict, font_size):
    ...
    if punto >= GOVDE_MIN_PUNTO and not italik:          # kanun metni
        govde.append(text)
    elif punto < DIPNOT_NO_MAKS_PUNTO and rakam:
        if italik:                                       # italik küçük rakam: kesin dipnot no
            dipnot_baslat(text.strip())
        else:  # düz küçük rakam: metin içi işaret mi, dipnot no mu? Şimdilik işaret say.
            govde.append(f"⟦{text.strip()}⟧")
    elif italik and punto < GOVDE_MIN_PUNTO:             # dipnot metni
        if bekleyen and abs(bekleyen[2] - y) < 10:       # rakam, metinle aynı satırdaysa
            govde[bekleyen[0]] = ""                      # o rakam aslında dipnot numarasıydı
            dipnot_baslat(bekleyen[1])
        ...
        dipnotlar[durum["aktif"]] += text
```

| Gelen parça | Anlamı | Ne yapılır |
|---|---|---|
| 12 punto, düz | Kanun metni | Tutulur |
| 7-8 punto rakam, metin satırında | Dipnot işareti | Metne `⟦34⟧` yer tutucusu konur |
| 7-8 punto rakam, yanında italik metin | Dipnot numarası | Yeni dipnot başlatılır |
| 11 punto italik | Dipnot metni | Açık olan dipnota eklenir |

"Aynı satırda mı?" kontrolü ölçümle bulundu: dipnot numarası ile dipnot metni arasındaki
dikey fark 3,5-4 punto, metin içi işaret ile sayfa altı arasında 30+ punto. (Bazı PDF'lerde
dipnot numaraları italik değil; yalnızca fonta bakmak dipnotların yarısını kaybettiriyordu.)

### 2b. Metni maddelere bölmek

```python
MADDE_RE = re.compile(
    r"^\s*((?:GEÇİCİ|Geçici|EK|Ek)\s+)?(?:MADDE|Madde)\s+(\d+(?:/[A-Za-z])?)\s*(?:[-–—]|(?=\())",
    re.MULTILINE,
)
```

Her maddenin başlangıcını bulur: "MADDE 12 –", "Madde 12-", "GEÇİCİ MADDE 3 –",
"EK MADDE 1 –", "MADDE 47/A-" ve tiresiz "Madde 87 (Mülga…". Her biçim, test sırasında
eksik madde bulununca eklendi.

```python
def baslik_dahil_bas(metin, bas):
    onceki = metin[:bas].rstrip()
    satir = onceki[onceki.rfind("\n") + 1:].strip()
    if satir and len(satir) < 100 and not satir.endswith((".", ";", ":", ",", ")")):
        return satir_bas      # başlangıcı bir satır geri çek
    return bas
```

Kanunlarda madde başlığı maddeden **önceki** satırdadır ("Yıllık ücretli izin hakkı…",
sonra "Madde 53 -"). Bu fonksiyon başlığı doğru maddeye dahil eder.

```python
EK_TABLO_RE = re.compile(r"\n\s*(?:\d{4}|\([IVX\d]+\))\s+SAYILI\s")
```

Son maddeye yapışan ek tabloları ("4857 SAYILI KANUNA EK…", "(I) SAYILI CETVEL") keser.

### 2c. Uzun maddeleri bölmek

```python
for desen, kayma in (("\n(", 0), (". ", 1), (" ", 0)):
    i = pencere.rfind(desen, MAX_KARAKTER // 2)
```

1500 karakterden uzun maddeler bölünür. Kesim yeri sırasıyla fıkra başında `(2)`, cümle
sonunda veya kelime arasında aranır. Parçalar arasında 200 karakter örtüşme bırakılır.

### 2d. Bağlam etiketi, dipnot bağlama ve kayıt

```python
for isaret in ISARET_RE.findall(madde_metni):          # maddedeki ⟦n⟧ işaretleri
    for n in isareti_coz(isaret, dipnotlar):           # "252627" → 25, 26, 27
        notlar.append(f"[{n}] {dipnotlar[n]}")
madde_metni = ISARET_RE.sub("", madde_metni)            # işaretleri metinden sil
...
kayit = {
    "id": f"{no}-m{madde_no}-{j}",
    "kanun_adi": ad, "madde": madde_no, "baslik": baslik, "parca": j,
    "metin": f"{etiket}\n{parca}",   # [İş Kanunu - Madde 15: Deneme süreli iş sözleşmesi]
    "notlar": notlar,                # embedding'e girmez, LLM'e verilir
}
```

- Maddedeki her dipnot işareti, sayfa altındaki aynı numaralı dipnotla eşleştirilip
  `notlar` alanına yazılır. Anayasa Mahkemesi iptal kararları gibi notlar böylece doğru
  maddeye gider.
- Her parçanın başına **bağlam etiketi** (contextual chunk header) eklenir; bir maddenin
  3. alt parçası da hangi maddeye ait olduğunu içerir.
- Sonuç: `data/chunks.jsonl`, 377 parça.

---

### 2e. Güncel ceza tablosunu maddeye bağlamak

TKHK m.77'deki para cezaları kanun metninde eskidir (fiyat etiketi cezası 2.200 TL). Her yıl
tebliğle güncellenen tutarlar PDF'in sonundaki tabloda (2026: 3.973 TL). Diğer ek tablolar
atılır, bu tablo m.77'nin notlarına eklenir:

```python
MADDEYE_BAGLI_TABLOLAR = {
    "6502": (re.compile(r"77 NCİ MADDESİNDEKİ İDARİ PARA CEZALARI"), "77"),
}
```

- Tablonun hangi tebliğle ve hangi tarihten itibaren geçerli olduğunu söyleyen açıklama
  12 punto italik. Önceki sürümde atılıyordu; artık kanun metniyle birlikte okunuyor. Kanun
  metninin hiçbir parçasının değişmediği, önceki ve sonraki `chunks.jsonl` karşılaştırılarak
  doğrulandı.
- Tablonun başına modelin okuyacağı bir açıklama eklenir: "Bir fıkrada birden çok tutar varsa,
  tutarlar fıkra metnindeki tutarlarla aynı sıradadır." Bu, oranlarla kontrol edildi.
- Tablo bulunamazsa `ingest.py` hata verir: PDF'in biçimi değişirse sessizce eski tutara dönülmez.

İş Kanunu ve KVKK PDF'lerinde böyle bir tablo yok. Onlar için prompt'taki tutar kuralı devreye
girer (bkz. 6. bölüm).

---

## 3. `embed.py`: vektöre çevirme ve kaydetme

```python
model = SentenceTransformer("BAAI/bge-m3")
vektorler = model.encode([k["metin"] for k in kayitlar], normalize_embeddings=True)
```

Her parça **bge-m3** ile 1024 sayılık bir vektöre çevrilir. `normalize_embeddings=True`
vektörlerin uzunluğunu 1'e eşitler; benzerlik yalnızca yöne (anlama) bağlı olur.

```python
kol = client.get_or_create_collection("mevzuat", configuration={"hnsw": {"space": "cosine"}})
kol.add(ids=..., embeddings=..., documents=..., metadatas=[{..., "notlar": "\n".join(...)}])
```

Vektörler, metinler ve metadata (kanun, madde, başlık, notlar) Chroma'ya kaydedilir.
Model bilgisayarda varsa `HF_HUB_OFFLINE` açılır (açılışta internete gidilmez);
koleksiyon her çalıştırmada baştan kurulur (aynı kayıt iki kez eklenmez).

### Embedding modeli ile LLM'in farkı

| | bge-m3 (embedding modeli) | LLM (ör. Gemini) |
|---|---|---|
| Çıktı | Sayı dizisi (vektör) | Metin |
| Görev | "Bu iki metin ne kadar benzer?" | "Bu metni oku, cevap yaz" |
| Boyut | ~570 milyon parametre, CPU'da çalışır | Milyarlarca parametre, API ile |
| Rolü | R: doğru maddeyi bul | G: maddeyi okuyup cevap yaz |

---

## 4. `search.py`: arama

```python
def ara(model, kol, soru, k=5, tekillestir=True):
    vektor = model.encode([soru], normalize_embeddings=True).tolist()
    sonuc = kol.query(query_embeddings=vektor, n_results=k * 4)
    for meta, metin, mesafe in zip(...):
        anahtar = (meta["kanun_no"], meta["madde"])
        if anahtar in goruldu:
            continue                     # aynı maddenin ikinci parçası: atla
        goruldu.add(anahtar)
        yield meta, metin, 1 - mesafe    # benzerlik = 1 - mesafe
        if len(goruldu) == k: return
```

1. Soru aynı modelle vektöre çevrilir.
2. Chroma en yakın 20 parçayı getirir.
3. **Tekilleştirme:** aynı maddenin parçalarından yalnızca en iyisi tutulur; ilk 5 sonucun
   hepsi farklı maddedir.
4. Sonucun yanındaki sayı **kosinüs benzerliğidir**, güven/olasılık değildir.

`python search.py -i` modeli bir kez yükleyip ardışık soru sormayı sağlar.

---

## 5. `eval/`: ölçüm

`test_seti.json`: günlük dille yazılmış 41 soru ve her birinin doğru maddesi (kanun
metninden doğrulandı), ayrıca cevabı veride olmayan 3 soru.

```python
sira = next((i + 1 for i, b in enumerate(bulunan) if b in s["dogru"]), None)
recall = {k: sum(1 for ... if sira and sira <= k) / n for k in (1, 3, 5)}
mrr = sum(1 / sira for ... if sira) / n
```

- **recall@k:** doğru madde ilk k sonuçta olan soruların oranı.
- **MRR:** sıralamayı da ölçer (1. sıra = 1, 2. sıra = 0,5, 3. sıra = 0,33…).
- `--kaydet` her ölçümü `gecmis.csv` dosyasına ekler; her değişikliğin etkisi sayıyla izlenir.
- `cevap_eval.py` cevapları ölçer (kod kontrolleri + hakem LLM). Hakem kararları
  `hakem_onbellek.json`'da, hakeme giden metnin sha256 özetiyle saklanır.
- `hakem_karsilastir.py` tekli ve 5'li grup hakemini bozulmuş cevaplarla karşılaştırır
  (bkz. öğrenilenler 7).
- `hakem_ilgisiz_testi.py` hakemin "ilgisiz kaynak" ölçütünü, ilgisiz cümle eklenmiş
  cevaplarla sınar.

---

## 6. `rag.py`: cevap üretme (LangChain + Gemini)

### Small-to-big: parçayla ara, maddenin tamamını ver

```python
def madde_tamami(kol, meta) -> str:
    kayitlar = kol.get(where={"$and": [{"kanun_no": meta["kanun_no"]}, {"madde": meta["madde"]}]}, ...)
    parcalar = sorted(..., key=lambda x: x[0]["parca"])
    ...
        govde = _birlestir(govde, metin.split("\n", 1)[1])   # örtüşen kısmı tekrar etme
```

Arama en iyi *parçayı* bulur; ama cevap o maddenin başka bir parçasında olabilir (ör. m.48'de
14 günlük cayma süresi 2. parçada). Bu yüzden LLM'e maddenin bütün parçaları birleştirilerek
verilir. `_birlestir`, parçalar arasındaki 200 karakterlik örtüşmenin iki kez yazılmasını önler.

### Prompt: modele ne yapacağını söylemek

```python
SISTEM_TALIMATI = """...Cevabını YALNIZCA <kaynaklar> içinde verilen kanun maddelerine dayandır.
1. Kaynaklarda olmayan bir bilgiyi kendi bilginden ekleme; tahmin yürütme.
2. Her bilginin sonunda kaynağını köşeli parantezle göster, ör. [İş K. m.15].
3. Kaynaklar soruyu cevaplamıyorsa yalnızca şunu yaz: "...cevabını bulamadım."
4. ...NOTLAR bölümü ... Anayasa Mahkemesi iptal kararlarını içerir. ... bunu cevapta belirt.
..."""
```

Her madde prompt'a `<madde kaynak="TKHK m.48"> metin + NOTLAR </madde>` biçiminde girer.
Kaynak adı etikette yazdığı için model doğru madde numarasını gösterebilir. Dipnotlar
embedding'e girmiyordu; burada, cevap üretilirken modele veriliyor.

**Para tutarları kuralı:** Notlarda güncel tablo varsa tutar oradan verilir. Yoksa
kanun metnindeki tutarın ardından sabit bir cümle yazılır: "(Bu, kanun metnindeki tutardır;
güncel tutar farklı olabilir.)" Cümlenin sabit olması, ölçümde kodla kontrol edilebilmesi için
(`TUTAR_UYARISI`, "bulamadım" cümlesindeki yaklaşımın aynısı). Prompt v3 ayrıca cümlenin
"kelimesi kelimesine" yazılmasını ve kuralın soruda sorulmayan, yan bilgi olarak geçen tutarlar
için de geçerli olmasını ister.

`eval/cevap_eval.py` içindeki `tutar_kontrolu`, bunu bütün cevaplarda ölçer:
- `TUTAR_RE` cevaptaki tutarları yakalar: "3.973 TL", "450 Türk Lirası", yazıyla
  "ikiyüzyirmi Türk Lirası", "30.000 (otuz bin) Türk Lirasının".
- Tutar geçen her satırda ya sabit uyarı ya da tablo tarihi ("2026 ... itibaren") aranır.
  Uyarı hemen sonraki dolu satırda da olabilir.
- Satır bazında bakılır, çünkü cevaplar madde işaretli; bir satır ≈ bir bilgi.
Sınırı: tarih geçen satırdaki tutarın gerçekten tablodan alındığını kontrol etmez; bunu
"beklenen" alanlı test soruları (3.973, 3.922) ölçer.

### LangChain zinciri (LCEL)

```python
cevap_zinciri = (
    RunnableLambda(lambda x: {"baglam": baglam_olustur(x["kaynaklar"]), "soru": x["soru"]})
    | PROMPT          # şablona yerleştir
    | llm             # Gemini'ye gönder
    | StrOutputParser()  # cevabı düz metne çevir
)
zincir = (
    RunnablePassthrough.assign(sorgular=RunnableLambda(lambda x: sorgulari_yaz(x["soru"])))
    | RunnablePassthrough.assign(kaynaklar=RunnableLambda(lambda x: bul(x["soru"], x["sorgular"])))
    | RunnablePassthrough.assign(cevap=cevap_zinciri)
)
sonuc = zincir.invoke({"soru": "..."})   # {"soru", "sorgular", "kaynaklar", "cevap"}
```

LangChain'de her adım bir **Runnable**'dır ve `|` ile birbirine bağlanır (LCEL: LangChain
Expression Language). `RunnablePassthrough.assign(...)` girdiyi olduğu gibi geçirip üzerine
yeni bir alan ekler. Böylece sonuçta hem cevap hem de kullanılan kaynaklar bulunur; kaynakları
ekranda gösterebilir, ileride ölçümde kullanabiliriz.

### LLM bağlantısı (`llm.py`)

Cevap üretimi ve query rewriting aynı modeli kullandığı için bağlantı tek dosyada:

```python
llm = ChatGoogleGenerativeAI(model="gemini-3-flash-preview", vertexai=True,
                             google_api_key=anahtar, temperature=0)
```

- `vertexai=True`: anahtar "Agent Platform API"ye (Vertex AI) kısıtlı; Gemini Developer API
  yolu 403 veriyor. Vertex AI express mode'da API anahtarıyla içerik üretilebilir ama model
  listelenemez.
- `temperature=0`: aynı soruya mümkün olduğunca aynı cevap; tutarlılık ölçüm için önemli.
- Gemini 3 cevaplamadan önce "düşünür" (reasoning token'ları); bu, kullanım raporunda ayrıca görünür.

### Query rewriting (`sorgu.py` + `search.ara_coklu`)

Sorun: kullanıcı "kapıya gelen satıcı" der, kanun "iş yeri dışında kurulan sözleşme" der.
bge-m3 bu iki ifadeyi yeterince yakın bulmuyor. Gemini ise hukuki terimleri biliyor. Arama
öncesinde ona soruyu kanunun diline çevirtiyoruz:

```python
class Sorgular(BaseModel):
    sorgular: list[str] = Field(description="1-3 kısa arama sorgusu, hukuki terimlerle")

zincir = ChatPromptTemplate.from_messages([("system", TALIMAT), ("human", "{soru}")]) \
         | llm.with_structured_output(Sorgular)
zincir.invoke({"soru": "Kapıya gelen bir satıcıdan ürün aldım, sözleşmeden dönebilir miyim?"})
# -> ["İşyeri dışında kurulan sözleşmelerde cayma hakkı",
#     "Tüketicinin Korunması Hakkında Kanun kapıdan satış cayma süresi"]
```

`with_structured_output` modelden serbest metin yerine Pydantic nesnesi ister; liste
ayrıştırmakla uğraşmayız.

Sonra **orijinal soru + yazımlar** ile ayrı ayrı aranır ve sonuçlar **Reciprocal Rank Fusion**
ile birleştirilir:

```python
for her_sorgunun_sonuclari in sonuc:
    for sira, madde in enumerate(maddeler, 1):
        rrf[madde] += 1 / (60 + sira)      # skor değil, SIRA önemli
```

- **Neden orijinal soru da var?** Yazım kötü olursa orijinal aramanın bulduğu maddeler kaybolmaz.
- **Neden skor yerine sıra?** İlk denemede her maddenin en yüksek skorunu aldık; genel bir
  yazım ("kişisel verilerin kanuni olmayan yollarla elde edilmesi") birçok maddeye yüksek
  skor verip sıralamayı ele geçirdi ve veri ihlali sorusunun doğru maddesi 6. sıraya düştü.
  RRF'de birçok sorguda üst sıralarda çıkan madde öne geçer.
- **Test sızıntısı:** Talimata "iade -> cayma hakkı" gibi örnekler yazmadık. Yazsaydık test
  sonuçları iyileşirdi ama sistemin gerçekten iyileştiğini değil, test sorularını ezberlediğini
  gösterirdi.
- **Önbellek:** Ölçümde yazımlar `eval/sorgu_onbellek.json`'a kaydedilir; tekrar ölçüm LLM
  çağırmaz, sonuç her seferinde aynı çıkar. `rag.py`'de kalıcı önbellek kapalıdır
  (kullanıcının soruları diske yazılmasın).

### Reranking (`rerank.py` + `search.ara_rerank`)

bge-m3 bir **bi-encoder**: soru ve madde ayrı ayrı vektöre çevrilir, vektörlerin benzerliğine
bakılır. Madde vektörleri önceden hesaplandığı için hızlıdır. Ama soru ve madde hiç birlikte
okunmaz. Reranker bir **cross-encoder**: soru + madde çiftini tek metin olarak okur ve 0-1 arası
ilgililik puanı verir. Daha isabetlidir ama her çift ayrı hesaplanır (CPU'da ~0.3 sn). Bu yüzden
iki aşama:

```
bge-m3 + RRF  ->  20 aday  ->  reranker puanı  ->  en iyi 5  ->  puanı < 0.1 olanlar atılır  ->  LLM
```

```python
def sorgu_metni(soru, yazimlar):
    return f"{soru} ({'; '.join(yazimlar)})" if yazimlar else soru   # ör. "Buzdolabı arızalı ... (ayıplı mal ...)"

puanlar = model.predict([(sorgu_metni(soru, yazimlar), metin) for metin in adaylar], batch_size=4)
```

- **Soru + yeniden yazımlar:** Yalnızca günlük dildeki soru verilince sıralama kötüleşti
  (recall@1 %93 -> %76); yazımlarla birlikte %100. Aramadaki kelime farkı sorunu, reranker için
  de geçerli.
- **Eşik 0.1:** Doğru maddelerin en düşük puanı 0.232, diğer adayların %44'ü < 0.1. Eşik bu
  dağılıma bakılarak, pay bırakılarak seçildi.
- **Hız:** Torch varsayılan olarak çekirdeklerin yarısını kullanıyordu; hepsini kullanmak ve küçük
  batch (dolgu israfı az) ~%40 hızlandırdı. Puanlar önbellekte: `eval/rerank_onbellek.json`
  (anahtar = sha256(model, sorgu, metin)); `rag.py`'de yalnızca bellekte.
- **Sınırı:** Reranker "konu aynı mı?" sorusunu cevaplar. "Kıdem tazminatı nasıl hesaplanır?"
  sorusunda taşeron işçilerine özgü m.112'ye 0.997 verir, çünkü metinde aynı ifade geçer.

### Arayüz ve akış (`app.py`)

LCEL zincirinde akış için kod değişikliği gerekmedi: `zincir.invoke(...)` yerine
`zincir.stream(...)` çağrılınca zincir her adımın çıktısını hazır olduğu anda verir:

```python
for parca in zincir.stream({"soru": soru}):
    # {"soru": ...}           hemen
    # {"sorgular": [...]}     yeniden yazım bitince
    # {"kaynaklar": [...]}    arama + reranker bitince
    # {"cevap": "İş söz"}     LLM'in her parçası, birçok kez
```

`RunnablePassthrough.assign` her yeni anahtarı ayrı bir parça olarak akıtır; LLM ve
`StrOutputParser` akışı destekler, bu yüzden cevap parça parça gelir. `app.py` ilk üç adımı bir
durum kutusunda (`st.status`) gösterir, cevap parçalarını `st.write_stream`'e verir.

- Modeller `st.cache_resource` ile bir kez yüklenir; Streamlit her etkileşimde betiği baştan
  çalıştırdığı için bu olmasa her soruda bge-m3 ve reranker yeniden yüklenirdi.
- Konuşma geçmişi `st.session_state`'te (yalnızca tarayıcı sekmesi açıkken; diske yazılmaz).
- Ölçülen süreler (README'de tablo): cevabın akan kısmı 0.1-2 sn, ondan önceki adımlar 15-30 sn.
  Akış beklemeyi kısaltmaz, nerede geçtiğini gösterir.

---

## 7. Ölçümden öğrenilenler

1. **Benzerlik skoru "cevap var mı?" sorusunu cevaplayamaz.** Cevabı veride olmayan
   kıdem tazminatı sorusu 0,72 aldı; cevaplı soruların medyanından yüksek. Bu kararı LLM verir.
2. **Asıl zorluk kelime farkı.** Kullanıcı "iade" der, kanun "cayma hakkı" der. Hukuki
   terimle sorulunca doğru madde açık farkla bulunur. Query rewriting ile recall@1 %83'ten
   %92'ye, recall@5 %97'den %100'e çıktı.
3. **Her düzeltme aramayı iyileştirmez ama veriyi düzeltebilir.** Dipnot ayırma metrikleri
   değiştirmedi; ama yanlış maddeye karışmış bir Anayasa Mahkemesi iptal notunu doğru
   yere taşıdı. Bu tür hataların zararı cevapta ortaya çıkar.
4. **Tahminler ölçülmeden doğru kabul edilmemeli.** Bağlam etiketinin belirli bir soruyu
   düzelteceği tahmini tutmadı; "dipnot numaraları hep italik" varsayımı yanlış çıktı.
5. **Arama hatası cevaba yansır.** "Kapıya gelen satıcı" sorusunda doğru madde ilk 5'te
   olmadığı için model (doğru şekilde, uydurmadan) "bulamadım" dedi. Cevap kalitesinin üst
   sınırı arama kalitesidir. Query rewriting'den sonra aynı soru doğru cevaplanıyor.
6. **Hakem LLM'e de üreticinin gördüğü bağlamın aynısı verilmeli.** Hakeme dipnotları
   vermeyi unutunca dipnotlardan gelen doğru bilgiler "uydurma" sayıldı (7/39). Ölçüm
   aracındaki hata, sistemde hata varmış gibi görünür.
7. **Bir ölçüm aracını sınamak için hata içeren örnek gerekir.** Grup hakemi, tekli hakemle
   44/44 uyumlu çıktı; ama bütün cevaplar "evet"ti, yani uyum hiçbir şey kanıtlamıyordu.
   Kasıtlı olarak bozulmuş 10 cevapla sınanınca grup hakemi 3'ünü kaçırdı (tekli: 0). Bu
   yönteme "pertürbasyon testi" denir: doğru olduğunu bildiğin cevabı bilerek bozarsın ve
   ölçüm aracının bunu fark edip etmediğine bakarsın.
8. **`temperature=0` aynı cevabı garanti etmez.** Aynı prompt'la iki çalıştırmada 44 cevabın
   yalnızca 7-8'i birebir aynı çıktı (arama sonuçları 44'ünde aynı). Bu yüzden tek bir çalıştırmadaki
   küçük farklar (1-2 soru) iyileşme sayılmamalı.

9. **Dokümandan okunan sınırlar da ölçülmeli.** "Dakikada 10 istek" sınırına göre her
   çağrıdan önce 6 sn bekleniyordu; tam ölçüm ~9 dk sürüyordu. 20 + 40 eşzamanlı küçük
   istekle test edilince hiç 429 gelmedi. Çağrılar artık `paralel.py` ile aynı anda 8'er
   gidiyor (thread havuzu: beklemenin çoğu ağda olduğu için thread'ler yeterli). Paylaşılan
   şeyler kilitle korunuyor: önbellek dosyaları, bge-m3 ve Chroma (`YEREL_KILIT`).
10. **Her prompt kuralı işe yaramaz; etkisiz olanı geri almak da bir sonuçtur.** "İlgisiz bilgi
    ekleme" kuralı ölçülen hiçbir şeyi değiştirmedi. Model ilgisiz bilgiyi tanıyıp yine yazdı:
    kurallar birbiriyle çekişebiliyor ("kısmen cevaplıyorsan cevaplanabilen kısmı yaz").
    Etkisiz kural bırakılırsa prompt zamanla şişer ve hangi kuralın ne yaptığı bilinmez hale gelir.
11. **Paralel çağrının etkisi:** hakemli tam ölçüm (88 çağrı) ~9-10 dk'dan 139 sn'ye indi,
    hiç 429 gelmedi.
12. **Aynı model, girdiye göre faydalı da zararlı da olabilir.** Reranker yalnızca
    orijinal soruyla aramayı kötüleştirdi, yeniden yazımlarla birlikte mükemmelleştirdi.
    "Reranker ekledik, işe yaramadı" sonucuna ilk ölçümde varmak yanlış olurdu. Önce neden
    kötüleştiğine dair bir tahmin kuruldu (kelime farkı), sonra o tahmin test edildi.
13. **En iyi düzeltme bazen veride.** Kıdem sorusunda prompt kuralı da reranker da işe
    yaramadı; çünkü sorunun cevabı veride yoktu ve sistem en yakın şeyi (taşeron kuralı) buldu.
    1475 m.14 eklenince soru doğru cevaplandı. Yeni kanunu eklemek için `download.py`'ye bir
    satır yetti; ama eski kanunun biçimi (madde aralıkları, ":" ile biten başlıklar) parçalama
    kodunda iki küçük değişiklik gerektirdi ve diğer kanunların parçalarının değişmediği
    karşılaştırılarak doğrulandı.

---

## 8. Proje düzeni

- **Sanal ortam (`.venv`):** paketler projeye özel kurulur.
- **`.gitignore`:** `.venv`, `data/` (scriptlerle yeniden üretilebilir) ve `.env`
  (API anahtarı) GitHub'a gönderilmez.
- **`.env.example`:** API anahtarı dosyasının şablonu.
- **`.streamlit/config.toml`:** arayüz yalnızca `localhost`'ta açılır; kullanım istatistiği kapalı.
- **`check_gemini.py`:** API anahtarının çalıştığını test eder (anahtarı yazdırmaz).
  Anahtar Vertex AI express mode üzerinden `gemini-3-flash-preview` ile çalışır.
