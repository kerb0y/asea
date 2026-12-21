# ASEA

Autonomous Software Engineering Agent oleh [kerb0y](https://github.com/kerb0y).

ASEA adalah sistem perbaikan bug berbasis issue khusus Python, dibangun di atas satu aturan: kode hasil generasi tidak pernah dipercaya sebelum lulus verifikasi. Sistem ini mengindeks repository memakai AST dari standard library, mengambil symbol yang relevan dengan ranking hybrid structural-semantic, meminta LLM menyusun root cause yang terikat bukti dan patch yang minimal, menerapkan patch di salinan sekali pakai, menjalankan test, lalu merevisi dalam batas ketat memakai feedback eksekusi yang sudah disanitasi.

Semua yang ada di repository ini berjalan tanpa biaya secara default. Demo, test, evaluasi retrieval, experiment runner, statistik, perencana grading, alat audit, dry-run pilot runner, dan static analysis hanya memakai standard library Python dan mock LLM yang deterministik. Adapter provider memang ada di balik interface yang sama, tetapi menolak berjalan tanpa budget cap eksplisit dan API key dari environment.

## Kenapa proyek ini ada

Kebanyakan demo code generation berhenti di menghasilkan patch. ASEA dibangun untuk bagian yang lebih sulit: menemukan kode yang tepat di repository besar, membuktikan klaim root cause menunjuk symbol yang benar-benar ada, menjaga data benchmark tersembunyi agar tidak masuk ke proses generasi, memisahkan kegagalan infrastruktur dari kegagalan patch, mengaudit patch yang resolved terhadap overfitting, dan melaporkan biaya dengan penyebut yang eksplisit.

## Arsitektur

```mermaid
flowchart LR
    A[Issue] --> B[Sanitizer dan leakage guard]
    B --> C[Indeks repository AST]
    C --> D[Retrieval hybrid B0 sampai B4]
    D --> E[Root cause dengan bukti]
    E --> F[Patch minimal]
    F --> G[Validator patch]
    G --> H[Verifikasi di salinan sekali pakai]
    H -->|lulus| I[Laporan terverifikasi]
    H -->|gagal, khusus B4| J[Revisi dengan feedback tersanitasi]
    J --> F
```

Pipeline-nya deterministik kecuali tiga titik keputusan LLM: root cause, pembuatan patch, dan revisi patch. State-nya adalah imported, indexed, localized, analyzed, patch proposed, verifying, revising, verified, failed, dan needs human. Repository asli di-hash sebelum dan sesudah setiap run dan wajib tidak berubah. Persetujuan manusia wajib ada sebelum patch apa pun menyentuh repository sungguhan.

## Konfigurasi retrieval

B0 hanya issue ditambah pohon repository. B1 adalah retrieval semantic dengan TF-IDF berbobot field di atas potongan symbol. B2 adalah retrieval structural dengan seed lexical yang diperluas ke caller, callee, dan class yang menaunginya. B3 adalah fusion hybrid dari skor semantic, lexical, structural, dan identifier persis, dengan setiap komponen tercatat. B4 memakai konteks B3 dan menambah revisi berbasis eksekusi, maksimal tiga attempt.

Pada 23 instance development SWE-bench Lite, setelah tuning khusus development, B1 mencapai file MRR 0,657, B2 file MRR 0,339, dan B3 hybrid file MRR 0,674 dengan symbol MRR 0,499. Angka ini adalah angka development dari set kecil yang sudah di-tuning, bukan hasil benchmark formal.

## Mulai cepat

```bash
python3 run_demo.py
python3 -m unittest discover -s tests
python3 scan_static.py asea
python3 run_pilot.py
python3 asea_cli.py demo-fixture --issue-file issue.txt --config B4 --static --dashboard
python3 build_dashboard.py demo-output/demo-b3.json demo-output/demo-b4.json --experiment demo-output/mock-experiment/experiment_results.json --out demo-output/dashboard.html
```

Demo-nya memperbaiki fixture pricing yang buggy. B3 terverifikasi dalam satu attempt, dan B4 dengan patch mock pertama yang sengaja salah terverifikasi setelah satu revisi. Pilot runner secara default adalah dry-run dan mencetak rencana biaya tanpa memanggil API apa pun.

## Isi repository

Repository intelligence dengan pengindeksan symbol AST dan call edge berbasis nama. Retrieval hybrid dengan penganggaran token yang konservatif. Template prompt berversi yang dibekukan dengan hash, lengkap dengan instruksi untrusted input. Adapter Anthropic, OpenAI, dan Gemini dengan budget guard worst-case, kebijakan retry, dan metadata panggilan yang lengkap. Record eksperimen, paired bootstrap, McNemar exact, Wilcoxon signed-rank, koreksi Holm, Cohen kappa, dan pembuatan laporan. Job grading berkelompok dengan checkpoint resume dan stop guard sumber daya. Deduplikasi audit patch manual dan lembar label. SQLite storage (`asea/storage.py`, `storage_cli.py`) untuk run, attempt, panggilan LLM, dan label audit, terhubung ke CLI lewat flag --db. Static analysis dan pemeriksaan keamanan yang setiap temuannya tetap berlabel potential sampai eksekusi membuktikannya.

## Aturan keamanan dan kejujuran

Teks issue dan isi repository adalah untrusted input. Field benchmark tersembunyi seperti gold patch, test patch, dan daftar FAIL_TO_PASS tidak pernah masuk konteks generasi. Patch yang menyentuh file test, keluar dari repository, atau melewati batas ukuran akan ditolak. Test yang lulus dilaporkan sebagai terverifikasi terhadap test tersebut, tidak pernah sebagai bukti kebenaran. Kegagalan infrastruktur dicatat terpisah dari kegagalan patch, dan eksekusi yang gagal tidak pernah disembunyikan.

## Keterbatasan

Mock LLM mengenal fixture demo dan membuktikan mekanika pipeline, bukan kemampuan perbaikan. TF-IDF menjadi pengganti retrieval embedding supaya proyek ini tetap tanpa dependensi. Call edge adalah heuristik berbasis nama, bukan resolusi yang sadar tipe. Verifier lokal menjalankan test di direktori salinan dengan timeout dan bukan sandbox produksi untuk kode tidak tepercaya. Grading benchmark membutuhkan container bertahap dan satu worker di hardware sederhana.

## Status proyek

Proyek portofolio, dikembangkan aktif tanpa biaya. Langkah berikutnya adalah retrieval embedding di balik interface B1 yang sudah ada. CLI end-to-end (`asea_cli.py`) menjalankan pipeline pada repository lokal dengan mock LLM tanpa biaya, menulis laporan JSON dan Markdown, static analysis, dan dashboard, dan hanya menerapkan patch ke repository asli bila status verified serta flag --apply --i-approve diberikan eksplisit. Dashboard statis (`build_dashboard.py`, atau `storage_cli.py dashboard` dari SQLite) menampilkan run, ranked symbol, bukti root cause, diff, attempt, ringkasan eksperimen, dan temuan static analysis ke dalam satu halaman HTML mandiri.

Catatan keputusan pengembangan, termasuk uji varian retrieval structural dan alasan embedding ditunda, ada di [docs/catatan-pengembangan.md](docs/catatan-pengembangan.md).
