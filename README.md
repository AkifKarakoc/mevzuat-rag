# Mevzuat RAG

Türk mevzuatı üzerinde soru-cevap yapan bir RAG (Retrieval-Augmented Generation) sistemi.
LLM, RAG ve vektör araması konularını adım adım öğrenmek için geliştirilen bir proje.

> [!WARNING]
> **Hukuki dayanağı yoktur.** Bu proje yalnızca öğrenme amaçlı bir yazılım denemesidir. Ürettiği
> cevaplar hukuki görüş veya hukuki danışmanlık değildir; hiçbir hukuki işlemde, uyuşmazlıkta,
> başvuruda veya kararda dayanak olarak kullanılamaz.
>
> - Cevaplar bir yapay zekâ modeli tarafından üretilir; yanlış, eksik veya yanıltıcı olabilir.
> - Yalnızca birkaç kanunu kapsar. Yönetmelikler, tebliğler, içtihatlar ve diğer mevzuat yoktur.
> - Kanun metinleri belirli bir tarihte indirilmiştir; sonraki değişiklikler ve güncel tutarlar
>   yansımamış olabilir.
>
> Hukuki bir sorununuz varsa bir avukata veya yetkili kuruma başvurun. Güncel ve resmî metin
> için [mevzuat.gov.tr](https://www.mevzuat.gov.tr) esas alınmalıdır.

**Kapsanan kanunlar:** 4857 sayılı İş Kanunu, 6502 sayılı Tüketicinin Korunması Hakkında Kanun,
6698 sayılı Kişisel Verilerin Korunması Kanunu ve 1475 sayılı (eski) İş Kanunu'nun hâlâ
yürürlükteki tek maddesi olan m.14 kıdem tazminatı (kaynak: [mevzuat.gov.tr](https://www.mevzuat.gov.tr)).

## Nasıl çalışır?

Her adımın kod parçalarıyla ayrıntılı anlatımı: [docs/NASIL_CALISIR.md](docs/NASIL_CALISIR.md)

```
download.py   PDF'leri mevzuat.gov.tr'den indirir           -> data/pdf/
ingest.py     PDF'leri madde bazında parçalara böler        -> data/chunks.jsonl
embed.py      Parçaları bge-m3 ile vektöre çevirir          -> data/chroma/
sorgu.py      Soruyu LLM ile hukuki terimlere çevirir (query rewriting)
search.py     Soruya en yakın maddeleri bulur
llm.py        Gemini bağlantısı (tek yerde)
rag.py        Bulunan maddelere dayanarak Gemini ile cevap üretir (LangChain)
app.py        Tarayıcıda soru-cevap arayüzü; cevap akarak gelir (Streamlit)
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
  kararları). İlk 3 kanundaki 82 dipnotun tamamı bağlanıyor.
- **1475 sayılı kanun:** 4857 ile yürürlükten kalktı, ama kıdem tazminatını düzenleyen m.14
  hâlâ yürürlükte; kıdem tazminatının hesabı yalnızca burada. PDF'te diğer maddeler
  "Madde 15-110- (Mülga ...)" gibi aralıklarla geçiyor; bunlar kayıt olarak eklenmiyor (tek madde
  değiller). Eski kanunlarda madde başlığı iki noktayla biter ("Kıdem tazminatı:"); parçalama
  bunu tanıyacak şekilde genişletildi. Diğer 3 kanunun 377 parçası değişmedi (karşılaştırıldı).
  Kaynak etiketi `[1475 s.K. m.14]`.
- **Güncel ceza tablosu maddeye bağlanır:** TKHK PDF'inin sonunda m.77'deki para cezalarının
  2026 tutarlarını gösteren resmi tablo var (fiyat etiketi cezası metinde 2.200 TL, tabloda
  3.973 TL). Diğer ek tablolar (değişiklik listeleri, kadro cetveli) atılır, bu tablo m.77'nin
  notlarına eklenir. Tablodaki tutarların fıkra metnindeki tutarlarla aynı sırada olduğu
  oranlarla kontrol edildi (ör. 8. fıkradaki 5 milyon ve 500 bin TL'nin ikisi de ×19,87).
- **Embedding modeli:** [BAAI/bge-m3](https://huggingface.co/BAAI/bge-m3), yerelde çalışan ve
  Türkçede iyi sonuç veren çok dilli bir model. API anahtarı gerekmez.
- **Vektör veritabanı:** Chroma (yerel, cosine benzerliği).
- **Tekilleştirme:** Uzun maddelerin birden çok parçası ilk sonuçları kaplamasın diye
  k*4 parça çekilir ve her maddenin yalnızca en yüksek skorlu parçası tutulur.
- **Query rewriting:** Arama öncesinde LLM, günlük dildeki soruyu kanunun diline çeviren 1-3
  kısa sorgu yazar ("kapıya gelen satıcı" -> "işyeri dışında kurulan sözleşmelerde cayma
  hakkı"). Orijinal soru ve yazımların her biriyle ayrı arama yapılır, sonuçlar
  **Reciprocal Rank Fusion** (RRF) ile birleştirilir: her maddenin puanı, her sorgudaki sırasına
  göre `Σ 1/(60 + sıra)`. Orijinal soru da aramada kaldığı için kötü bir yazım, doğru bulunan
  maddeleri kaybettirmez. Talimatta test setinden örnek **yoktur** (test sızıntısı olmasın).
  Bedeli: soru başına +1 LLM çağrısı (~1-2 sn).
- **Reranking (`rerank.py`):** RRF'nin bulduğu 20 aday, `BAAI/bge-reranker-v2-m3` ile
  yeniden puanlanır (yerel cross-encoder, ~2 GB, ücretsiz). bge-m3 soruyu ve maddeyi ayrı ayrı
  vektöre çevirir; reranker ikisini **birlikte** okuyup 0-1 arası ilgililik puanı verir.
  Reranker'a soru, yeniden yazımlarla birlikte verilir. En iyi 5'ten puanı **0.1'in altında**
  kalanlar LLM'e verilmez; hiçbiri geçmezse LLM'e kaynak gitmez ve model "bulamadım" der.
  Bedeli: CPU'da soru başına ~6 sn (ölçümde puanlar önbellekte).
- **Small-to-big:** Arama en iyi *parçayı* bulur, LLM'e maddenin *tamamı* (örtüşmeler
  atılarak birleştirilmiş) ve dipnotları verilir.
- **LLM:** `gemini-3-flash-preview` (Vertex AI express mode, API anahtarıyla), sıcaklık 0.
  Prompt, cevabın yalnızca verilen maddelere dayanmasını, her bilgiye `[İş K. m.15]` gibi
  kaynak eklenmesini, cevap yoksa "bulamadım" denmesini ve iptal/değişiklik notlarının
  belirtilmesini ister. Para tutarları için: notlarda güncel tablo varsa tutarı oradan versin,
  yoksa kanun metnindeki tutarın ardından sabit bir uyarı yazsın ("güncel tutar farklı
  olabilir"). İş Kanunu'nda 2012'den kalma "125 Türk Lirası" gibi tutarlar var.

## Kurulum

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe download.py
.\.venv\Scripts\python.exe ingest.py
.\.venv\Scripts\python.exe embed.py     # ilk çalıştırmada ~2 GB model indirir
```

Cevap üretimi (`rag.py`) için `.env.example` dosyasını `.env` olarak kopyalayıp Google Cloud
API anahtarını ekleyin. Anahtarı test etmek için: `python check_gemini.py` `rag.py` ilk çalıştırmada
reranker modelini de indirir (~2 GB).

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

### Arayüz

```powershell
.\.venv\Scripts\python.exe -m streamlit run app.py
```

Tarayıcıda http://localhost:8501 açılır. Her soruda adımlar geldikçe gösterilir (arama sorguları,
bulunan maddeler), cevap kelime kelime akar; altında kaynak maddelerin tam metni (açılır kutu,
reranker puanıyla) ve her adımın süresi yazar. Arayüz yalnızca bu bilgisayardan erişilebilir
(`.streamlit/config.toml`: `address = "localhost"`); Streamlit varsayılan olarak bütün ağ
arayüzlerini dinler ve yerel ağdaki biri senin API anahtarınla soru sorabilirdi. Kullanıcı
soruları diske yazılmaz.

**Akış (streaming) beklemeyi kısaltmaz, görünür yapar.** Ölçülen iki soru:

| Soru | Yeniden yazım | Arama + reranker | İlk kelime | Cevabın kalanı | Toplam |
|---|---|---|---|---|---|
| Askerlik ve kıdem (ilk soru) | 4.4 sn | 13.4 sn | 12.4 sn | 2.1 sn | 32.4 sn |
| Kira (cevapsız, 0 madde) | 5.9 sn | 7.2 sn | 3.0 sn | 0.1 sn | 16.2 sn |

Cevabın yazılması (akan kısım) 0.1-2 sn; beklemenin neredeyse tamamı ondan önce: LLM'in ilk
kelimesine kadar geçen süre ve CPU'daki reranker. Yani akış burada küçük bir kazanç; asıl
hızlanma bu iki adımda aranmalı.

### Cevap üretme (komut satırı)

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
| Kapıya gelen satıcı, dönebilir miyim? | İlk sürümde "bulamadım" dedi: doğru madde (m.47) aramada ilk 5'te değildi. Query rewriting'den sonra doğru cevaplanıyor (14 gün) |

## Değerlendirme

[eval/test_seti.json](eval/test_seti.json): günlük dille yazılmış 46 soru ve her birinin doğru
maddesi (kanun metninden doğrulandı), ayrıca cevabı veride olmayan 3 soru. 5 soru ceza
tutarları hakkında; bunlarda cevapta geçmesi gereken ifade de (`beklenen`) yazılı. 5 soru
kıdem tazminatı (1475 m.14) hakkında. Cevapsız sorulardan biri ("İşsizlik maaşı için kaç gün
çalışmak gerekir?") bilerek iş hukukuna komşu seçildi: cevabı başka bir kanunda.

```powershell
.\.venv\Scripts\python.exe eval\eval.py --kaydet "açıklama"
```

| Değişiklik | recall@1 | recall@3 | recall@5 | MRR |
|---|---|---|---|---|
| Başlangıç | 83% | 92% | 94% | 0.885 |
| Alt parçalara bağlam etiketi + sınırda kesme | 86% | 92% | 94% | 0.903 |
| Dipnotlar metinden ayrılıp maddeye not olarak bağlandı | 83% | 92% | 94% | 0.884 |
| Sonuçlar madde bazında tekilleştirildi | 83% | 94% | 97% | 0.889 |
| Query rewriting, en yüksek skorla birleştirme | 94% | 97% | 97% | 0.963 |
| Query rewriting, RRF ile birleştirme (**kullanılan**) | 92% | **100%** | **100%** | 0.954 |
| Aynısı, test seti 41 soruya genişletildi | 93% | 100% | 100% | 0.959 |
| + reranker, yalnızca orijinal soruyla | 76% | 90% | 98% | 0.846 |
| + reranker, soru + yeniden yazımlarla (**kullanılan**) | **100%** | **100%** | **100%** | **1.000** |
| + 1475 m.14 eklendi, 46 soru (+5 kıdem) | 100% | 100% | 100% | 1.000 |

`--yeniden-yaz` seçeneği aramayı query rewriting ile ölçer. Yazımlar
[eval/sorgu_onbellek.json](eval/sorgu_onbellek.json)'da saklanır: tekrar ölçüm LLM çağırmaz ve
sonuç her seferinde aynı çıkar.

**İki birleştirme yönteminden neden RRF?** "En yüksek skor" yönteminde genel bir yazım
("kişisel verilerin kanuni olmayan yollarla elde edilmesi") birçok maddeye yüksek skor verip
sıralamayı ele geçirdi; veri ihlali sorusunun doğru maddesi 6. sıraya düştü ve LLM'e hiç
verilmeyecekti. RRF ise birden çok sorguda üst sıralarda çıkan maddeyi öne alıyor. LLM'e ilk 5
madde verildiği için asıl önemli ölçü recall@5: RRF'de tüm doğru maddeler ilk 5'te.
Dürüst not: iki yöntem arasındaki fark 1-2 soru; 36 soruluk sette bu, gürültüye yakın.
RRF'yi seçmemin asıl sebebi yukarıdaki somut hata mekanizması.

**Reranker: aynı model, iki çok farklı sonuç.** Reranker'a kullanıcının günlük dildeki sorusu
verilince arama **kötüleşti** (recall@1 %93 -> %76). "Buzdolabı arızalı" ile "ayıplı mal"
arasındaki köprü reranker'da da yok. Soru, LLM'in hukuki terimlerle yazdığı sorgularla
birlikte verilince recall@1 %100'e çıktı. Ayrıca doğru maddelerin reranker puanları ayrıştı:
en düşük 0.232, çoğu > 0.9. Diğer adayların %44'ü < 0.1. Bu, filtre eşiğine imkân verdi (yalnızca
orijinal soruyla doğru maddelerin %13'ü 0.01'in bile altında kalıyordu; eşik kullanılamazdı).
Dürüst notlar: (1) %93 -> %100, 41 soruda 3 soruluk fark. (2) İki varyasyon deneyip iyisini
seçtik; hafif bir "test setine bakarak seçme" etkisi var. Tasarım gerekçesi ise önceden belliydi
(arama da hukuki terim olmadan başarısızdı). (3) Eşik (0.1) test setindeki puanlara bakılarak,
en düşük doğru puanın yarısının da altında seçildi. Yeni sorularda doğru madde 0.1'in altında
kalabilir.

Tüm geçmiş: [eval/gecmis.csv](eval/gecmis.csv)

### Cevap değerlendirmesi

`eval.py` aramayı, [eval/cevap_eval.py](eval/cevap_eval.py) üretilen cevapları ölçer:

```powershell
.\.venv\Scripts\python.exe eval\cevap_eval.py                     # kod tabanlı kontroller (~36 çağrı, ~4 dk)
.\.venv\Scripts\python.exe eval\cevap_eval.py --hakem --kaydet "x" # + hakem LLM (~78 çağrı, ~8 dk)
.\.venv\Scripts\python.exe eval\cevap_eval.py --hakem-dosya eval\cevap_sonuclari\<dosya>.jsonl  # kayıtlı cevapları yeniden puanla
```

- **Kod tabanlı kontroller** (ücretsiz, kesin): kaynak gösterildi mi, doğru madde kaynak gösterildi mi,
  "bulamadım" dendi mi, doğru madde LLM'e hiç verildi mi (hata aramada mı üretimde mi?),
  ve **tutar kuralı**: bütün cevaplarda para tutarı geçen her satırda güncel tablo tarihi
  ("2026 ... itibaren") ya da sabit uyarı var mı (uyarı hemen sonraki satırda da olabilir).
- **Hakem LLM** (isteğe bağlı): cevabı doğru maddenin metniyle karşılaştırıp doğru/kısmen/hayır ve
  uydurma var/yok kararı verir. Hakem, cevabı üreten modelin aynısıdır.
- LLM çağrıları **paralel** yapılır (aynı anda 8, `--eszamanli` ile değişir; `paralel.py`).
  Eskiden "dakikada 10 istek" sınırı varsayılıp her çağrıdan önce 6 sn bekleniyordu; hakemli tam
  ölçüm ~9 dk sürüyordu. Ölçünce sınırın olmadığı görüldü: 60 eşzamanlı istekte hiç 429 gelmedi.
  429 gelirse yine beklenip tekrar denenir. Embedding modeli ve Chroma bir kilitle sırayla kullanılır.

| Sürüm | Kaynak gösterdi | Doğru madde kaynak | Cevapsız soruda "bulamadım" | Hakem: doğru | Hakem: uydurma |
|---|---|---|---|---|---|
| Prompt v1 | 97% | 97% (35/36) | 67% (2/3) | 97% (35/36) | 0/39 |
| Prompt v1 + query rewriting (RRF) | 100% | **100% (36/36)** | 67% (2/3) | 100% (36/36) | 0/39 |
| Prompt v2 (tutar kuralı) + m.77 güncel tablo, 44 soru | 100% | 100% (41/41) | 67% (2/3) | 100% (41/41) | 0/44 |
| Prompt v3 (uyarı her tutarda, kelimesi kelimesine) | 100% | 100% (41/41) | 67% (2/3) | 100% (41/41) | 0/44 |
| Prompt v4 (ilgisiz bilgi kuralı; etkisiz, geri alındı) | 100% | 100% (41/41) | 67% (2/3) | 100% (41/41) | 0/44 |
| Reranker + eşik 0.1 | 100% | 100% (41/41) | 67% (2/3) | 100% (41/41) | 0/44 |
| + 1475 m.14, 49 soru | 100% | 100% (46/46) | **100% (3/3)** | 100% (46/46) | 0/49 |

**1475 m.14 eklendikten sonra** (elle kontrol edildi): kıdem tazminatının hesabı, evlilik
(kadın işçi, 1 yıl içinde), askerlik, yan menfaatler (yemek/yol) ve tavan soruları m.14'ten doğru
cevaplanıyor. Cevapsız 3 sorunun 3'ünde de ilk kez "bulamadım" dendi. Küçük kusurlar: hesaplama
cevabında kanundaki "yüzde usulü" yerine "prim" yazılmış; askerlik cevabındaki "en az bir tam yıl
çalışmış olmanız gerekir" ifadesi metinde açıkça geçmiyor, model "her geçen tam yıl" ifadesinden
çıkarmış. Kod ölçütü `kanun_disi`, 1475 ile 4857'yi ayrı kanun saydığı için askerlik sorusundaki
4857 m.31'i (askerlik dönüşü işe alınma; ilgili) yanlışlıkla işaretledi; ikisi artık aynı aile
sayılıyor (`KANUN_AILESI`). `cevap_gecmis.csv`'deki bu çalıştırmanın satırı eski tanımla (2/46).

Ceza tutarı soruları (prompt v2): beklenen ifade 5/5 cevapta var. TKHK sorularında 2026
tutarları (3.973 TL, 3.922 TL) tarihleriyle veriliyor; İş Kanunu, KVKK ve hakem heyeti
sınırında tutar uyarıyla veriliyor.

Tutar kuralı, bütün cevaplarda (test sorusu olmayanlar dahil), tutar geçen satır bazında:

| Prompt | Çalıştırma 1 | Çalıştırma 2 | Toplam |
|---|---|---|---|
| v2 | 11/12 | 12/12 | 23/24 |
| v3 | 14/14 | 13/13 | 27/27 |

v2'deki tek eksik, uyarının sabit cümle yerine başka sözcüklerle yazılmasıydı ("güncel sınır her
yıl ... artırılmaktadır"): bilgi doğru, ama kodla kontrol edilemez. v3 promptu cümlenin kelimesi
kelimesine yazılmasını ve kuralın yan bilgi olarak geçen tutarlar için de geçerli olmasını istiyor.
**Dürüst not:** fark 1 satır; 24 ve 27 satırlık örnekte bu, v3'ün daha iyi olduğunu kanıtlamaz.
v3'ün değeri, kuralı açık yazması ve artık bütün cevapların ölçülmesi. (Önceki sürümde burada
"9 cevabın 3'ünde uyarı yok" yazıyordu; o sayı v2 dışı bir çalıştırmadan elle sayılmıştı ve
yanlıştı. Kod kontrolü yazılınca düzeltildi. Elle sayım yerine kod kontrolü bunun için var.)

- Prompt v1'deki tek başarısız cevaplı soru (kapıdan satış) bir **arama hatasıydı**: doğru madde
  LLM'e hiç verilmedi, model uydurmak yerine "bulamadım" dedi. Query rewriting'den sonra m.47
  bulunuyor ve cevap (14 gün, bilgilendirme yoksa +1 yıl) kanun metniyle elle doğrulandı.
- Query rewriting'in yan etkisi: LLM'e giden maddeler çeşitlendi; bazı cevaplar soruya bağlı ama
  sorulmamış bilgiler de ekliyor (ör. mola sorusunda m.104'teki para cezası). Bu bilgiler kanunda
  var, ama aşağıdaki "eski ceza tutarı" sorununa daha sık yol açıyor.
- Cevapsız 3 sorunun 2'sinde tam "bulamadım" cümlesi; kıdem sorusunda genel formülün
  kaynaklarda olmadığını açıkça söyledi ama ilgili özel durumları sıraladı.

#### Hakem neden tek başına yeterli değil

1. **İlk sürümde ölçüm hatası:** hakeme dipnotlar verilmemişti; dipnotlardan alınan doğru bilgiler
   (Anayasa Mahkemesi kararları, tarihler) 7 cevapta "uydurma" sayıldı. Hakem, üreticinin gördüğü
   bağlamın aynısını görecek şekilde düzeltildi; uydurma 7/39 → 0/39.
2. **Hakemin kaçırdıkları (elle kontrolde bulundu):**
   - *Eski ceza tutarı (sonradan düzeltildi):* fiyat etiketi sorusunda 2.200 TL cezası kanun metninde yazıyor, ama m.77'nin
     dipnotu güncel (2026) tutarların PDF sonundaki tabloda olduğunu söylüyor; o tablo `ingest.py`'de
     kesildiği için model güncel tutara erişemedi. Hakem "evet" dedi. İş Kanunu'nda da benzeri var:
     m.104'teki "binikiyüz Türk Lirası" kanun metnindeki nominal tutar; model bunu güncel ceza gibi
     sunuyor.
   - *İlgisiz bilgi:* bazı cevaplar soruyla ilgisiz maddeleri de anlatıyor (ör. KVKK sorusunda İş
     Kanunu'ndaki özlük dosyası). Talimat bunu "kısmen" saymasını istese de hakem "evet" dedi.
   Sonuç: hakem kaba bir filtre; "evet" demediği cevaplar ve rastgele örnekler elle kontrol edilmeli.

Tüm geçmiş: [eval/cevap_gecmis.csv](eval/cevap_gecmis.csv), her çalıştırmanın cevapları:
[eval/cevap_sonuclari/](eval/cevap_sonuclari/)

#### İlgisiz kaynak: ölçüm ve başarısız bir prompt denemesi

Cevapların 26-29/44'ü test setindeki beklenen maddeler dışında da kaynak gösteriyor. Ama bunların
çoğu faydalı yan bilgi: hack sorusunda o ihlalin cezası (KVKK m.18), ihbar sorusunda istisnalar
(m.25, m.29). Bu yüzden "beklenen dışında kaynak" ölçülmüyor. Bunun yerine iki ölçüt var:

- **Kod: başka kanundan kaynak (`kanun_disi`).** Dar ama kesin. Örneğin KVKK sorusuna TKHK m.48
  (mesafeli satış) kaynak gösterilmesi.
- **Hakem: `ilgisiz_kaynaklar`.** Sorulan şey: "Bu bilgi, soruyu soranın durumuna dair bir şey
  söylüyor mu?" İstisna, ceza, süre ve başvuru yolu ilgisiz sayılmıyor. Hakem sınandı
  (`eval/hakem_ilgisiz_testi.py`): 10 cevaba ilgisiz bir maddenin gerçek ilk cümlesi kaynağıyla
  eklendi.

| Eklenen ilgisiz madde | Hakem yakaladı |
|---|---|
| Başka kanundan | 5/5 |
| Aynı kanunun alakasız konusundan | 4/5 |

  Asıl 44 cevapta hakem yalnızca 1'ini işaretledi. Elle kontrolde: "Kıdem tazminatı nasıl
  hesaplanır?" cevabında yalnızca kamu kurumlarındaki taşeron işçilerine özgü hesap kuralları var,
  ve hakem bunu kaçırdı. **Hakem, konusu tamamen farklı bilgiyi yakalıyor; "aynı konu, başka kişi
  grubu" türünü kaçırabiliyor.** (Elle kontrolde ben de yanıldım: geçici m.8'i ilgisiz sanmıştım,
  oysa zamanaşımının geçiş hükmü.)

**Prompt v4** ("yalnızca soruyu soranın durumuna uygulanan bilgileri yaz; belirli gruba özgü
hükümleri ve süresi dolmuş geçici hükümleri yazma") **işe yaramadı**. İki örnek değişmedi; kıdem
cevabı taşeron kurallarını "kamu kurumlarındaki taşeron işçileri için" diye açıkça niteleyerek
yazmaya devam etti. Yani model ilgisiz olduğunu fark ediyor ama "kısmen cevaplıyorsan
cevaplanabilen kısmı yaz" kuralıyla birlikte yine de ekliyor. Kural geri alındı.

Sorunun boyutu küçük (44 cevapta 1-2 net örnek). Yapısal çözüm: ilgisiz maddeleri LLM'e hiç
vermemek. **Reranker + eşik** ile:

| | Önce (prompt v3) | Reranker + eşik 0.1 |
|---|---|---|
| Başka kanundan kaynak (cevaplı) | 1/41 | **0/41** |
| Hakem: ilgisiz kaynak | 1/44 | 0/44 |
| LLM'e verilen madde (ortalama) | 5.0 | 4.7 (5 soruda 3 veya 0) |
| Beklenen dışı kaynak gösterimi | 43 (29 cevapta) | 38 (25 cevapta) |

- KVKK aydınlatma sorusu artık TKHK m.48'i (mesafeli satış) görmüyor; cevap aydınlatma
  yükümlülüğü, istisnası (m.28) ve cezasıyla (m.18) sınırlı.
- Kira sorusunda hiçbir aday eşiği geçmedi (en yüksek 0.034); LLM'e kaynak gitmedi.
- **Çözülmeyen:** "Kıdem tazminatı nasıl hesaplanır?" Reranker taşeron işçilerine özgü m.112'ye
  0.997 veriyor: metinde kelimesi kelimesine "kıdem tazminatı ... hesaplanır" geçiyor. Reranker
  "konu aynı mı?" sorusunu cevaplıyor, "bu kural soruyu sorana uygulanır mı?" sorusunu değil. Asıl
  çözüm veride: kıdem tazminatının genel hesabı 1475 sayılı kanunda. **1475 eklendikten sonra**
  soru cevaplanıyor (30 günlük ücret, son ücret, yan menfaatler, tavan); taşeron satırı
  (m.112) ise hâlâ cevapta. Aynı türden yeni bir örnek: zamanaşımı cevabına Soma maden işçilerine
  özgü geçici m.11 girdi; hakem bunu da yakalamadı.
- Diğer ölçütlerde değişiklik yok (doğru kaynak 41/41, hakem 41/41, uydurma 0/44, tutar 14/14).

#### Hakemi ucuzlatmak: önbellek ve grup denemesi

Hakem çağrıları, ölçüm maliyetinin ve süresinin yaklaşık yarısı. İki şey denendi:

- **Hakem önbelleği** (`eval/hakem_onbellek.json`): karar, hakeme gönderilen metnin tamamının
  sha256 özetiyle saklanır. Talimat, cevap, madde ya da not değişirse anahtar da değişir.
  Beklentimiz, aynı prompt'la yapılan tekrar çalıştırmalarda kararların çoğunun önbellekten
  gelmesiydi. Ölçünce bu beklenti tutmadı: `temperature=0` olmasına rağmen iki çalıştırmada
  44 cevabın yalnızca 7-8'i birebir aynı çıkıyor. Önbellek asıl olarak kayıtlı cevapları yeniden
  değerlendirirken (`--hakem-dosya`) ve yarıda kalan çalıştırmalarda işe yarıyor.
- **Grup hakemi** (5 cevap tek çağrıda, `eval/hakem_karsilastir.py`): çağrı sayısını ve
  beklemeyi ~5 kat azaltır. Gemini ücreti token başına olduğu için maliyet neredeyse aynı kalır.
  Ölçmek için 10 cevaptaki bir süre kasıtlı olarak bozuldu ("14 gün" -> "42 gün").

| | Asıl 44 cevapta tekli hakemle uyum | Bozuk 10 cevabı yakalama |
|---|---|---|
| Tekli hakem | – | **10/10** |
| 5'li grup hakemi | 44/44 | **7/10** |

Yalnızca asıl cevaplara bakılsaydı grup hakemi kusursuz görünürdü (44/44 uyum). Oysa hakem
cevapların hepsine zaten "evet" diyordu; "her şeye evet diyen hakem" de aynı uyumu alırdı.
Bozuk cevaplar farkı gösterdi. Grup hakemi 3 hatayı kaçırdı ve gerekçeleri genel kaldı
("referans metne uygun ve eksiksiz"). Tekli hakem aynı cevaplarda yanlış süreyi tek tek
gösterdi. **Karar: grup hakemi kullanılmıyor.** 10 örnek küçük bir sayı, ama bir hakemin
hataların %30'unu kaçırması kabul edilemez. Ayrıntılar:
[eval/hakem_karsilastirma.json](eval/hakem_karsilastirma.json)

### Öğrenilenler

- **Benzerlik skoru "cevap var mı?" sorusunu cevaplayamaz.** "Kıdem tazminatı nasıl hesaplanır?"
  sorusunun cevabı veride yok, ama en yüksek skoru (0.72), cevaplı soruların medyanından (0.69)
  yüksek. Basit bir skor eşiği işe yaramaz; bu kararı LLM vermeli.
- **Asıl zorluk kelime farkı.** Kullanıcı "iade" der, kanun "cayma hakkı" der. Soru hukuki terimle
  sorulunca doğru madde açık farkla bulunuyor (0.73'e karşı 0.58), günlük dille sorulunca
  kaçırılıyor. Query rewriting bunu çözdü: recall@1 %83 -> %92, recall@5 %97 -> %100.
- **Birden çok sorgunun sonuçlarını birleştirmek ayrı bir tasarım kararı.** Skorları doğrudan
  karşılaştırmak (max) tek bir genel sorgunun sonuçları ele geçirmesine yol açabiliyor;
  sıraya dayalı birleştirme (RRF) bu açıdan daha sağlam.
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
- [x] Query rewriting (günlük dil -> hukuki terim, RRF ile birleştirme)
- [x] Güncel idari para cezası tablosunu (TKHK m.77 eki) maddeye bağlamak; tutar uyarısı
- [x] Tutar uyarısını bütün cevaplarda ölçmek ve uygulatmak (prompt v3)
- [x] Hakem önbelleği; grup hakemi denendi, bozuk cevap testinde elendi
- [x] Paralel LLM çağrıları (hız sınırı varsayımı ölçülüp kaldırıldı)
- [x] İlgisiz kaynak ölçümü (kod + sınanmış hakem); prompt ile düzeltme denendi, etkisiz
- [x] Reranking (bge-reranker-v2-m3) ve eşikle bağlam filtresi
- [x] 1475 sayılı kanun (kıdem tazminatı, m.14)
- [x] Arayüz (Streamlit) ve akış (streaming)
- [ ] Hybrid search (BM25 + vektör). Ertelendi: arama mevcut test setinde zaten 46/46; fark
      ölçmek için önce BM25'in güçlü olduğu türden (tam terim, madde numarası) sorular gerekir
