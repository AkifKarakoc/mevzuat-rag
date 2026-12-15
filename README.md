# Mevzuat RAG

Türk mevzuatı üzerinde soru-cevap yapan bir RAG (Retrieval-Augmented Generation) sistemi.
LLM, RAG ve vektör araması konularını adım adım öğrenmek için geliştirilen bir proje.

**Kapsanan kanunlar:** 4857 sayılı İş Kanunu, 6502 sayılı Tüketicinin Korunması Hakkında Kanun,
6698 sayılı Kişisel Verilerin Korunması Kanunu (kaynak: [mevzuat.gov.tr](https://www.mevzuat.gov.tr)).

## Nasıl çalışır?

```
download.py   PDF'leri mevzuat.gov.tr'den indirir           -> data/pdf/
ingest.py     PDF'leri madde bazında parçalara böler        -> data/chunks.jsonl
embed.py      Parçaları bge-m3 ile vektöre çevirir          -> data/chroma/
search.py     Soruya en yakın maddeleri bulur
```

### Tasarım kararları

- **Madde bazlı parçalama:** Sabit uzunlukta parçalar yerine her kanun maddesi bir parça.
  Madde başlığı da parçaya dahil ("Yıllık ücretli izin hakkı ve izin süreleri / Madde 53 - ...").
  1500 karakteri aşan maddeler 200 karakter örtüşmeyle alt parçalara bölünür.
- **Embedding modeli:** [BAAI/bge-m3](https://huggingface.co/BAAI/bge-m3), yerelde çalışan ve
  Türkçede iyi sonuç veren çok dilli bir model. API anahtarı gerekmez.
- **Vektör veritabanı:** Chroma (yerel, cosine benzerliği).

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

## Yol haritası

- [x] PDF indirme ve madde bazlı parçalama
- [x] Embedding ve vektör araması
- [ ] Değerlendirme seti ve ölçüm (recall@k)
- [ ] Arama iyileştirmeleri: alt parçalara bağlam etiketi, tekilleştirme, dipnot temizliği, 1475 sayılı kanun
- [ ] LLM ile cevap üretme (kaynak göstererek)
- [ ] Hybrid search (BM25 + vektör) ve reranking
