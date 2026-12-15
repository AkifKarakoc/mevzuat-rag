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

## Kurulum

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe download.py
.\.venv\Scripts\python.exe ingest.py
.\.venv\Scripts\python.exe embed.py     # ilk çalıştırmada ~2 GB model indirir
```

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
- [ ] 1475 sayılı kanun (kıdem tazminatı)
- [ ] LLM ile cevap üretme (kaynak göstererek, cevap yoksa "bulamadım" diyerek)
- [ ] Query rewriting (günlük dil -> hukuki terim)
- [ ] Hybrid search (BM25 + vektör) ve reranking
