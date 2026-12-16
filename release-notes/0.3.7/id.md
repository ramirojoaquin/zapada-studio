### Ditambahkan

- Ganti nama trek mana pun dari panel Trek atau tampilan Multitrek (klik dua kali pada namanya, atau Ganti nama di menunya), dengan saran dari semua instrumen katalog dalam bahasa antarmuka saat Anda mengetik. Memilih instrumen memberi trek ikon, suara, dan tampilan instrumen itu; untuk jenis instrumen baru, aplikasi menawarkan pembuatan ulang not. "Pulihkan nama asli" mengembalikan nama sebelumnya.
- Perkusi dibagi menjadi instrumennya masing-masing (bass drum, snare, konga, shaker, dan lainnya), masing-masing menjadi trek tersendiri dengan not sendiri. Perkusi Latin, tangan, dan orkestra dimainkan dengan suara instrumen yang tepat dan pukulan berbeda untuk setiap not, dan transkripsi membedakan pukulan konga serta instrumen mana yang memiliki setiap pukulan dalam keluarga campuran.
- Drum dan perkusi memiliki gambar di Partitur, dengan setiap paranada diberi nama sesuai instrumennya, dan Partitur juga terlihat di video yang diekspor. Baris drum dan perkusi memiliki ikon sendiri, dapat diseret untuk mengubah urutan, dan memiliki tombol M dan S.
- Akor kini dibaca pada 2 tingkat, umum dan diperluas, dari audio dan dari not bagian-bagian yang dipisahkan. Sebuah kontrol di Lembar akor, di tampilan Not, dan di tampilan Multitrek memilih tingkat mana yang Anda lihat, dan akor dengan beberapa nada tambahan ditulis seperti Am(add9,11).
- Ekspor partitur dari bagian yang Anda pilih, atau bagian dari tampilan mana pun untuk instrumen mana pun. Partitur disusun ulang dari not dalam satu birama dan dalam nada dasar karya, dengan urutan orkestra yang lazim dan paranada perkusi; setiap paranada membawa nama dari daftar trek, dan dimainkan seirama dengan rekaman, lebih bersih dan per suara.
- Vokal utama dapat dinyanyikan ulang dari liriknya: suara sintetis (CHiAKi, dipasang saat Anda memintanya) menyanyikan lirik di atas not vokal utama, dan "Dinyanyikan oleh suara sintetis" adalah sumber yang dapat Anda dengarkan untuk trek itu.
- Suara instrumen dipilih di jendela peluncuran pertama dan di Pengaturan; paket yang dipilih diunduh setelah mesin dan dihitung dalam pemeriksaan disk, dan "Pasang tanpa suara" melewatinya.
- Driver audio, keluaran, dan buffer dipilih di Pengaturan dan diterapkan langsung, dan setiap suara aplikasi diputar melalui keluaran yang dipilih.
- Bilah tampilan memiliki 6 zona, dengan apa yang sedang diputar ditampilkan di header, tata letak minimal, dan bilah dua baris, dan bilah tampilan Multitrek memiliki zona yang sama. Sakelar Not berikutnya dan isyarat dini menunjukkan apa yang akan datang sebelum terdengar.
- Menu sumber memiliki panah yang menandainya, dan trek yang dinyanyikan dihitung dalam apa yang sedang diputar.
- Jendela impor menyebutkan tahap Mega dan hanya menampilkan instrumen yang ditemukan, dan jendela unduhan mesin menyebutkan berkas yang sedang diunduh.

### Diubah

