<div align="center">

# ⚡ Dashboard PM5350 — Gateway ESP32 Modbus RTU

### Monitoring energi listrik real-time dari power meter **Schneider PM5350** melalui gateway **ESP32**

![ESP32](https://img.shields.io/badge/Gateway-ESP32-E7352C?style=for-the-badge&logo=espressif&logoColor=white)
![Modbus](https://img.shields.io/badge/Protocol-Modbus%20RTU-0B5FA5?style=for-the-badge)
![RS485](https://img.shields.io/badge/Bus-RS--485-444444?style=for-the-badge)
![Schneider](https://img.shields.io/badge/Meter-PM5350-3DCD58?style=for-the-badge&logo=schneiderelectric&logoColor=white)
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
- 🌐 Konektivitas **Wi-Fi** untuk pengiriman data ke dashboard

## 🏗️ Arsitektur Sistem

```
┌──────────────┐   RS-485    ┌──────────────┐   Wi-Fi     ┌───────────────┐
│   PM5350     │ ◀─────────▶ │ ESP32 + RS485│ ──────────▶ │   Dashboard   │
│ Power Meter  │ Modbus RTU  │ (Gateway/RTU)│  HTTP/MQTT  │  (Web/HP/PC)  │
└──────────────┘             └──────────────┘             └───────────────┘
```

<!-- SESUAIKAN: ganti HTTP/MQTT/WebSocket sesuai protokol yang dipakai -->

## 🧰 Kebutuhan Hardware

| Komponen | Keterangan |
|---|---|
| Power meter | Schneider PowerLogic **PM5350** |
| Mikrokontroler | ESP32 (DevKit / board gateway) |
| Modul RS-485 | MAX485 / SP485 / sejenisnya (3,3 V compatible disarankan) |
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
- **Arduino IDE / PlatformIO** untuk firmware

## 🩺 Troubleshooting

| Masalah | Kemungkinan penyebab |
|---|---|
| Data tidak muncul / timeout | Kabel A/B tertukar, atau baud rate / parity tidak sama dengan meter |
| Nilai aneh atau tidak masuk akal | Alamat register atau tipe data (16/32-bit, float) tidak sesuai manual |
| Data putus-putus | Tidak ada terminasi 120 Ω, atau kabel tidak twisted pair |
| ESP32 tidak terhubung | SSID / password Wi-Fi salah |

## 🗺️ Rencana Pengembangan

- [ ] Grafik riwayat tegangan, arus, dan daya
- [ ] Alarm saat parameter melewati batas
- [ ] Penyimpanan data ke database / ekspor CSV
- [ ] Dukungan beberapa meter dalam satu bus (multi-slave)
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
