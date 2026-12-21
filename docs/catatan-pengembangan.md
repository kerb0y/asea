# Catatan pengembangan ASEA

Semua pekerjaan di repository ini berjalan tanpa biaya. Dokumen ini mencatat
keputusan yang sudah diuji supaya tidak diulang tanpa alasan baru.

## Varian retrieval structural (21 Desember 2026)

Enam varian structural diuji pada 23 instance development SWE-bench Lite yang
sama, tanpa API berbayar. Angka di bawah adalah MRR development, bukan hasil
benchmark formal.

| Varian | B2 file | B2 symbol | B3 file | B3 symbol |
| --- | ---: | ---: | ---: | ---: |
| Saat ini (20 seed, bobot tetangga 0,1, satu hop) | 0,339 | 0,141 | 0,674 | 0,499 |
| 10 seed | 0,326 | 0,134 | 0,670 | 0,499 |
| 30 seed | 0,326 | 0,117 | 0,695 | 0,499 |
| Bobot tetangga 0,2 | 0,313 | 0,097 | 0,674 | 0,499 |
| Bobot tetangga 0,05 | 0,347 | 0,160 | 0,670 | 0,499 |
| Dua hop | 0,265 | 0,082 | 0,692 | 0,506 |
| Bobot parent 0,3 | 0,338 | 0,119 | 0,674 | 0,499 |

Tidak ada varian yang menang di semua metrik. Dua hop dan 30 seed menaikkan
B3 tetapi menurunkan B2 cukup besar, dan pada 23 instance selisih sekecil itu
mudah berasal dari noise. Konfigurasi saat ini dipertahankan sebagai pilihan
paling seimbang dan paling sederhana.

## Retrieval embedding

Embedding lokal ditunda. Stack sentence-transformers dan torch berat untuk
RAM dan storage yang tersedia, sedangkan TF-IDF berbobot field sudah menjadi
pengganti semantic yang reproduksibel tanpa dependensi. Interface B1 siap
diganti model embedding bila suatu saat ada hardware atau anggaran yang
disetujui eksplisit.

## Yang masih menunggu keputusan manusia

Pilot model berbayar, eksperimen formal 50 instance, dan grading skala besar
tidak dijalankan karena semuanya membutuhkan biaya atau persetujuan eksplisit.
Sampel beku tidak disentuh untuk tuning. File CI
`.github/workflows/tests.yml` perlu ditambahkan manual lewat GitHub web UI
karena aplikasi integrasi tidak punya izin workflows.