- Panel video dimulai dalam keadaan tersembunyi; tombol video di kanan atas menampilkannya.
- Not ditampilkan sebagai satu langkah yang terisi trek demi trek, dan daftar langkah di jendela impor memiliki tinggi yang benar-benar dipakai barisnya, sehingga tidak lagi menggulir tanpa perlu.
- Panel Trek menyebutkan apa yang dimainkan setiap trek, dengan kata-kata yang sama dengan judul tampilan, dan suara MIDI diberi nama dalam bahasa antarmuka.
- Nama trek perkusi campuran dan yang tidak teridentifikasi telah diterjemahkan, dan nama kedua dari pasangan perkusi ditulis dengan huruf kapital hanya di awal pada bahasa selain Inggris dan Jerman.
- Pemberitahuan terlihat seperti bagian aplikasi lainnya, dan pemberitahuan yang ditawarkan lagi menggantikan yang sudah terlihat.
- Mengganti trek ke MIDI terjadi seketika karena suara karya dimuat lebih dulu, dan trek didekode sebelum suaranya sehingga pemutaran lebih jarang tersendat.
- Pemisahan suara dan pemisahan Mega berjalan satu per satu, dan Mega yang sedang berjalan melebar ketika langkah AI lain selesai, sehingga impor karya besar lebih cepat.
- Pemecahan lirik menjadi baris dan pemeriksaan di mana sebuah bagian hadir menjadi lebih cepat, dan not ditranskripsi tanpa pengaturan memori yang memperlambat beberapa komputer.
- Ketika dua kepala not yang dipisahkan saling tumpang tindih, pemilihan di antara keduanya memakai bukti dari pengklasifikasi instrumen.
- Akor tetap hanya diambil dari audio ketika not bagian gagal diperoleh.

### Diperbaiki

- Pemisahan halus drum diberi nama sesuai drum itu sendiri ("Pemisahan halus: perkusi" atau "Pemisahan halus: perangkat drum") di jendela impor, panel Pekerjaan, bagian Langkah, dan dialog Proses ulang, dan barisnya mendaftar apa yang ditemukan setelah selesai, bukan bagian perangkat yang mungkin ditemukan.
- Birama mempertahankan jumlah ketukan yang sama sepanjang lagu: ketukan didekode dengan model penunjuk birama, bukan mengambil setiap puncak pelacak, sehingga aksen sinkopasi dan ketukan lemah tidak lagi dihitung sebagai ketukan, dan birama lagu 4/4 tidak lagi berganti-ganti antara 1 dan 7 ketukan. Karya yang dibuat sebelumnya menampilkan ketukan sebagai usang; Proses ulang mendeteksinya lagi dan membuat ulang akor.
- Lembar akor menulis birama pada birama yang sama dengan penggaris dan metronom (sebelumnya memakai birama tetap 2 dtk tanpa partitur), dan perubahan akor beberapa milidetik dari garis birama masuk ke birama yang dimulai di sana.
- Trek perkusi memainkan MIDI drum miliknya sendiri, solo berfungsi pada semua jenis trek di Asli dan di MIDI, dan menghapus solo memulihkan campuran.
- Rekaman terus diputar sampai MIDI yang menggantikannya siap, dan trek langsung memainkan MIDI-nya hanya sekali ketika render-nya ada di disk.
- Pukulan perkusi jatuh pada serangannya, dan awal derau lemah tidak lagi dikira pukulan.
- Karya dengan berkas lama menampilkan satu pemberitahuan Proses ulang, bukan beberapa.
- Draf partitur yang ditulis sebelum birama dalam satu birama tunggal ditandai usang, dan bagian yang dilewati saat memilih bagian tidak lagi meninggalkan kelompoknya.
- Perangkat dan Bagian dinonaktifkan di Partitur drum, dengan alasannya ditampilkan.
- Cincin yang menandai not di tampilan dimulai di dalam lajurnya dan menutup di sekitar not.
- Baris panel Trek tepat di batas lebarnya tidak lagi melompat bolak-balik.
- Bilah tampilan tidak lagi terus-menerus menyesuaikan ulang.
- Paket suara yang dibutuhkan beberapa bagian sekaligus disiapkan utuh dan tanpa kesalahan.
- Akor diberi bobot menurut seberapa banyak setiap bagian terdengar dalam campuran, dan setiap bingkai akor diberi waktu pada titik tengahnya.
