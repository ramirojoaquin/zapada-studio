### Ditambahkan

- Glissando dan slide terdeteksi pada bagian instrumen yang bisa meluncur (gesek, suara, trombon, klarinet, saksofon, bas tanpa fret, harmonika): disimpan bersama nada, dibunyikan sebagai pitch bend dengan suara instrumen dan di MIDI yang diekspor, serta digambar sebagai kurva nada sebenarnya di roll, sebagai jari yang meluncur di senar, dan sebagai garis glissando di partitur.
- Kolom header trek di multitrek bisa diubah lebarnya dengan menyeret pegangannya (klik ganda untuk mengatur ulang) dan mengingat lebarnya.

### Diubah

- Trek yang oleh model tidak terdengar sebagai instrumennya sendiri maupun keluarganya (bandoneon di antara keyboard) tidak lagi diberi nama keluarga secara diam-diam: ia menanyakan "Akordeon atau bandoneon?" atau, untuk instrumen lain, yang mana dari yang terdekat. 6 trek dari pemisahan pertama kini juga dinilai oleh pengklasifikasi instrumen, dan bas yang terdengar sebagai kontrabas ditranskripsikan sebagai kontrabas kecuali Anda memilih instrumen lain. Saat pengklasifikasi mendengar instrumen yang berbeda dari nama trek pada putaran pertama (trek piano yang ternyata bandoneon), panel Trek menanyakan instrumen apa itu, dan jawabannya menamai trek serta menentukan cara transkripsi dan tampilannya. Proses ulang menambahkan penamaan ini ke karya lama.
- Setiap bagian kini ditranskripsikan dengan semua mesin yang cocok untuk instrumennya, dan yang dipertahankan adalah yang notanya paling cocok dengan audio trek itu sendiri: biola yang nada YourMT3-nya hanya mencakup separuh melodi kini mendapat mesin yang mencakupnya. Menu Mesin menampilkan pilihan otomatis lebih dulu ("Otomatis: Basic Pitch") dengan skor tiap mesin di tooltip; mesin yang Anda pilih menurut nama tetap dipakai saat bagian ditranskripsikan lagi. Sensitivitas yang lebih tinggi kini juga menurunkan ambang milik mesin (Basic Pitch dan SwiftF0), sehingga benar-benar menemukan lebih banyak nada.
- Trek piano yang terdengar atau dijawab sebagai instrumen lain (bandoneon) ditranskripsikan dengan mesin instrumen itu, bukan model piano.
- Suara nyanyian sintetis pindah dari dialog impor ke menu Ubah suara pada trek vokal, tempat memilihnya setelah karya diproses.

### Diperbaiki

- Nada panjang yang dipotong transkripsi menjadi beberapa nada sama (umum dengan Basic Pitch pada biola dan bandoneon) kini keluar sebagai satu nada bila audio trek tidak menunjukkan serangan baru di titik potong; nada berulang yang asli (gesekan busur baru, nada yang ditiup ulang) tetap terpisah, dan semua penampil memberi celah kecil di antara 2 nada berulang dengan tinggi yang sama agar tidak pernah tampak seperti satu.
- Langkah yang gagal karena disk penuh atau melebihi kuota kini menyebutkannya beserta folder mana, dan bisa dicoba lagi setelah ruang dibebaskan, bukan berakhir dengan kesalahan tak terduga.
- Langkah tidak lagi gagal saat folder sementara sistem penuh atau melebihi kuota: langkah memakai folder sementara sendiri di disk, yang dihapus saat langkah selesai.
- Nada yang akan datang hanya tampil sebagai cincin penutupnya di semua gambar instrumen, dan hanya dalam jendela antisipasinya: senar tidak lagi menggambar nada berikutnya sebagai titik tetap dengan jarinya, dan panel tiup, bandoneon, dan akordeon tidak lagi menampilkan langkah berikutnya lebih dulu, bahkan dengan Tanpa isyarat. Panel tiup mendapat cincin pada klep, katup, slide, dan lubang harmonika.
- Nama trek di header multitrek tidak lagi terpotong selama barisnya muat (jalur ringkas menjepit nama menjadi beberapa huruf), dan nama yang tidak muat tampil utuh di tooltip.
