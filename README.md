# Mevzuat RAG

Türk mevzuatı üzerinde soru-cevap yapan bir RAG (Retrieval-Augmented Generation) sistemi.
LLM, RAG ve vektör araması konularını adım adım öğrenmek için geliştirilen bir proje.

**Kapsanan kanunlar:** 4857 sayılı İş Kanunu, 6502 sayılı Tüketicinin Korunması Hakkında Kanun,
6698 sayılı Kişisel Verilerin Korunması Kanunu (kaynak: [mevzuat.gov.tr](https://www.mevzuat.gov.tr)).

## Nasıl çalışır?

Her adımın kod parçalarıyla ayrıntılı anlatımı: [docs/NASIL_CALISIR.md](docs/NASIL_CALISIR.md)

```
download.py   PDF'leri mevzuat.gov.tr'den indirir           -> data/pdf/
ingest.py     PDF'leri madde bazında parçalara böler        -> data/chunks.jsonl
embed.py      Parçaları bge-m3 ile vektöre çevirir          -> data/chroma/
search.py     Soruya en yakın maddeleri bulur
rag.py        Bulunan maddelere dayanarak Gemini ile cevap üretir (LangChain)
```

### Tasarım kararları

- **Madde bazlı parçalama:** Sabit uzunlukta parçalar yerine her kanun maddesi bir parça.
  Madde başlığı da parçaya dahil ("Yıllık ücretli izin hakkı ve izin süreleri / Madde 53 - ...").
  1500 karakteri aşan maddeler 200 karakter örtüşmeyle alt parçalara bölünür; kesim
  fıkra başı, cümle sonu veya kelime sınırında yapılır.
- **Bağlam etiketi (contextual chunk header):** Her parçanın başında
  `[Tüketicinin Korunması Hakkında Kanun - Madde 48: Mesafeli sözleşmeler]` gibi bir etiket
  bulunur. Böylece bir maddenin 3. alt parçası da hangi maddeye ait olduğunu "bilir".
- **Dipnotlar metinden ayrılır, maddeye not olarak bağlanır:** PDF'teki yazı boyutu ve konum
  bilgisiyle ayrım yapılır (kanun metni 12 punto; metin içi dipnot işaretleri 7-8 punto;
  sayfa altı dipnotları 11 punto italik ve numarasıyla aynı satırda). Metindeki işaret
  (`aykırılık³⁴`) ile sayfa altındaki 34 numaralı dipnot eşleştirilir ve maddenin `notlar`
  alanına yazılır. Notlar embedding'e girmez (aramayı bozmasın), cevap üretirken LLM'e
  verilecek; çünkü bazıları hükmün geçerliliğini değiştirir (ör. Anayasa Mahkemesi iptal
  kararları). 3 kanundaki 82 dipnotun tamamı bağlanıyor.
- **Embedding modeli:** [BAAI/bge-m3](https://huggingface.co/BAAI/bge-m3), yerelde çalışan ve
  Türkçede iyi sonuç veren çok dilli bir model. API anahtarı gerekmez.
- **Vektör veritabanı:** Chroma (yerel, cosine benzerliği).
- **Tekilleştirme:** Uzun maddelerin birden çok parçası ilk sonuçları kaplamasın diye
  k*4 parça çekilir ve her maddenin yalnızca en yüksek skorlu parçası tutulur.
- **Small-to-big:** Arama en iyi *parçayı* bulur, LLM'e maddenin *tamamı* (örtüşmeler
  atılarak birleştirilmiş) ve dipnotları verilir.
- **LLM:** `gemini-3-flash-preview` (Vertex AI express mode, API anahtarıyla), sıcaklık 0.
  Prompt, cevabın yalnızca verilen maddelere dayanmasını, her bilgiye `[İş K. m.15]` gibi
  kaynak eklenmesini, cevap yoksa "bulamadım" denmesini ve iptal/değişiklik notlarının
  belirtilmesini ister.

## Kurulum

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe download.py
.\.venv\Scripts\python.exe ingest.py
.\.venv\Scripts\python.exe embed.py     # ilk çalıştırmada ~2 GB model indirir
```

Cevap üretimi (`rag.py`) için `.env.example` dosyasını `.env` olarak kopyalayıp Google Cloud
API anahtarını ekleyin. Anahtarı test etmek için: `python check_gemini.py`

## Kullanım

```powershell
.\.venv\Scripts\python.exe search.py "deneme süresi en fazla ne kadar olabilir"
.\.venv\Scripts\python.exe search.py -i    # etkileşimli mod
```

Örnek çıktı:

```
### deneme süresi en fazla ne kadar olabilir
  0.697  İş Kanunu              m.15         Deneme süreli iş sözleşmesi
  0.559  İş Kanunu              m.53         Yıllık ücretli izin hakkı ve izin süreleri
```

Soldaki sayı soru ile madde arasındaki cosine benzerliğidir (güven olasılığı değildir).

### Cevap üretme

```powershell
.\.venv\Scripts\python.exe rag.py "İnternetten aldığım kıyafeti kaç gün içinde iade edebilirim?"
.\.venv\Scripts\python.exe rag.py -i
```

Örnek cevap (kısaltılmış):

```
İnternet üzerinden yaptığınız alışverişler "mesafeli sözleşme" olarak kabul edilir.
* Herhangi bir gerekçe göstermeksizin 14 gün içinde sözleşmeden cayma hakkınız
  bulunmaktadır [TKHK m.48].
...
Önemli Not: ... Anayasa Mahkemesi tarafından iptal edilmiştir. Ancak bu iptal kararı
2 Mart 2027 tarihinde yürürlüğe girecektir ... [TKHK m.48, Not 14].
```

İlk denemelerde gözlenenler:

| Soru | Davranış |
|---|---|
| Deneme süresi en fazla kaç ay? | Doğru (2 ay, TİS ile 4 ay), kaynaklı |
| İnternetten iade kaç gün? | Doğru (14 gün). Doğru madde aramada 5. sıradaydı; madde tamamı verildiği için cevap bulundu. Dipnottaki iptal kararını da doğru tarihle aktardı |
| Evlenince kaç gün izin? | Doğru (3 gün) ve m.46/m.55 ile ilişkiyi kendisi kurdu (doğrulandı) |
| Kıdem tazminatı nasıl hesaplanır? (veride yok) | Genel formülün olmadığını açıkça söyledi, uydurmadı; ama ilgisiz ayrıntılarla (KVKK personeli) uzattı |
| Kapıya gelen satıcı, dönebilir miyim? | "Bulamadım" dedi. Uydurmadı, ama doğru madde (m.47) aramada ilk 5'te değildi; arama hatası cevaba yansıdı |

## Değerlendirme

[eval/test_seti.json](eval/test_seti.json): günlük dille yazılmış 36 soru ve her birinin doğru
maddesi (kanun metninden doğrulandı), ayrıca cevabı veride olmayan 3 soru.

```powershell
.\.venv\Scripts\python.exe eval\eval.py --kaydet "açıklama"
```

| Değişiklik | recall@1 | recall@3 | recall@5 | MRR |
|---|---|---|---|---|
| Başlangıç | 83% | 92% | 94% | 0.885 |
| Alt parçalara bağlam etiketi + sınırda kesme | 86% | 92% | 94% | 0.903 |
| Dipnotlar metinden ayrılıp maddeye not olarak bağlandı | 83% | 92% | 94% | 0.884 |
| Sonuçlar madde bazında tekilleştirildi | 83% | 94% | 97% | 0.889 |

Tüm geçmiş: [eval/gecmis.csv](eval/gecmis.csv)

### Cevap değerlendirmesi

`eval.py` aramayı, [eval/cevap_eval.py](eval/cevap_eval.py) üretilen cevapları ölçer:

```powershell
.\.venv\Scripts\python.exe eval\cevap_eval.py                     # kod tabanlı kontroller (~36 çağrı, ~4 dk)
.\.venv\Scripts\python.exe eval\cevap_eval.py --hakem --kaydet "x" # + hakem LLM (~78 çağrı, ~8 dk)
.\.venv\Scripts\python.exe eval\cevap_eval.py --hakem-dosya eval\cevap_sonuclari\<dosya>.jsonl  # kayıtlı cevapları yeniden puanla
```

- **Kod tabanlı kontroller** (ücretsiz, kesin): kaynak gösterildi mi, doğru madde kaynak gösterildi mi,
  "bulamadım" dendi mi, doğru madde LLM'e hiç verildi mi (hata aramada mı üretimde mi?).
- **Hakem LLM** (isteğe bağlı): cevabı doğru maddenin metniyle karşılaştırıp doğru/kısmen/hayır ve
  uydurma var/yok kararı verir. Hakem, cevabı üreten modelin aynısıdır.
- Dakikada 10 istek sınırına göre çağrılar otomatik yavaşlatılır; 429 hatasında beklenip tekrar denenir.

| Sürüm | Kaynak gösterdi | Doğru madde kaynak | Cevapsız soruda "bulamadım" | Hakem: doğru | Hakem: uydurma |
|---|---|---|---|---|---|
| Prompt v1 | 97% | 97% (35/36) | 67% (2/3) | 97% (35/36) | 0/39 |

- Tek başarısız cevaplı soru (kapıdan satış) bir **arama hatası**: doğru madde LLM'e hiç verilmedi;
  model uydurmak yerine "bulamadım" dedi.
- Cevapsız 3 sorunun 2'sinde tam "bulamadım" cümlesi; kıdem sorusunda genel formülün
  kaynaklarda olmadığını açıkça söyledi ama ilgili özel durumları sıraladı.

#### Hakem neden tek başına yeterli değil

1. **İlk sürümde ölçüm hatası:** hakeme dipnotlar verilmemişti; dipnotlardan alınan doğru bilgiler
   (Anayasa Mahkemesi kararları, tarihler) 7 cevapta "uydurma" sayıldı. Hakem, üreticinin gördüğü
   bağlamın aynısını görecek şekilde düzeltildi; uydurma 7/39 → 0/39.
2. **Hakemin kaçırdıkları (elle kontrolde bulundu):**
   - *Eski ceza tutarı:* fiyat etiketi sorusunda 2.200 TL cezası kanun metninde yazıyor, ama m.77'nin
     dipnotu güncel (2026) tutarların PDF sonundaki tabloda olduğunu söylüyor; o tablo `ingest.py`'de
     kesildiği için model güncel tutara erişemedi. Hakem "evet" dedi.
   - *İlgisiz bilgi:* bazı cevaplar soruyla ilgisiz maddeleri de anlatıyor (ör. KVKK sorusunda İş
     Kanunu'ndaki özlük dosyası). Talimat bunu "kısmen" saymasını istese de hakem "evet" dedi.
   Sonuç: hakem kaba bir filtre; "evet" demediği cevaplar ve rastgele örnekler elle kontrol edilmeli.

Tüm geçmiş: [eval/cevap_gecmis.csv](eval/cevap_gecmis.csv), her çalıştırmanın cevapları:
[eval/cevap_sonuclari/](eval/cevap_sonuclari/)

### Öğrenilenler

- **Benzerlik skoru "cevap var mı?" sorusunu cevaplayamaz.** "Kıdem tazminatı nasıl hesaplanır?"
  sorusunun cevabı veride yok, ama en yüksek skoru (0.72), cevaplı soruların medyanından (0.69)
  yüksek. Basit bir skor eşiği işe yaramaz; bu kararı LLM vermeli.
- **Asıl zorluk kelime farkı.** Kullanıcı "iade" der, kanun "cayma hakkı" der. Soru hukuki terimle
  sorulunca doğru madde açık farkla bulunuyor (0.73'e karşı 0.58), günlük dille sorulunca
  kaçırılıyor. Çözüm adayı: LLM ile sorguyu hukuk diline çevirme (query rewriting).
- **Dipnot temizliği aramayı ölçülebilir şekilde değiştirmedi** (fark tek soru, gürültü
  seviyesinde), ama veriyi düzeltti: dipnotlar sayfada fiziksel olarak denk geldikleri maddeye
  karışıyordu. Örneğin m.47/A'nın bir fıkrasını iptal eden Anayasa Mahkemesi kararı notu
  m.48'in metninin içindeydi. Bu tür hataların zararı aramada değil, cevapta ortaya çıkar.
- **Bilinen sorun:** pypdf italik dipnot metinlerinde bazı kelimelerin içine boşluk koyuyor
  ("t arihli", "s ayılı"). LLM için okunabilir, ama gerekirse ayrıca düzeltilebilir.

## Yol haritası

- [x] PDF indirme ve madde bazlı parçalama
- [x] Embedding ve vektör araması
- [x] Değerlendirme seti ve ölçüm (recall@k, MRR)
- [x] Alt parçalara bağlam etiketi
- [x] Dipnotları metinden ayırıp maddeye not olarak bağlama
- [x] Sonuçları madde bazında tekilleştirme
- [x] LLM ile cevap üretme (LangChain + Gemini; kaynak göstererek, cevap yoksa "bulamadım" diyerek)
- [x] Cevap kalitesini ölçme (kod tabanlı kontroller + LLM-as-judge)
- [ ] Prompt: soruyla ilgisiz maddeleri cevaba katmasın
- [ ] Güncel idari para cezası tablolarını (m.77 eki) veriye eklemek
- [ ] Query rewriting (günlük dil -> hukuki terim)
- [ ] 1475 sayılı kanun (kıdem tazminatı)
- [ ] Hybrid search (BM25 + vektör) ve reranking
