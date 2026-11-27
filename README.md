<div align="center">

# ⚡ Dashboard PM5350 — Gateway ESP32 Modbus RTU

### Monitoring energi listrik real-time dari power meter **Schneider PM5350** melalui gateway **ESP32**

![ESP32](https://img.shields.io/badge/Gateway-ESP32-E7352C?style=for-the-badge&logo=espressif&logoColor=white)
![Modbus](https://img.shields.io/badge/Protocol-Modbus%20RTU-0B5FA5?style=for-the-badge)
![RS485](https://img.shields.io/badge/Bus-RS--485-444444?style=for-the-badge)
![Schneider](https://img.shields.io/badge/Meter-PM5350-3DCD58?style=for-the-badge&logo=schneiderelectric&logoColor=white)
![Wi-Fi](https://img.shields.io/badge/Link-Wi--Fi-1E88E5?style=for-the-badge&logo=wifi&logoColor=white)
![Ethernet](https://img.shields.io/badge/Link-Ethernet%20RJ45-6D4C41?style=for-the-badge)
![USB](https://img.shields.io/badge/Link-USB%20Serial-F9A825?style=for-the-badge&logo=usb&logoColor=white)
![Status](https://img.shields.io/badge/Status-Active-brightgreen?style=for-the-badge)

*Baca data panel listrik langsung dari power meter, tampilkan di dashboard web, pantau dari mana saja.*

</div>

---

## 📖 Tentang Proyek

Power meter **Schneider PM5350** menyimpan banyak data kelistrikan: tegangan, arus, daya, faktor daya, frekuensi, dan energi. Data tersebut tersedia lewat port **RS-485 (Modbus RTU)**, tetapi tidak nyaman dilihat langsung dari panel.

Proyek ini menjembatani masalah itu. **ESP32** bertindak sebagai **gateway Modbus RTU**: ia membaca register PM5350 lewat RS-485, lalu meneruskan datanya ke **dashboard web** sehingga kondisi listrik bisa dipantau secara *real-time* dari laptop maupun HP.

## ✨ Fitur

<!-- SESUAIKAN: hapus / ubah sesuai fitur yang benar-benar ada -->

- 🔌 **Gateway ESP32 ↔ PM5350** via Modbus RTU (RS-485)
- 📊 **Dashboard real-time** untuk parameter kelistrikan
- ⚡ Parameter yang dapat dipantau: tegangan (V), arus (A), daya aktif/reaktif/semu (kW/kVAR/kVA), faktor daya (PF), frekuensi (Hz), dan energi (kWh)
- 🔄 **Polling otomatis** dengan interval yang dapat diatur
- 📱 **Responsif**, bisa dibuka dari HP
- 🌐 **3 pilihan jalur komunikasi ke dashboard:** Wi-Fi, Ethernet (RJ45), atau USB Serial
- 🏭 Cocok untuk lingkungan industri (kabel Ethernet / USB lebih stabil dibanding Wi-Fi)

## 🏗️ Arsitektur Sistem

```
                                          ┌── Wi-Fi ──────────────┐
┌──────────────┐   RS-485    ┌────────────┴─┐                     │   ┌───────────────┐
│   PM5350     │ ◀─────────▶ │ ESP32 + RS485│── Ethernet (RJ45) ──┼─▶ │   Dashboard   │
│ Power Meter  │ Modbus RTU  │ (Gateway/RTU)│                     │   │  (Web/HP/PC)  │
└──────────────┘             └────────────┬─┘                     │   └───────────────┘
                                          └── USB Serial ─────────┘
```

<!-- SESUAIKAN: ganti HTTP/MQTT/WebSocket sesuai protokol yang dipakai -->

## 🔀 Pilihan Komunikasi ke Dashboard

ESP32 dapat mengirim data ke dashboard lewat **tiga jalur**. Pilih sesuai kondisi di lapangan:

| Jalur | Konektor | Cocok untuk | Kelebihan | Kekurangan |
|---|---|---|---|---|
| 📶 **Wi-Fi** | Antena internal ESP32 | Instalasi fleksibel, pemantauan dari HP | Tanpa kabel, mudah dipasang | Bisa terganggu sinyal / interferensi panel logam |
| 🔌 **Ethernet (RJ45)** | Port LAN (modul W5500 / LAN8720) | Panel listrik & jaringan industri | Stabil, latensi rendah, jarak hingga ~100 m | Butuh kabel LAN dan modul Ethernet |
| 🔗 **USB Serial** | USB Type-C / Micro-USB | Komisioning, debugging, PC di dekat panel | Paling sederhana, tanpa jaringan, sekaligus untuk daya & upload firmware | Hanya untuk satu PC, jarak kabel pendek |

### 📶 1. Wi-Fi
1. Isi **SSID** dan **password** pada konfigurasi firmware.
2. ESP32 terhubung ke jaringan dan mengirim data ke dashboard.
3. Buka dashboard dari perangkat yang berada di jaringan yang sama.

### 🔌 2. Ethernet (RJ45)
1. Hubungkan modul Ethernet ke ESP32 (SPI untuk W5500, RMII untuk LAN8720).
2. Colok kabel LAN dari port RJ45 ke router / switch.
3. Atur **IP address** (DHCP atau static) pada firmware.
4. Dashboard diakses lewat alamat IP tersebut.

### 🔗 3. USB Serial
1. Sambungkan ESP32 ke PC dengan kabel USB.
2. Cek nomor **COM port** di Device Manager (Windows).
3. Atur aplikasi / dashboard agar membaca dari COM port tersebut dengan **baud rate** yang sama seperti di firmware (mis. 115200).

<!-- SESUAIKAN: tulis jalur yang sudah didukung kode, jenis modul Ethernet, pin, dan baud rate serial -->

> 💡 **Tips:** untuk panel industri, gunakan **Ethernet** sebagai jalur utama dan **USB Serial** sebagai cadangan atau untuk komisioning. Wi-Fi cocok untuk pemantauan cepat dari HP.

## 🧰 Kebutuhan Hardware

| Komponen | Keterangan |
|---|---|
| Power meter | Schneider PowerLogic **PM5350** |
| Mikrokontroler | ESP32 (DevKit / board gateway) |
| Modul RS-485 | MAX485 / SP485 / sejenisnya (3,3 V compatible disarankan) |
| Modul Ethernet *(opsional)* | W5500 (SPI) atau LAN8720 (RMII) + konektor RJ45 |
| Kabel USB *(opsional)* | USB Type-C / Micro-USB sesuai board ESP32 |
| Kabel | Twisted pair untuk jalur A/B RS-485 |
| Catatan | Resistor terminasi 120 Ω pada ujung bus bila jarak jauh |

## 🔧 Wiring

| ESP32 | Modul RS-485 | PM5350 |
|---|---|---|
| TX (GPIO ...) | DI | |
| RX (GPIO ...) | RO | |
| DE/RE (GPIO ...) | DE & RE | |
| 3V3 / 5V | VCC | |
| GND | GND | |
| | A (D+) | RS-485 D1 / (+) |
| | B (D−) | RS-485 D0 / (−) |

<!-- SESUAIKAN: isi nomor GPIO sesuai kode, dan cek label terminal di manual PM5350 -->

> ⚠️ **Penting:** pastikan **baud rate, parity, stop bit, dan Modbus slave address** di ESP32 sama persis dengan pengaturan komunikasi di PM5350 (menu *Communication* pada meter).

## ⚙️ Pengaturan Komunikasi

| Parameter | Nilai contoh |
|---|---|
| Protokol | Modbus RTU |
| Baud rate | 9600 |
| Data bits | 8 |
| Parity | Even / None *(samakan dengan meter)* |
| Stop bit | 1 |
| Slave ID | 1 |

<!-- SESUAIKAN: isi dengan setting aktual yang dipakai -->

## 🚀 Cara Menjalankan

### 1. Clone repositori

```bash
git clone https://github.com/ronaldaditya4646-stack/DASHBOARD-PM5350-GATEAWAY-ESP32-RTU.git
cd DASHBOARD-PM5350-GATEAWAY-ESP32-RTU
```

### 2. Upload firmware ke ESP32

1. Buka kode firmware dengan **Arduino IDE** atau **PlatformIO**.
2. Ubah konfigurasi: **SSID & password Wi-Fi**, pin RS-485, baud rate, dan slave ID.
3. Pilih board **ESP32**, lalu upload.

### 3. Jalankan dashboard

<!-- SESUAIKAN: tulis cara menjalankan dashboard (buka index.html / jalankan server) -->

Buka dashboard di browser, lalu pastikan data dari PM5350 muncul dan terus diperbarui.

## 🗂️ Struktur Repositori

```
DASHBOARD-PM5350-GATEAWAY-ESP32-RTU/
├── ...            # Firmware ESP32
├── ...            # File dashboard (HTML/CSS/JS)
└── README.md
```

<!-- SESUAIKAN: ganti dengan struktur folder sebenarnya -->

## 🛠️ Teknologi

- **ESP32** sebagai gateway dan Modbus RTU master
- **Modbus RTU over RS-485** untuk membaca register PM5350
- **HTML / CSS / JavaScript** untuk dashboard
- **Wi-Fi, Ethernet (RJ45), dan USB Serial** sebagai jalur komunikasi ke dashboard
- **Arduino IDE / PlatformIO** untuk firmware

## 🩺 Troubleshooting

| Masalah | Kemungkinan penyebab |
|---|---|
| Data tidak muncul / timeout | Kabel A/B tertukar, atau baud rate / parity tidak sama dengan meter |
| Nilai aneh atau tidak masuk akal | Alamat register atau tipe data (16/32-bit, float) tidak sesuai manual |
| Data putus-putus | Tidak ada terminasi 120 Ω, atau kabel tidak twisted pair |
| ESP32 tidak terhubung Wi-Fi | SSID / password salah, atau sinyal lemah di dalam panel |
| Ethernet tidak mendapat IP | Kabel LAN longgar, modul tidak terkonfigurasi, atau DHCP tidak aktif |
| COM port tidak muncul | Driver USB-Serial (CP210x / CH340) belum terpasang, atau kabel USB hanya untuk charging |
| Data USB Serial berantakan | Baud rate dashboard berbeda dengan firmware |

## 🗺️ Rencana Pengembangan

- [ ] Grafik riwayat tegangan, arus, dan daya
- [ ] Alarm saat parameter melewati batas
- [ ] Penyimpanan data ke database / ekspor CSV
- [ ] Dukungan beberapa meter dalam satu bus (multi-slave)
- [ ] Pergantian otomatis jalur komunikasi (failover Ethernet → Wi-Fi)
- [ ] Login pengguna

## 🤝 Kontribusi

Saran dan *pull request* sangat diterima.

1. Fork repositori ini
2. Buat branch: `git checkout -b fitur/nama-fitur`
3. Commit: `git commit -m "Tambah fitur ..."`
4. Push, lalu buka Pull Request

## 📄 Lisensi

<!-- SESUAIKAN: pilih lisensi, mis. MIT -->
Belum ditentukan. Tambahkan file `LICENSE` bila ingin proyek ini terbuka untuk umum.

## 👤 Pengembang

**ronaldaditya4646-stack**
GitHub: [@ronaldaditya4646-stack](https://github.com/ronaldaditya4646-stack)

---

<div align="center">

⚡ *Dibuat untuk monitoring energi listrik yang lebih mudah dan terukur.*

</div>
