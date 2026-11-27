"""Backend dashboard PM5350/PM5350: ambil data JSON dari ESP32 (W5500 Ethernet, HTTP /data), sajikan API lengkap, ekspor Excel/PDF.
Mendukung mode 1-Phase (Fasa Tunggal L1+N), 3-Phase (3F+N), dan AUTO.
Kompatibel dengan firmware v5.1 (unbalance dari meter + THD V / THD U / THD I + akumulasi energi Wh/VARh/VAh).
Ekspor Excel/PDF memuat SEMUA parameter yang diterima dari power meter (lihat daftar PARAMS).
"""
import csv, io, json, math, os, random, re, socket, subprocess, threading, time
from collections import deque
from datetime import datetime
from xml.sax.saxutils import escape as xml_escape

import requests
import serial
import serial.tools.list_ports
from flask import Flask, jsonify, render_template, request, send_file
from openpyxl import Workbook
from openpyxl.chart import LineChart, Reference
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

HOST = os.environ.get("PM_BIND", "0.0.0.0")   # isi PM_BIND=127.0.0.1 agar hanya bisa diakses dari laptop ini
PORT_WEB = 5000
RATED_A = 100  # Arus nominal proteksi/kapasitas (A) untuk persentase beban

DEFAULT_HOST = "192.168.10.2"   # IP ESP32 (W5500)
POLL_S = 0.5                    # interval ambil /data (detik)
AUTO_CONNECT = True             # langsung konek saat Flask dijalankan
FAIL_TOLERANCE = 3              # gagal berturut-turut sebelum dianggap "tidak terjangkau"
DEFAULT_MODE = "AUTO"           # '1PH', '3PH', atau 'AUTO' (deteksi dari tegangan L2/L3)

app = Flask(__name__)
app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 0     # jangan cache file statis (hindari app.js lama)
lock = threading.Lock()
history = deque(maxlen=7200)  # kapasitas riwayat; lama waktunya tergantung laju sampel (maks 2 sampel/detik -> ~1 jam)
events = deque(maxlen=500)   # catatan kejadian (dashboard menampilkan 12 terbaru; unduhan memuat semuanya)
state = {
    "connected": False,
    "port": None,
    "host": DEFAULT_HOST,
    "device_ok": True,
    "error": None,
    "last_rx": 0.0,
    "last_p": 0.0,
    "last_q": 0.0,
    "kwh": 0.0,
    "kvarh": 0.0,
    "pkt_count": 0,
    "system_mode": "1PH" if DEFAULT_MODE == "1PH" else "3PH",
    "mode_setting": DEFAULT_MODE
}
worker, stop_evt = None, threading.Event()

# ---------------------------------------------------------------- Akumulasi energi dari register meter
# Kunci JSON dari ESP32 (satuan mentah: Wh / VARh / VAh). del = Delivered, rec = Received, sum = D+R, dif = D-R
EN_KEYS = ("ea_del", "ea_rec", "ea_sum", "ea_dif",
           "er_del", "er_rec", "er_sum", "er_dif",
           "es_del", "es_rec", "es_sum", "es_dif")
meter_en = {"vals": {}, "ts": 0.0}   # nilai terakhir yang valid + waktu pembaruan terakhir


@app.context_processor
def inject_asset_version():
    """Tambahkan ?v=<waktu ubah file> ke app.js / style.css agar browser selalu memuat versi terbaru."""
    def asset_v(name):
        try:
            return int(os.path.getmtime(os.path.join(app.static_folder, name)))
        except OSError:
            return 0
    return {"asset_v": asset_v}


# ---------------------------------------------------------------- Statistik sesi (inkremental, O(1) per sampel)
AGG_KEYS = ("v_ln_avg", "v_ll_avg", "i_avg", "i_max", "p_total", "q_total", "s_total",
            "pf_avg", "freq", "thd_v_avg", "thd_u_avg", "thd_i_avg", "v_unbalance", "i_unbalance")
agg = {}


def agg_add(row):
    """Perbarui min/max/jumlah/cacah. Dipanggil di dalam lock."""
    for k in AGG_KEYS:
        v = row.get(k)
        if v is None:
            continue
        a = agg.get(k)
        if a is None:
            agg[k] = [v, v, v, 1]
        else:
            if v < a[0]:
                a[0] = v
            if v > a[1]:
                a[1] = v
            a[2] += v
            a[3] += 1


def agg_pack(k):
    a = agg.get(k)
    if not a:
        return {"min": None, "max": None, "avg": None}
    return {"min": round(a[0], 2), "max": round(a[1], 2), "avg": round(a[2] / a[3], 2)}


def reset_session(keep_energy=False):
    """Kosongkan riwayat & statistik (dan energi, kecuali keep_energy)."""
    with lock:
        history.clear()
        agg.clear()
        if keep_energy:
            state.update(pkt_count=0)
        else:
            state.update(kwh=0.0, kvarh=0.0, pkt_count=0, last_rx=0.0, last_p=0.0, last_q=0.0)
            meter_en["vals"].clear()      # akumulator meter terisi lagi dari bacaan berikutnya
            meter_en["ts"] = 0.0


def log(msg, kind="info"):
    n = datetime.now()
    events.appendleft({
        "d": n.strftime("%Y-%m-%d"),
        "t": n.strftime("%H:%M:%S"),
        "msg": msg,
        "kind": kind
    })


def normalize_host(h):
    """Bersihkan input alamat ESP32 (IP/hostname[:port]); None jika tidak valid."""
    h = str(h or DEFAULT_HOST).strip().replace("http://", "").strip("/")
    return h if re.fullmatch(r"[A-Za-z0-9.\-]{1,100}(:\d{1,5})?", h) else None


# ---------------------------------------------------------------- Pengolahan data
def ingest(o):
    """Terima payload JSON dari ESP32 atau simulator, lalu hitung metrik sesuai mode sumber listrik.
    Prinsip: nilai dari meter dipakai apa adanya; perhitungan sendiri hanya sebagai cadangan jika meter tidak mengirim."""
    now = time.time()
    row = {"ts": now, "t": datetime.now().strftime("%H:%M:%S")}

    def opt(k):
        """Float, atau None jika tidak ada / null / tidak valid (tanpa nilai karangan)."""
        v = o.get(k)
        if v is None:
            return None
        try:
            f = float(v)
        except (ValueError, TypeError):
            return None
        return None if (math.isnan(f) or math.isinf(f)) else f

    def num(k, default=0.0):
        v = opt(k)
        return default if v is None else v

    def pick(k, calc):
        """Nilai dari meter bila ada, jika tidak pakai hasil hitung."""
        v = opt(k)
        return round(v if v is not None else calc, 2)

    def thd_pair(new_key, old_key):
        v = opt(new_key)
        return v if v is not None else opt(old_key)

    def avg_all(*vals):
        """Rata-rata hanya jika SEMUA nilai tersedia (hindari rata-rata menyesatkan saat satu fasa gagal dibaca)."""
        if any(v is None for v in vals):
            return None
        return round(sum(vals) / len(vals), 2)

    def unb_worst(vals, avg):
        return round(max(abs(v - avg) for v in vals) / avg * 100, 2) if avg > 0.01 else 0.0

    def unb_each(vals, avg):
        return [round(abs(v - avg) / avg * 100, 2) if avg > 0.01 else 0.0 for v in vals]

    def est_q(p, pf):
        return round(abs(p * math.tan(math.acos(pf))), 2) if 0 < pf < 1.0 else 0.0

    def get_harm(k):
        h = o.get(k)
        if isinstance(h, list) and len(h) >= 8:
            try:
                return [round(float(x), 2) for x in h[:8]]
            except (ValueError, TypeError):
                return None
        return None

    van_raw, vbn_raw, vcn_raw = num("van"), num("vbn"), num("vcn")
    ia_raw, ib_raw, ic_raw = num("ia"), num("ib"), num("ic")

    # Deteksi mode sistem
    with lock:
        mode_cfg = state.get("mode_setting", DEFAULT_MODE)
    if mode_cfg == "1PH":
        is_1phase = True
    elif mode_cfg == "3PH":
        is_1phase = False
    else:  # AUTO: fasa 2 dan 3 tidak bertegangan -> sumber 1-fasa
        is_1phase = (vbn_raw < 30.0 and vcn_raw < 30.0)
    sys_mode = "1PH" if is_1phase else "3PH"

    # Frekuensi: None jika di luar rentang wajar (mis. 0 Hz saat tidak ada tegangan)
    freq = opt("freq")
    if freq is not None and not (40.0 <= freq <= 70.0):
        freq = None

    # Daya dari meter (None jika tidak dikirim)
    p_in, q_in = opt("p_total"), opt("q_total")

    # Faktor daya: dari payload, atau dihitung dari P dan Q; None bila tidak dapat ditentukan (mis. tanpa beban)
    pf_in = opt("pf_avg") if "pf_avg" in o else opt("pf")
    if pf_in is not None:
        pf_avg = max(0.0, min(1.0, abs(pf_in)))
    elif p_in is not None and q_in is not None and math.hypot(p_in, q_in) > 0.01:
        pf_avg = max(0.0, min(1.0, abs(p_in) / math.hypot(p_in, q_in)))
    else:
        pf_avg = None
    pf_use = pf_avg if pf_avg else 1.0   # hanya untuk perhitungan cadangan

    if is_1phase:
        # ===== MODE 1-PHASE (L1 + N): L2 & L3 = 0 =====
        van, vbn, vcn = van_raw, 0.0, 0.0
        vab = vbc = vca = 0.0
        v_ll_avg = v_ll_min = v_ll_max = 0.0
        v_unb = v_ln_unb = None            # unbalance tidak bermakna pada 1-fasa

        v_ln_avg = v_ln_min = v_ln_max = round(van, 2)

        ia, ib, ic = ia_raw, 0.0, 0.0
        i_avg = i_min = i_max = round(ia, 2)
        in_curr = num("in_curr", ia)   # 1-fasa: arus netral = arus fasa
        i_unb = None
        i_unb_a = i_unb_b = i_unb_c = None

        p_total = round(p_in, 2) if p_in is not None else round(van * ia * pf_use / 1000.0, 2)
        p1, p2, p3 = p_total, 0.0, 0.0
        p_avg = p_min = p_max = p_total

        q_total = round(q_in, 2) if q_in is not None else est_q(p_total, pf_use)
        q1, q2, q3 = q_total, 0.0, 0.0
        q_avg = q_min = q_max = q_total

        s_total = round(math.hypot(p_total, q_total), 2)
        s1, s2, s3 = s_total, 0.0, 0.0
        pf1, pf2, pf3 = pf_avg, 0.0, 0.0

        thd_va = thd_pair("thd_van", "thd_va")
        thd_vb = thd_vc = None
        thd_v_avg = thd_va if thd_va is not None else opt("thd_v_avg")

        thd_uab = thd_ubc = thd_uca = None
        thd_u_avg = None

        thd_ia = opt("thd_ia")
        thd_ib = thd_ic = None
        thd_i_avg = thd_ia if thd_ia is not None else opt("thd_i_avg")

    else:
        # ===== MODE 3-PHASE (L1, L2, L3 + N) =====
        van, vbn, vcn = van_raw, vbn_raw, vcn_raw
        v_ln_list = [van, vbn, vcn]
        v_ln_avg = pick("v_ln_avg", sum(v_ln_list) / 3.0)
        v_ln_min = round(min(v_ln_list), 2)
        v_ln_max = round(max(v_ln_list), 2)

        def calc_vll(v1, v2):          # fasa terpisah 120 derajat
            return math.sqrt(max(0.0, v1 ** 2 + v2 ** 2 + v1 * v2))

        vab = pick("vab", calc_vll(van, vbn))
        vbc = pick("vbc", calc_vll(vbn, vcn))
        vca = pick("vca", calc_vll(vcn, van))
        v_ll_list = [vab, vbc, vca]
        v_ll_avg = pick("v_ll_avg", sum(v_ll_list) / 3.0)
        v_ll_min = round(min(v_ll_list), 2)
        v_ll_max = round(max(v_ll_list), 2)

        # Unbalance tegangan: nilai meter (worst) jika ada
        v_unb = pick("v_unb_ll", unb_worst(v_ll_list, v_ll_avg))
        v_ln_unb = pick("v_unb_ln", unb_worst(v_ln_list, v_ln_avg))

        ia, ib, ic = ia_raw, ib_raw, ic_raw
        i_list = [ia, ib, ic]
        i_avg = pick("i_avg", sum(i_list) / 3.0)
        i_min = round(min(i_list), 2)
        i_max = round(max(i_list), 2)

        inx = ia - 0.5 * ib - 0.5 * ic
        iny = (math.sqrt(3) / 2.0) * (ib - ic)
        in_curr = num("in_curr", round(math.sqrt(max(0.0, inx ** 2 + iny ** 2)), 2))

        i_unb = pick("i_unb", unb_worst(i_list, i_avg))
        ue = unb_each(i_list, i_avg)
        i_unb_a = pick("i_unb_a", ue[0])
        i_unb_b = pick("i_unb_b", ue[1])
        i_unb_c = pick("i_unb_c", ue[2])

        tot_i = sum(i_list)
        share = lambda x: (x / tot_i if tot_i > 0 else 1.0 / 3.0)

        p_total = round(p_in, 2) if p_in is not None else round((van * ia + vbn * ib + vcn * ic) * pf_use / 1000.0, 2)
        p1 = pick("p1", p_total * share(ia))
        p2 = pick("p2", p_total * share(ib))
        p3 = pick("p3", p_total - p1 - p2)
        p_min, p_max = round(min(p1, p2, p3), 2), round(max(p1, p2, p3), 2)
        p_avg = round(p_total / 3.0, 2)

        q_total = round(q_in, 2) if q_in is not None else est_q(p_total, pf_use)
        q1 = pick("q1", q_total * share(ia))
        q2 = pick("q2", q_total * share(ib))
        q3 = pick("q3", q_total - q1 - q2)
        q_min, q_max = round(min(q1, q2, q3), 2), round(max(q1, q2, q3), 2)
        q_avg = round(q_total / 3.0, 2)

        s_total = round(math.hypot(p_total, q_total), 2)
        s1 = round(math.hypot(p1, q1), 2)
        s2 = round(math.hypot(p2, q2), 2)
        s3 = round(math.hypot(p3, q3), 2)

        pf1 = round(p1 / s1, 2) if s1 > 0 else pf_avg
        pf2 = round(p2 / s2, 2) if s2 > 0 else pf_avg
        pf3 = round(p3 / s3, 2) if s3 > 0 else pf_avg

        # THD V (Van, Vbn, Vcn) -- rata-rata hanya bila ketiganya terbaca
        thd_va = thd_pair("thd_van", "thd_va")
        thd_vb = thd_pair("thd_vbn", "thd_vb")
        thd_vc = thd_pair("thd_vcn", "thd_vc")
        thd_v_avg = avg_all(thd_va, thd_vb, thd_vc)
        if thd_v_avg is None:
            thd_v_avg = opt("thd_v_avg")

        # THD U (Vab, Vbc, Vca)
        thd_uab = thd_pair("thd_uab", "thd_vab")
        thd_ubc = thd_pair("thd_ubc", "thd_vbc")
        thd_uca = thd_pair("thd_uca", "thd_vca")
        thd_u_avg = avg_all(thd_uab, thd_ubc, thd_uca)
        if thd_u_avg is None:
            thd_u_avg = opt("thd_u_avg")

        # THD I (Ia, Ib, Ic)
        thd_ia, thd_ib, thd_ic = opt("thd_ia"), opt("thd_ib"), opt("thd_ic")
        thd_i_avg = avg_all(thd_ia, thd_ib, thd_ic)
        if thd_i_avg is None:
            thd_i_avg = opt("thd_i_avg")

    rd = lambda v, d=2: None if v is None else round(v, d)

    row.update({
        "system_mode": sys_mode,
        "van": round(van, 2), "vbn": round(vbn, 2), "vcn": round(vcn, 2),
        "v_ln_avg": v_ln_avg, "v_ln_min": v_ln_min, "v_ln_max": v_ln_max,
        "vab": round(vab, 2), "vbc": round(vbc, 2), "vca": round(vca, 2),
        "v_ll_avg": v_ll_avg, "v_ll_min": v_ll_min, "v_ll_max": v_ll_max,
        "v_unbalance": v_unb, "v_ln_unbalance": v_ln_unb,
        "ia": round(ia, 2), "ib": round(ib, 2), "ic": round(ic, 2),
        "in_curr": round(in_curr, 2),
        "i_avg": i_avg, "i_min": i_min, "i_max": i_max,
        "i_unbalance": i_unb, "i_unb_a": i_unb_a, "i_unb_b": i_unb_b, "i_unb_c": i_unb_c,
        "freq": rd(freq),
        "p1": p1, "p2": p2, "p3": p3, "p_total": p_total,
        "p_avg": p_avg, "p_min": p_min, "p_max": p_max,
        "q1": q1, "q2": q2, "q3": q3, "q_total": q_total,
        "q_avg": q_avg, "q_min": q_min, "q_max": q_max,
        "s1": s1, "s2": s2, "s3": s3, "s_total": s_total,
        "pf1": rd(pf1), "pf2": rd(pf2), "pf3": rd(pf3), "pf_avg": rd(pf_avg),
        "thd_va": thd_va, "thd_vb": thd_vb, "thd_vc": thd_vc, "thd_v_avg": thd_v_avg,
        "thd_uab": thd_uab, "thd_ubc": thd_ubc, "thd_uca": thd_uca, "thd_u_avg": thd_u_avg,
        "thd_ia": thd_ia, "thd_ib": thd_ib, "thd_ic": thd_ic, "thd_i_avg": thd_i_avg,
        "harmonics_v": get_harm("harmonics_v"),
        "harmonics_i": get_harm("harmonics_i")
    })

    # Unbalance tegangan per saluran dari meter (hanya bermakna pada 3-fasa)
    for k in ("v_unb_ab", "v_unb_bc", "v_unb_ca", "v_unb_an", "v_unb_bn", "v_unb_cn"):
        row[k] = None if is_1phase else rd(opt(k))

    # Akumulasi energi dari register meter (Wh / VARh / VAh); hanya nilai yang terbaca yang diperbarui
    en_new = {k: opt(k) for k in EN_KEYS}

    with lock:
        state["system_mode"] = sys_mode
        last = state["last_rx"]
        dt = min(now - last, 5.0) if last else 0.0        # sampel pertama: tanpa tambahan energi
        # Integrasi trapesium (rata-rata daya sebelumnya dan sekarang)
        state["kwh"] += (((state["last_p"] + p_total) / 2.0) * dt) / 3600.0
        state["kvarh"] += (((state["last_q"] + q_total) / 2.0) * dt) / 3600.0
        state["last_p"], state["last_q"] = p_total, q_total
        state["last_rx"] = now
        state["pkt_count"] += 1
        if any(v is not None for v in en_new.values()):
            for k, v in en_new.items():
                if v is not None:
                    meter_en["vals"][k] = v
            meter_en["ts"] = now
        for k in EN_KEYS:                    # simpan akumulator meter terakhir di tiap baris riwayat (untuk ekspor)
            row[k] = meter_en["vals"].get(k)
        history.append(row)
        agg_add(row)


ERR_TEXT = {
    1: "fungsi ditolak meter",
    2: "alamat register tidak dikenal (peta register meter berbeda?)",
    3: "nilai/jumlah register ditolak meter",
    4: "meter melaporkan slave device failure",
    224: "Slave ID salah",
    225: "fungsi tidak valid",
    226: "timeout, meter tidak menjawab (cek A/B, baud/parity/ID, kabel, terminasi)",
    227: "CRC salah (derau, terminasi, baud/parity, atau arah RS485 tidak stabil)",
    228: "jumlah byte respons tidak cocok dengan permintaan",
}


def diagnose(d):
    """Ringkas kode error Modbus per blok dari ESP32 menjadi teks."""
    names = (("e_cur", "Arus & Tegangan"), ("e_pq", "Daya"), ("e_freq", "Frekuensi"),
             ("e_thd", "THD"), ("e_en", "Energi"))
    codes = {n: d.get(k) for k, n in names if isinstance(d.get(k), int) and d.get(k)}
    if not codes:
        return ""
    text = lambda c: f"{ERR_TEXT.get(c, 'kode ' + str(c))} [{c}]"
    if len(set(codes.values())) == 1 and len(codes) > 1:     # semua blok kena error yang sama
        return "Semua blok: " + text(next(iter(codes.values())))
    return "; ".join(f"{n}: {text(c)}" for n, c in codes.items())


def serial_loop(port, baud=115200):
    """Membaca data JSON dari ESP32 lewat koneksi serial USB (mis. COM5)."""
    evt = stop_evt
    state.update(port=port, host=port, connected=False, device_ok=True, error=None)
    log(f"Menghubungkan ke ESP32 Serial: {port} ({baud} bps)")

    try:
        ser = serial.Serial(port, baud, timeout=1.5)
    except Exception as e:
        err_msg = f"Gagal membuka port serial {port}: {e}"
        state.update(connected=False, error=err_msg)
        log(err_msg, "err")
        return

    state.update(connected=True, error=None)
    log(f"Terhubung ke ESP32 Serial ({port})", "ok")

    last_req = None
    last_diag = ""
    bad_cycles = 0

    while not evt.is_set():
        try:
            raw_line = ser.readline()
            if not raw_line:
                continue
            line = raw_line.decode("utf-8", "ignore").strip()
            if line.startswith("{") and line.endswith("}"):
                try:
                    data = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(data, dict):
                    continue

                req = data.get("req")
                if req is None or req != last_req:
                    last_req = req
                    full = all(data.get(k) is not None for k in ("ia", "van", "p_total", "freq"))
                    diag = diagnose(data)
                    if full:
                        bad_cycles = 0
                        state.update(device_ok=True, error=None)
                        try:
                            ingest(data)
                        except Exception as ex:
                            log(f"Gagal memproses data serial: {ex.__class__.__name__}: {ex}", "err")
                    else:
                        bad_cycles += 1
                    if diag != last_diag:
                        if diag:
                            log("Modbus: " + diag, "err")
                        elif last_diag:
                            log("Modbus kembali normal", "ok")
                        last_diag = diag
                    if bad_cycles >= 5:
                        state.update(device_ok=False,
                                     error="Power meter tidak merespons. " + (diag or "Data tidak lengkap dari ESP32."))
        except Exception as e:
            if not evt.is_set():
                log(f"Koneksi serial {port} terputus: {e}", "err")
                state.update(connected=False, error=f"Koneksi serial {port} terputus: {e}")
            break

    try:
        ser.close()
    except Exception:
        pass
    state["connected"] = False
    log(f"Koneksi Serial {port} dihentikan")


def ethernet_loop(host):
    """Ambil JSON dari ESP32 (W5500) lewat HTTP: http://<host>/data."""
    evt = stop_evt                      # simpan event milik thread ini
    url = f"http://{host}/data"
    sess = requests.Session()
    sess.trust_env = False                  # abaikan proxy Windows/Wi-Fi kampus untuk IP lokal ESP32
    sess.headers["Connection"] = "close"    # ESP32 menutup koneksi tiap respons; hindari reuse koneksi mati
    last_req = None
    last_diag = ""
    bad_cycles = 0
    fail_streak = 0                     # gagal request berturut-turut (abaikan gangguan sesaat)
    warned = False
    state.update(port=host, host=host, connected=False, device_ok=True, error=None)
    log(f"Menghubungkan ke ESP32: {url}")

    while not evt.is_set():
        t0 = time.time()
        try:
            r = sess.get(url, timeout=2.5)
            r.raise_for_status()
            data = r.json()
            if not isinstance(data, dict):
                raise ValueError("format JSON bukan objek")
            fail_streak = 0
            if not state["connected"]:
                log(f"Terhubung ke ESP32 ({host})", "ok")
            warned = False
            state["connected"] = True

            req = data.get("req")           # penghitung request Modbus di ESP32
            if req is None or req != last_req:   # siklus baru -> hindari sampel dobel
                last_req = req
                # sampel dipakai hanya jika arus, tegangan, daya, dan frekuensi semuanya ada
                full = all(data.get(k) is not None for k in ("ia", "van", "p_total", "freq"))
                diag = diagnose(data)
                if full:
                    bad_cycles = 0
                    state.update(device_ok=True, error=None)
                    try:
                        ingest(data)
                    except Exception as ex:      # jangan matikan thread karena satu payload aneh
                        log(f"Gagal memproses data: {ex.__class__.__name__}: {ex}", "err")
                else:
                    bad_cycles += 1
                if diag != last_diag:        # catat hanya saat kondisi berubah
                    if diag:
                        log("Modbus: " + diag, "err")
                    elif last_diag:
                        log("Modbus kembali normal", "ok")
                    last_diag = diag
                # tandai tidak merespons hanya jika gagal berturut-turut (hindari kedip)
                if bad_cycles >= 5:
                    state.update(device_ok=False,
                                 error="Power meter tidak merespons. " + (diag or "Data tidak lengkap dari ESP32."))
        except (requests.RequestException, ValueError) as e:
            fail_streak += 1
            if fail_streak >= FAIL_TOLERANCE:      # baru dianggap putus setelah beberapa kali gagal beruntun
                if state["connected"] or not warned:
                    log(f"ESP32 {host} tidak terjangkau ({e.__class__.__name__})", "err")
                    warned = True
                state.update(connected=False,
                             error=f"ESP32 {host} tidak terjangkau. Cek kabel LAN, IP laptop (192.168.10.10), dan daya ESP32.")
        evt.wait(max(0.0, POLL_S - (time.time() - t0)))

    sess.close()
    state["connected"] = False
    log("Koneksi Ethernet dihentikan")


def _demo_harm(thd, k):
    return [100.0] + [round(thd * f, 2) for f in k]


# Nilai awal akumulator demo diambil dari foto layar PM5350 (Wh / VARh / VAh)
DEMO_EN0 = {
    "ea_del": 145_200_000.0, "ea_rec": 101_450.0,
    "er_del": 16_730_000.0, "er_rec": 16_190_000.0,
    "es_del": 150_890_000.0, "es_rec": 204_870.0,
}
demo_en = dict(DEMO_EN0)


def demo_energy(p_kw, q_kvar):
    """Naikkan akumulator demo selama 1 detik, lalu kembalikan payload energi (12 nilai) seperti dari ESP32."""
    s_kva = math.hypot(p_kw, q_kvar)
    demo_en["ea_del"] += p_kw * 1000.0 / 3600.0
    demo_en["er_del"] += q_kvar * 1000.0 / 3600.0
    demo_en["es_del"] += s_kva * 1000.0 / 3600.0
    out = {}
    for pre in ("ea", "er", "es"):
        d, r = demo_en[pre + "_del"], demo_en[pre + "_rec"]
        out[pre + "_del"] = round(d)
        out[pre + "_rec"] = round(r)
        out[pre + "_sum"] = round(d + r)
        out[pre + "_dif"] = round(d - r)
    return out


def demo_loop():
    evt = stop_evt
    state.update(connected=True, port="DEMO", host="DEMO", device_ok=True, error=None)
    log("Mode simulasi aktif (sesuai mode sumber terpilih)", "ok")
    demo_en.clear()
    demo_en.update(DEMO_EN0)
    t = 0
    while not evt.is_set():
        t += 1
        w = math.sin(t / 10.0)
        noise = (random.random() - 0.5)

        with lock:
            mode_cfg = state.get("mode_setting", DEFAULT_MODE)
        if mode_cfg == "1PH":
            # Simulasi beban 1-Fasa 230V (L1 aktif, L2 & L3 = 0)
            van = 229.0 + 1.8 * w + noise * 0.6
            ia = 5.6 + 1.2 * w + noise * 0.3
            p_tot = round((van * ia * 0.94) / 1000.0, 2)
            q_tot = round(p_tot * 0.36, 2)
            freq = 50.0 + noise * 0.03

            ingest({
                "van": van, "vbn": 0.0, "vcn": 0.0,
                "vab": 0.0, "vbc": 0.0, "vca": 0.0,
                "ia": ia, "ib": 0.0, "ic": 0.0, "in_curr": ia,
                "p_total": p_tot, "q_total": q_tot,
                "freq": freq, "pf_avg": 0.94,
                "thd_van": 2.1 + noise * 0.1,
                "thd_ia": 5.4 + noise * 0.3,
                "harmonics_v": _demo_harm(2.1, [0.65, 0.85, 0.45, 0.25, 0.35, 0.18, 0.12]),
                "harmonics_i": _demo_harm(5.4, [0.70, 0.95, 0.55, 0.30, 0.40, 0.22, 0.15]),
                **demo_energy(p_tot, q_tot)
            })
        else:
            # Simulasi 3-Fasa (AUTO dan 3PH)
            van = 230.0 + 1.8 * w + noise * 0.8
            vbn = 231.2 + 1.5 * math.sin(t / 12.0 + 2.09) + noise * 0.8
            vcn = 229.4 + 1.6 * math.sin(t / 12.0 + 4.18) + noise * 0.8

            ia = 42.0 + 7.0 * w + noise * 1.5
            ib = 39.5 + 6.0 * math.cos(t / 8.0) + noise * 1.5
            ic = 44.5 + 8.0 * math.sin(t / 10.0) + noise * 1.5

            p_tot = round((van * ia + vbn * ib + vcn * ic) * 0.94 / 1000.0, 2)
            q_tot = round(p_tot * 0.36, 2)
            freq = 50.0 + noise * 0.04

            ingest({
                "van": van, "vbn": vbn, "vcn": vcn,
                "ia": ia, "ib": ib, "ic": ic,
                "p_total": p_tot, "q_total": q_tot,
                "freq": freq, "pf_avg": 0.94,
                "thd_van": 2.88, "thd_vbn": 2.55, "thd_vcn": 2.50,
                "thd_uab": 0.68, "thd_ubc": 0.79, "thd_uca": 0.76,
                "thd_ia": 5.6, "thd_ib": 5.1, "thd_ic": 6.0,
                "harmonics_v": _demo_harm(2.1, [0.65, 0.85, 0.45, 0.25, 0.35, 0.18, 0.12]),
                "harmonics_i": _demo_harm(5.6, [0.70, 0.95, 0.55, 0.30, 0.40, 0.22, 0.15]),
                **demo_energy(p_tot, q_tot)
            })
        evt.wait(1)

    state["connected"] = False
    log("Simulasi dihentikan")


def stop_worker():
    global worker, stop_evt
    if worker and worker.is_alive():
        stop_evt.set()
        worker.join(4)
    stop_evt = threading.Event()
    worker = None


# ---------------------------------------------------------------- API Endpoints
@app.get("/")
def index():
    return render_template("index.html")


@app.post("/api/mode")
def api_set_mode():
    """Ubah mode sistem listrik: '1PH' (1-Fasa L1+N), '3PH' (3-Fasa), atau 'AUTO'."""
    d = request.get_json(force=True) if request.is_json else request.form.to_dict()
    m = str(d.get("mode", DEFAULT_MODE)).upper()
    if m not in ("1PH", "3PH", "AUTO"):
        return jsonify(ok=False, error="Mode tidak valid")
    with lock:
        changed = state["mode_setting"] != m
        state["mode_setting"] = m
        if m != "AUTO":
            state["system_mode"] = m
        sm = state["system_mode"]
    if changed:
        reset_session(keep_energy=True)     # jangan campur baris 1PH dan 3PH di riwayat/statistik
        log(f"Mode sumber listrik diubah ke: {m} (riwayat & statistik direset, energi dipertahankan)")
    return jsonify(ok=True, mode=m, system_mode=sm)


@app.get("/api/ports")
def api_ports():
    """Daftar port serial USB yang tersedia di laptop + opsi Ethernet."""
    ports = []
    com_list = []
    for p in serial.tools.list_ports.comports():
        com_list.append(p.device)
        ports.append({
            "device": p.device,
            "desc": f"{p.device} ({p.description or 'USB Serial'})",
            "type": "serial",
            "is_default": "COM5" in p.device.upper()
        })
    ports.append({
        "device": DEFAULT_HOST,
        "desc": f"{DEFAULT_HOST} (W5500 Ethernet LAN)",
        "type": "ethernet",
        "is_default": len(ports) == 0
    })
    return jsonify(ports=ports, com_list=com_list)


@app.post("/api/connect")
def api_connect():
    global worker
    d = request.get_json(force=True) if request.is_json else request.form.to_dict()
    target_in = str(d.get("host", d.get("port", DEFAULT_HOST))).strip()
    baud = int(d.get("baud", 115200))
    stop_worker()

    if target_in.upper() == "DEMO":
        target = "DEMO"
        runner = (demo_loop, ())
    elif target_in.upper().startswith("COM") or target_in.isdigit():
        port_name = f"COM{target_in}" if target_in.isdigit() else target_in.upper()
        target = port_name
        runner = (serial_loop, (port_name, baud))
    else:
        host = normalize_host(target_in)
        if not host:
            return jsonify(ok=False, error="Alamat IP atau Port Serial tidak valid")
        target = host
        runner = (ethernet_loop, (host,))

    if target != state.get("host"):      # sumber berbeda -> jangan campur data lama (mis. demo vs riil)
        reset_session()
        log("Sumber data berubah: riwayat & energi direset")

    worker = threading.Thread(target=runner[0], args=runner[1], daemon=True)
    worker.start()
    time.sleep(1.0)
    return jsonify(ok=state["connected"], error=state["error"], port=state["port"])


@app.post("/api/disconnect")
def api_disconnect():
    stop_worker()
    return jsonify(ok=True)


# ---------------------------------------------------------------- VFD & Inverter Control & Telemetry System
vfd_lock = threading.Lock()
vfd_datalog = deque(maxlen=3000)

vfd_state = {
    "enabled": True,
    "status": "STOPPED",         # STOPPED, RUNNING, ACCEL, DECEL, FAULT
    "direction": "FWD",          # FWD, REV
    "target_freq": 45.00,        # Hz (0.00 - 60.00)
    "output_freq": 0.00,         # Hz
    "output_volt": 0.00,         # V
    "output_curr": 0.00,         # A
    "motor_rpm": 0.0,            # RPM
    "motor_torque_pct": 0.0,     # %
    "motor_torque_nm": 0.0,      # Nm
    "output_power": 0.00,        # kW
    "input_power": 0.00,         # kW (dari PM5300 atau kalkulasi)
    "inverter_eff": 0.00,        # %
    "dc_bus_volt": 545.0,        # Vdc
    "heatsink_temp": 38.5,       # °C
    "motor_poles": 4,            # 2, 4, 6
    "acc_time": 5.0,             # detik
    "dec_time": 5.0,             # detik
    "vf_mode": "LINEAR",         # LINEAR, QUADRATIC, BOOST
    "fault_code": None,          # None, OC, OV, OL, OH, E-STOP
    "control_source": "Direct Ethernet Modbus TCP",
    "energy_saved_kw": 0.00,
    "energy_saved_pct": 0.00,
    "savings_rp_month": 0,
    "last_log_t": 0.0,
    "ethernet": {
        "enabled": True,
        "mode": "SIMULATION",          # "PHYSICAL" or "SIMULATION"
        "target_ip": "192.168.10.2",
        "target_port": 502,
        "slave_id": 1,
        "link_status": "STANDBY",      # STANDBY, CONNECTED, CONNECTING, ERROR
        "cable_plugged": False,
        "ping_ms": None,
        "tx_packets": 0,
        "rx_packets": 0,
        "err_packets": 0,
        "nic_name": "Ethernet (RJ-45)",
        "nic_ip": "192.168.10.10",
        "connected_at": None,
        "last_error": None,
        "traffic_log": [
            f"[{datetime.now().strftime('%H:%M:%S')}] Interface laptop siap: IP 192.168.10.10 / 24",
            f"[{datetime.now().strftime('%H:%M:%S')}] Target VFD disetel ke 192.168.10.2:502 (Modbus TCP)",
            f"[{datetime.now().strftime('%H:%M:%S')}] Engine fisika VFD siap untuk simulasi/koneksi langsung."
        ]
    }
}


def vfd_tick():
    """Perbarui dinamika VFD (ramping frekuensi, kalkulasi fisika motor, efisiensi & datalogging)."""
    with vfd_lock:
        now = time.time()
        st = vfd_state["status"]
        target_f = vfd_state["target_freq"]
        cur_f = vfd_state["output_freq"]
        acc_t = max(1.0, float(vfd_state.get("acc_time", 5.0)))
        dec_t = max(1.0, float(vfd_state.get("dec_time", 5.0)))
        dt = 0.5   # interval pembaruan

        if st in ("RUNNING", "ACCEL"):
            if cur_f < target_f:
                vfd_state["status"] = "ACCEL"
                cur_f = min(target_f, cur_f + (50.0 / acc_t) * dt)
            elif cur_f > target_f:
                vfd_state["status"] = "DECEL"
                cur_f = max(target_f, cur_f - (50.0 / dec_t) * dt)
            else:
                vfd_state["status"] = "RUNNING"
        elif st == "DECEL":
            if cur_f > 0.05:
                cur_f = max(0.0, cur_f - (50.0 / dec_t) * dt)
                if cur_f <= 0.05:
                    cur_f = 0.0
                    vfd_state["status"] = "STOPPED"
            else:
                cur_f = 0.0
                vfd_state["status"] = "STOPPED"
        elif st in ("STOPPED", "FAULT"):
            cur_f = 0.0

        vfd_state["output_freq"] = round(cur_f, 2)

        # Fisika Tegangan V/F
        mode_vf = vfd_state.get("vf_mode", "LINEAR")
        ratio_f = min(1.2, cur_f / 50.0) if cur_f > 0 else 0.0
        v_base = 388.0   # tegangan nominal jala-jala
        v_boost = 16.0 if mode_vf == "BOOST" else 10.0

        if cur_f <= 0.01:
            v_out = 0.0
            i_out = 0.0
            rpm = 0.0
            t_nm = 0.0
            t_pct = 0.0
            p_out = 0.0
        else:
            if mode_vf in ("LINEAR", "BOOST"):
                v_out = min(v_base, v_boost + (v_base - v_boost) * min(1.0, ratio_f))
            else:  # QUADRATIC
                v_out = min(v_base, v_boost + (v_base - v_boost) * (min(1.0, ratio_f) ** 2))

            poles = int(vfd_state.get("motor_poles", 4))
            n_sync = (120.0 * cur_f) / poles
            rpm = n_sync * 0.965  # Slip tipikal 3.5%

            # Torsi & Arus
            if mode_vf == "QUADRATIC":
                t_pct = 25.0 + 70.0 * (min(1.0, ratio_f) ** 2)
            else:
                t_pct = 75.0 + 10.0 * min(1.0, ratio_f)
            t_nm = (15.0 * 9550.0 / 1440.0) * (t_pct / 100.0)  # motor rating 15 kW
            p_out = (t_nm * rpm) / 9550.0
            i_out = (p_out * 1000.0) / (math.sqrt(3) * max(10.0, v_out) * 0.86)

        vfd_state["output_volt"] = round(v_out, 2)
        vfd_state["output_curr"] = round(i_out, 2)
        vfd_state["motor_rpm"] = round(rpm, 1)
        vfd_state["motor_torque_pct"] = round(t_pct, 1)
        vfd_state["motor_torque_nm"] = round(t_nm, 2)
        vfd_state["output_power"] = round(p_out, 2)

        # Daya Input dari PM5300 (jika ada pembacaan live) atau estimasi
        p_pm = None
        with lock:
            if history:
                p_pm = history[-1].get("p_total")
        if p_pm is not None and p_pm > 0.05:
            p_in = p_pm
        else:
            p_in = round((p_out / 0.955 + 0.15) if cur_f > 0 else 0.05, 2)
        vfd_state["input_power"] = round(p_in, 2)

        # Efisiensi Inverter %
        if p_out > 0.1 and p_in > 0.1:
            eff = min(98.5, max(60.0, (p_out / p_in) * 100.0))
        elif cur_f > 0:
            eff = 85.0
        else:
            eff = 0.0
        vfd_state["inverter_eff"] = round(eff, 2)

        # DC Bus Voltage & Heatsink Temp
        v_dc = (v_base * math.sqrt(2)) - (i_out * 0.8)
        vfd_state["dc_bus_volt"] = round(max(0.0, v_dc), 1)
        target_temp = 38.0 + (i_out / 30.0) * 22.0
        cur_temp = vfd_state.get("heatsink_temp", 38.0)
        vfd_state["heatsink_temp"] = round(cur_temp + (target_temp - cur_temp) * 0.05, 1)

        # Analisis Penghematan Energi (Hukum Afinitas P ~ N^3)
        p_dol = 15.0  # rating motor 15 kW jika jalan DOL full speed
        if cur_f > 0:
            p_saved = max(0.0, p_dol - p_in)
            sav_pct = (p_saved / p_dol) * 100.0
            rp_month = round(p_saved * 24.0 * 30.0 * 1444.70)
        else:
            p_saved = 0.0
            sav_pct = 0.0
            rp_month = 0
        vfd_state["energy_saved_kw"] = round(p_saved, 2)
        vfd_state["energy_saved_pct"] = round(sav_pct, 1)
        vfd_state["savings_rp_month"] = rp_month

        # Datalogging: Rekam setiap 1.5 detik jika running/decel/accel, atau tiap 5 detik jika stop
        t_last = vfd_state.get("last_log_t", 0.0)
        log_interval = 1.5 if cur_f > 0 else 5.0
        if now - t_last >= log_interval:
            vfd_state["last_log_t"] = now
            t_str = datetime.now().strftime("%H:%M:%S")
            vfd_datalog.append({
                "ts": now,
                "t": t_str,
                "status": vfd_state["status"],
                "dir": vfd_state["direction"],
                "target_freq": vfd_state["target_freq"],
                "output_freq": vfd_state["output_freq"],
                "rpm": vfd_state["motor_rpm"],
                "v_out": vfd_state["output_volt"],
                "i_out": vfd_state["output_curr"],
                "torque_nm": vfd_state["motor_torque_nm"],
                "torque_pct": vfd_state["motor_torque_pct"],
                "p_out": vfd_state["output_power"],
                "p_in": vfd_state["input_power"],
                "eff": vfd_state["inverter_eff"],
                "dc_bus": vfd_state["dc_bus_volt"],
                "temp": vfd_state["heatsink_temp"]
            })


def add_vfd_traffic(msg, kind="info"):
    """Tambah baris log ke konsol trafik Modbus TCP VFD."""
    with vfd_lock:
        t_str = datetime.now().strftime("%H:%M:%S")
        prefix = "[TX]" if kind == "tx" else ("[RX]" if kind == "rx" else ("[ERR]" if kind == "err" else "[SYS]"))
        entry = f"[{t_str}] {prefix} {msg}"
        logs = vfd_state["ethernet"]["traffic_log"]
        logs.append(entry)
        if len(logs) > 60:
            logs.pop(0)


def test_vfd_tcp_ping(host, port=502, timeout=1.2):
    """Uji konektivitas TCP socket ke port VFD dan hitung latensi dalam ms."""
    t0 = time.time()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(timeout)
        s.connect((host, int(port)))
        t1 = time.time()
        s.close()
        ms = round((t1 - t0) * 1000.0, 2)
        return True, ms, "TCP Port Terbuka & Merespons Normal"
    except socket.timeout:
        return False, None, f"Timeout ({timeout}s) - VFD pada {host}:{port} tidak merespons"
    except ConnectionRefusedError:
        t1 = time.time()
        ms = round((t1 - t0) * 1000.0, 2)
        return False, ms, f"Host {host} merespons, namun Port {port} ditolak (Port belum dibuka/salah)"
    except Exception as e:
        return False, None, str(e)


def check_ethernet_nic():
    """Periksa status fisik kabel LAN & IP pada antarmuka Ethernet laptop."""
    cable_up = False
    nic_ip = "192.168.10.10"
    try:
        out = subprocess.check_output(
            ['powershell', '-NoProfile', '-Command', 
             'Get-NetAdapter -Name Ethernet -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Status'],
            timeout=2.0
        ).decode('utf-8', errors='ignore').strip()
        cable_up = (out.lower() == 'up')
    except Exception:
        pass
    return cable_up, nic_ip


def vfd_background_worker():
    last_nic_chk = 0.0
    while True:
        try:
            now = time.time()
            if now - last_nic_chk > 3.0:
                last_nic_chk = now
                cable_up, nic_ip = check_ethernet_nic()
                with vfd_lock:
                    vfd_state["ethernet"]["cable_plugged"] = cable_up
                    vfd_state["ethernet"]["nic_ip"] = nic_ip

            vfd_tick()

            # Heartbeat packet counter jika mode Ethernet terhubung
            with vfd_lock:
                eth = vfd_state["ethernet"]
                if eth["link_status"] == "CONNECTED":
                    eth["tx_packets"] += 1
                    eth["rx_packets"] += 1
        except Exception:
            pass
        time.sleep(0.5)


vfd_thread = threading.Thread(target=vfd_background_worker, daemon=True)
vfd_thread.start()


@app.get("/api/vfd/status")
def api_vfd_status():
    with vfd_lock:
        return jsonify(ok=True, vfd=dict(vfd_state))


@app.get("/api/vfd/ethernet/status")
def api_vfd_eth_status():
    with vfd_lock:
        return jsonify(ok=True, ethernet=vfd_state["ethernet"], status=vfd_state["status"])


@app.post("/api/vfd/ethernet/connect")
def api_vfd_eth_connect():
    d = request.get_json(force=True) if request.is_json else request.form.to_dict()
    ip = str(d.get("ip", "192.168.10.2")).strip()
    port = int(d.get("port", 502))
    slave_id = int(d.get("slave_id", 1))
    mode = str(d.get("mode", "SIMULATION")).upper()

    with vfd_lock:
        eth = vfd_state["ethernet"]
        eth["target_ip"] = ip
        eth["target_port"] = port
        eth["slave_id"] = slave_id
        eth["mode"] = mode
        eth["link_status"] = "CONNECTING"

    add_vfd_traffic(f"Memulai koneksi ke VFD {ip}:{port} (Mode: {mode}, Slave: {slave_id})...", "info")

    if mode == "PHYSICAL":
        ok, ms, msg = test_vfd_tcp_ping(ip, port, timeout=1.5)
        with vfd_lock:
            eth = vfd_state["ethernet"]
            if ok:
                eth["link_status"] = "CONNECTED"
                eth["ping_ms"] = ms
                eth["connected_at"] = time.time()
                eth["last_error"] = None
                eth["tx_packets"] += 1
                eth["rx_packets"] += 1
                add_vfd_traffic(f"Handshake TCP Berhasil! Terhubung ke {ip}:{port} ({ms} ms)", "ok")
                log(f"VFD Ethernet Terhubung ke {ip}:{port} ({ms} ms)", "ok")
                return jsonify(ok=True, ethernet=eth)
            else:
                eth["link_status"] = "ERROR"
                eth["last_error"] = msg
                eth["err_packets"] += 1
                add_vfd_traffic(f"Gagal terhubung ke {ip}:{port}: {msg}", "err")
                log(f"VFD Ethernet Gagal ({ip}:{port}): {msg}", "err")
                return jsonify(ok=False, error=msg, ethernet=eth)
    else:
        # Simulation mode: connect smoothly with virtual driver
        with vfd_lock:
            eth = vfd_state["ethernet"]
            eth["link_status"] = "CONNECTED"
            eth["ping_ms"] = 0.8
            eth["connected_at"] = time.time()
            eth["last_error"] = None
            eth["tx_packets"] += 1
            eth["rx_packets"] += 1
        add_vfd_traffic(f"Terhubung via Simulator Fisika Internal (Target Virtual: {ip}:{port})", "ok")
        log(f"VFD Simulator Terhubung (Virtual Host {ip}:{port})", "ok")
        return jsonify(ok=True, ethernet=vfd_state["ethernet"])


@app.post("/api/vfd/ethernet/disconnect")
def api_vfd_eth_disconnect():
    with vfd_lock:
        eth = vfd_state["ethernet"]
        eth["link_status"] = "STANDBY"
        eth["ping_ms"] = None
        add_vfd_traffic("Koneksi Ethernet VFD diputus oleh pengguna.", "info")
        log("VFD Ethernet: Koneksi diputus", "info")
    return jsonify(ok=True, ethernet=vfd_state["ethernet"])


@app.post("/api/vfd/ethernet/ping")
def api_vfd_eth_ping():
    d = request.get_json(force=True) if request.is_json else request.form.to_dict()
    ip = str(d.get("ip", vfd_state["ethernet"]["target_ip"])).strip()
    port = int(d.get("port", vfd_state["ethernet"]["target_port"]))

    add_vfd_traffic(f"Mengirim TCP SYN probe ke {ip}:{port}...", "tx")
    ok, ms, msg = test_vfd_tcp_ping(ip, port, timeout=1.2)
    with vfd_lock:
        eth = vfd_state["ethernet"]
        eth["ping_ms"] = ms
        if ok:
            eth["tx_packets"] += 1
            eth["rx_packets"] += 1
            add_vfd_traffic(f"Balasan TCP ACK diterima dari {ip}:{port} ({ms} ms): {msg}", "rx")
        else:
            eth["err_packets"] += 1
            add_vfd_traffic(f"Probe gagal ke {ip}:{port}: {msg}", "err")
    return jsonify(ok=ok, ping_ms=ms, message=msg, ethernet=vfd_state["ethernet"])


@app.post("/api/vfd/ethernet/scan")
def api_vfd_eth_scan():
    """Pindai subnet laptop 192.168.10.x untuk mencari perangkat VFD yang menyala."""
    subnet_base = "192.168.10."
    found = []
    add_vfd_traffic(f"Memulai pemindaian subnet {subnet_base}1 - 30 pada port 502/80...", "info")

    def probe(host):
        for port in (502, 80, 8080):
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                s.settimeout(0.2)
                s.connect((host, port))
                s.close()
                found.append({"ip": host, "port": port, "label": f"Port {port} Terbuka"})
                break
            except Exception:
                pass

    threads = []
    for i in range(1, 31):
        t = threading.Thread(target=probe, args=(f"{subnet_base}{i}",))
        threads.append(t)
        t.start()
    for t in threads:
        t.join(timeout=0.6)

    add_vfd_traffic(f"Pemindaian selesai: Ditemukan {len(found)} perangkat aktif di {subnet_base}x.", "info")
    return jsonify(ok=True, found=found)


@app.post("/api/vfd/ethernet/traffic/clear")
def api_vfd_eth_traffic_clear():
    with vfd_lock:
        vfd_state["ethernet"]["traffic_log"].clear()
        add_vfd_traffic("Terminal log trafik dibersihkan.", "info")
    return jsonify(ok=True)


@app.post("/api/vfd/control")
def api_vfd_control():
    d = request.get_json(force=True) if request.is_json else request.form.to_dict()
    action = str(d.get("action", "")).lower()
    with vfd_lock:
        if action == "start":
            vfd_state["status"] = "ACCEL"
            vfd_state["fault_code"] = None
            log("VFD Inverter: Perintah START diterima (Akselerasi ke target)", "ok")
        elif action == "stop":
            vfd_state["status"] = "DECEL"
            log("VFD Inverter: Perintah STOP diterima (Deselerasi ke 0 Hz)", "info")
        elif action == "estop":
            vfd_state["status"] = "FAULT"
            vfd_state["fault_code"] = "E-STOP"
            vfd_state["output_freq"] = 0.0
            vfd_state["output_volt"] = 0.0
            vfd_state["output_curr"] = 0.0
            log("VFD Inverter: EMERGENCY STOP diaktifkan!", "err")
        elif action == "dir":
            new_dir = str(d.get("direction", "FWD")).upper()
            if new_dir in ("FWD", "REV"):
                vfd_state["direction"] = new_dir
                log(f"VFD Inverter: Arah putaran diubah ke {new_dir}", "info")
        elif action == "set_freq":
            try:
                val = float(d.get("freq", 45.0))
                val = max(0.0, min(65.0, round(val, 2)))
                vfd_state["target_freq"] = val
                log(f"VFD Inverter: Target frekuensi diatur ke {val:.2f} Hz", "info")
            except (ValueError, TypeError):
                pass
        elif action == "set_params":
            if "acc_time" in d:
                vfd_state["acc_time"] = max(0.5, min(120.0, float(d["acc_time"])))
            if "dec_time" in d:
                vfd_state["dec_time"] = max(0.5, min(120.0, float(d["dec_time"])))
            if "motor_poles" in d:
                vfd_state["motor_poles"] = int(d["motor_poles"])
            if "vf_mode" in d:
                vfd_state["vf_mode"] = str(d["vf_mode"]).upper()
            log(f"VFD Inverter: Parameter diubah (Acc: {vfd_state['acc_time']}s, Dec: {vfd_state['dec_time']}s, Mode: {vfd_state['vf_mode']})", "info")
        elif action == "reset_fault":
            vfd_state["status"] = "STOPPED"
            vfd_state["fault_code"] = None
            log("VFD Inverter: Alarm kesalahan di-reset", "ok")
        elif action == "jog":
            vfd_state["status"] = "RUNNING"
            vfd_state["target_freq"] = 5.0
            log("VFD Inverter: Mode JOG aktif (5.00 Hz)", "info")

        st = dict(vfd_state)
    return jsonify(ok=True, state=st)


@app.get("/api/vfd/datalog")
def api_vfd_datalog():
    n = min(500, max(1, int(request.args.get("n", 60))))
    with vfd_lock:
        rows = list(vfd_datalog)[-n:]
    return jsonify(ok=True, datalog=rows)


@app.post("/api/vfd/datalog/clear")
def api_vfd_datalog_clear():
    with vfd_lock:
        vfd_datalog.clear()
    log("VFD Inverter: Datalog dibersihkan oleh pengguna", "info")
    return jsonify(ok=True)


@app.get("/api/vfd/datalog/export")
def api_vfd_datalog_export():
    with vfd_lock:
        rows = list(vfd_datalog)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    sio = io.StringIO()
    w = csv.writer(sio, delimiter=";")
    w.writerow([
        "Waktu", "Status", "Arah", "Target Hz", "Output Hz", "RPM",
        "Tegangan Out (V)", "Arus Out (A)", "Torsi (Nm)", "Torsi (%)",
        "Daya Motor P_out (kW)", "Daya Input PM5300 P_in (kW)", "Efisiensi Inverter (%)",
        "Tegangan DC Bus (V)", "Suhu Heatsink (C)"
    ])
    for r in rows:
        w.writerow([
            r["t"], r["status"], r["dir"], f"{r['target_freq']:.2f}", f"{r['output_freq']:.2f}",
            f"{r['rpm']:.1f}", f"{r['v_out']:.2f}", f"{r['i_out']:.2f}", f"{r['torque_nm']:.2f}",
            f"{r['torque_pct']:.1f}", f"{r['p_out']:.2f}", f"{r['p_in']:.2f}", f"{r['eff']:.2f}",
            f"{r['dc_bus']:.1f}", f"{r['temp']:.1f}"
        ])
    data = io.BytesIO(sio.getvalue().encode("utf-8-sig"))
    return send_file(data, as_attachment=True, download_name=f"VFD_Inverter_Datalog_{stamp}.csv", mimetype="text/csv")


@app.post("/api/history/clear")
def api_history_clear():
    """Hapus riwayat data, statistik sesi, dan akumulasi energi."""
    reset_session()
    log("Riwayat data dihapus oleh pengguna")
    return jsonify(ok=True)


@app.post("/api/events/clear")
def api_events_clear():
    """Hapus catatan kejadian sistem (event log)."""
    events.clear()
    return jsonify(ok=True)


@app.get("/api/events/export")
def api_events_export():
    """Unduh seluruh catatan kejadian (urut dari yang paling lama).
    ?fmt=csv (default, pemisah titik koma, terbuka rapi di Excel Indonesia) atau ?fmt=txt."""
    rows = list(events)[::-1]
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    label = {"info": "INFO", "ok": "OK", "err": "ERROR"}

    if request.args.get("fmt", "csv").lower() == "txt":
        lines = [f"{e.get('d', '-')} {e['t']} [{label.get(e['kind'], str(e['kind']).upper())}] {e['msg']}"
                 for e in rows]
        text = "\n".join(lines) if lines else "Belum ada catatan kejadian."
        data = io.BytesIO(text.encode("utf-8"))
        return send_file(data, as_attachment=True, download_name=f"PM5350_EventLog_{stamp}.txt",
                         mimetype="text/plain")

    sio = io.StringIO()
    w = csv.writer(sio, delimiter=";")
    w.writerow(["Tanggal", "Waktu", "Jenis", "Pesan"])
    for e in rows:
        w.writerow([e.get("d", "-"), e["t"], label.get(e["kind"], str(e["kind"]).upper()), e["msg"]])
    data = io.BytesIO(sio.getvalue().encode("utf-8-sig"))     # BOM agar Excel membaca UTF-8
    return send_file(data, as_attachment=True, download_name=f"PM5350_EventLog_{stamp}.csv",
                     mimetype="text/csv")


@app.get("/api/data")
def api_data():
    try:
        n = int(request.args.get("n", 60))
    except (ValueError, TypeError):
        n = 60
    n = max(1, min(n, 1200))

    with lock:
        rows = list(history)[-n:]
        age = round(time.time() - state["last_rx"], 1) if state["last_rx"] else None
        st = {
            **state,
            "running": bool(worker and worker.is_alive()),
            "age": age,
            "system_mode": state.get("system_mode", "1PH"),
            "mode_setting": state.get("mode_setting", DEFAULT_MODE)
        }
        session_stats = {}
        if agg:
            session_stats = {
                "v_ln": agg_pack("v_ln_avg"),
                "v_ll": agg_pack("v_ll_avg"),
                "i": agg_pack("i_avg"),
                "p": agg_pack("p_total"),
                "q": agg_pack("q_total"),
                "s": agg_pack("s_total"),
                "pf": agg_pack("pf_avg"),
                "freq": agg_pack("freq"),
                "thd_v": agg_pack("thd_v_avg"),
                "thd_u": agg_pack("thd_u_avg"),
                "thd_i": agg_pack("thd_i_avg"),
                "v_unb": agg_pack("v_unbalance"),
                "i_unb": agg_pack("i_unbalance"),
                "peak_p": agg_pack("p_total")["max"] or 0.0,
                "peak_i": agg_pack("i_max")["max"] or 0.0
            }
        # Akumulasi energi dari register meter: None bila belum pernah terbaca
        meter_energy = None
        if meter_en["ts"]:
            meter_energy = {
                "vals": dict(meter_en["vals"]),
                "age": round(time.time() - meter_en["ts"], 1)
            }

    return jsonify(
        status=st,
        latest=rows[-1] if rows else None,
        history=rows,
        session_stats=session_stats,
        meter_energy=meter_energy,
        events=list(events)[:12],
        rated=RATED_A,
        vfd=dict(vfd_state)
    )


# ---------------------------------------------------------------- Ekspor Excel & PDF: SEMUA parameter dari power meter
# (kunci di baris riwayat, label, satuan, desimal, kelompok). Urutan = urutan kolom di Excel/PDF.
# Catatan: S, PF, serta min/maks/rata-rata daya dihitung dashboard dari P dan Q (firmware tidak membaca register-nya).
PARAMS = [
    # ---- Arus
    ("ia", "Ia", "A", 2, "Arus"),
    ("ib", "Ib", "A", 2, "Arus"),
    ("ic", "Ic", "A", 2, "Arus"),
    ("in_curr", "In (netral)", "A", 2, "Arus"),
    ("i_avg", "I rata-rata", "A", 2, "Arus"),
    ("i_min", "I min", "A", 2, "Arus"),
    ("i_max", "I maks", "A", 2, "Arus"),
    ("i_unb_a", "Unbalance I-A", "%", 2, "Arus"),
    ("i_unb_b", "Unbalance I-B", "%", 2, "Arus"),
    ("i_unb_c", "Unbalance I-C", "%", 2, "Arus"),
    ("i_unbalance", "Unbalance I worst", "%", 2, "Arus"),
    # ---- Tegangan L-N
    ("van", "Van", "V", 2, "Tegangan L-N"),
    ("vbn", "Vbn", "V", 2, "Tegangan L-N"),
    ("vcn", "Vcn", "V", 2, "Tegangan L-N"),
    ("v_ln_avg", "V L-N rata-rata", "V", 2, "Tegangan L-N"),
    ("v_ln_min", "V L-N min", "V", 2, "Tegangan L-N"),
    ("v_ln_max", "V L-N maks", "V", 2, "Tegangan L-N"),
    ("v_unb_an", "Unbalance Van", "%", 2, "Tegangan L-N"),
    ("v_unb_bn", "Unbalance Vbn", "%", 2, "Tegangan L-N"),
    ("v_unb_cn", "Unbalance Vcn", "%", 2, "Tegangan L-N"),
    ("v_ln_unbalance", "Unbalance L-N worst", "%", 2, "Tegangan L-N"),
    # ---- Tegangan L-L
    ("vab", "Vab", "V", 2, "Tegangan L-L"),
    ("vbc", "Vbc", "V", 2, "Tegangan L-L"),
    ("vca", "Vca", "V", 2, "Tegangan L-L"),
    ("v_ll_avg", "V L-L rata-rata", "V", 2, "Tegangan L-L"),
    ("v_ll_min", "V L-L min", "V", 2, "Tegangan L-L"),
    ("v_ll_max", "V L-L maks", "V", 2, "Tegangan L-L"),
    ("v_unb_ab", "Unbalance Vab", "%", 2, "Tegangan L-L"),
    ("v_unb_bc", "Unbalance Vbc", "%", 2, "Tegangan L-L"),
    ("v_unb_ca", "Unbalance Vca", "%", 2, "Tegangan L-L"),
    ("v_unbalance", "Unbalance L-L worst", "%", 2, "Tegangan L-L"),
    # ---- Daya aktif, reaktif, frekuensi
    ("p1", "P L1", "kW", 2, "Daya Aktif, Reaktif dan Frekuensi"),
    ("p2", "P L2", "kW", 2, "Daya Aktif, Reaktif dan Frekuensi"),
    ("p3", "P L3", "kW", 2, "Daya Aktif, Reaktif dan Frekuensi"),
    ("p_total", "P total", "kW", 2, "Daya Aktif, Reaktif dan Frekuensi"),
    ("q1", "Q L1", "kVAR", 2, "Daya Aktif, Reaktif dan Frekuensi"),
    ("q2", "Q L2", "kVAR", 2, "Daya Aktif, Reaktif dan Frekuensi"),
    ("q3", "Q L3", "kVAR", 2, "Daya Aktif, Reaktif dan Frekuensi"),
    ("q_total", "Q total", "kVAR", 2, "Daya Aktif, Reaktif dan Frekuensi"),
    ("freq", "Frekuensi", "Hz", 2, "Daya Aktif, Reaktif dan Frekuensi"),
    # ---- Daya semu & faktor daya
    ("s1", "S L1", "kVA", 2, "Daya Semu dan Faktor Daya"),
    ("s2", "S L2", "kVA", 2, "Daya Semu dan Faktor Daya"),
    ("s3", "S L3", "kVA", 2, "Daya Semu dan Faktor Daya"),
    ("s_total", "S total", "kVA", 2, "Daya Semu dan Faktor Daya"),
    ("pf1", "PF L1", "", 2, "Daya Semu dan Faktor Daya"),
    ("pf2", "PF L2", "", 2, "Daya Semu dan Faktor Daya"),
    ("pf3", "PF L3", "", 2, "Daya Semu dan Faktor Daya"),
    ("pf_avg", "PF rata-rata", "", 2, "Daya Semu dan Faktor Daya"),
    # ---- THD
    ("thd_va", "THD V Van", "%", 2, "THD (Total Harmonic Distortion)"),
    ("thd_vb", "THD V Vbn", "%", 2, "THD (Total Harmonic Distortion)"),
    ("thd_vc", "THD V Vcn", "%", 2, "THD (Total Harmonic Distortion)"),
    ("thd_v_avg", "THD V rata-rata", "%", 2, "THD (Total Harmonic Distortion)"),
    ("thd_uab", "THD U Vab", "%", 2, "THD (Total Harmonic Distortion)"),
    ("thd_ubc", "THD U Vbc", "%", 2, "THD (Total Harmonic Distortion)"),
    ("thd_uca", "THD U Vca", "%", 2, "THD (Total Harmonic Distortion)"),
    ("thd_u_avg", "THD U rata-rata", "%", 2, "THD (Total Harmonic Distortion)"),
    ("thd_ia", "THD I Ia", "%", 2, "THD (Total Harmonic Distortion)"),
    ("thd_ib", "THD I Ib", "%", 2, "THD (Total Harmonic Distortion)"),
    ("thd_ic", "THD I Ic", "%", 2, "THD (Total Harmonic Distortion)"),
    ("thd_i_avg", "THD I rata-rata", "%", 2, "THD (Total Harmonic Distortion)"),
    # ---- Akumulasi energi register meter (nilai mentah, sama dengan layar Accum Wh / VARh / VAh)
    ("ea_del", "Aktif Delivered", "Wh", 0, "Akumulasi Energi Meter"),
    ("ea_rec", "Aktif Received", "Wh", 0, "Akumulasi Energi Meter"),
    ("ea_sum", "Aktif Del+Rec", "Wh", 0, "Akumulasi Energi Meter"),
    ("ea_dif", "Aktif Del-Rec", "Wh", 0, "Akumulasi Energi Meter"),
    ("er_del", "Reaktif Delivered", "VARh", 0, "Akumulasi Energi Meter"),
    ("er_rec", "Reaktif Received", "VARh", 0, "Akumulasi Energi Meter"),
    ("er_sum", "Reaktif Del+Rec", "VARh", 0, "Akumulasi Energi Meter"),
    ("er_dif", "Reaktif Del-Rec", "VARh", 0, "Akumulasi Energi Meter"),
    ("es_del", "Semu Delivered", "VAh", 0, "Akumulasi Energi Meter"),
    ("es_rec", "Semu Received", "VAh", 0, "Akumulasi Energi Meter"),
    ("es_sum", "Semu Del+Rec", "VAh", 0, "Akumulasi Energi Meter"),
    ("es_dif", "Semu Del-Rec", "VAh", 0, "Akumulasi Energi Meter"),
]
PARAM_GROUPS = list(dict.fromkeys(p[4] for p in PARAMS))      # urutan kelompok, tanpa duplikat
GROUP_COLORS = {                                              # warna header Excel (gelap, teks putih)
    "Arus": "9A3412",
    "Tegangan L-N": "1E40AF",
    "Tegangan L-L": "0F766E",
    "Daya Aktif, Reaktif dan Frekuensi": "6D28D9",
    "Daya Semu dan Faktor Daya": "A16207",
    "THD (Total Harmonic Distortion)": "BE123C",
    "Akumulasi Energi Meter": "334155",
}
FOOTNOTE = ("Catatan: S, PF, serta nilai min/maks/rata-rata daya dihitung dashboard dari P dan Q. "
            "Akumulasi energi memakai nilai mentah register meter (Wh / VARh / VAh). "
            "Kolom bertanda '-' berarti meter tidak mengirim nilainya (mis. fasa tidak aktif pada 1-Fasa).")


def num_fmt(dec):
    return "#,##0" if dec == 0 else "0." + "0" * dec


def fnum(v, dec):
    if v is None:
        return "-"
    return f"{v:,.{dec}f}" if dec == 0 else f"{v:.{dec}f}"


def param_header(p):
    return f"{p[1]} ({p[2]})" if p[2] else p[1]


def param_stats(rows):
    """{kunci: (terakhir, min, rata-rata, maks)} atau None jika tidak ada nilai sama sekali."""
    out = {}
    for key, *_ in PARAMS:
        xs = [r[key] for r in rows if r.get(key) is not None]
        out[key] = (xs[-1], min(xs), sum(xs) / len(xs), max(xs)) if xs else None
    return out


def row_time(r):
    return datetime.fromtimestamp(r["ts"]).strftime("%Y-%m-%d %H:%M:%S")


def no_data_response():
    return jsonify(ok=False, error="Belum ada data untuk diekspor. Hubungkan ke ESP32 (atau jalankan Simulasi) dan tunggu beberapa detik."), 400


def get_summary_metrics(rows):
    if not rows:
        return [("Status", "Tidak ada data terkumpul")]

    def col(k):
        return [r[k] for r in rows if r.get(k) is not None]

    avg = lambda xs: round(sum(xs) / len(xs), 2) if xs else "-"

    v_ln, v_ll = col("v_ln_avg"), col("v_ll_avg")
    i_avg = col("i_avg")
    p, q = col("p_total"), col("q_total")
    pf = col("pf_avg")
    f = col("freq")
    thd_v, thd_u, thd_i = col("thd_v_avg"), col("thd_u_avg"), col("thd_i_avg")
    v_unb, i_unb = col("v_unbalance"), col("i_unbalance")

    is_1ph = (state.get("system_mode") == "1PH")

    summary = [
        ("Jumlah Sampel Data", len(rows)),
        ("Mode Sumber Listrik", "1-Phase (Fasa Tunggal L1+N)" if is_1ph else "3-Phase (3F+N)"),
        ("Waktu Mulai Pengukuran", rows[0]["t"]),
        ("Waktu Akhir Pengukuran", rows[-1]["t"]),
        ("Tegangan L-N Rata-rata (V)", avg(v_ln)),
        ("Tegangan L-N (Min / Max) (V)", f"{round(min(v_ln), 2)} / {round(max(v_ln), 2)}" if v_ln else "-"),
        ("Tegangan L-L Rata-rata (V)", "0.00 (N/A 1-Fasa)" if is_1ph else avg(v_ll)),
        ("Arus Rata-rata Beban (A)", avg(i_avg)),
        ("Daya Aktif Rata-rata (kW)", avg(p)),
        ("Daya Aktif Puncak (kW)", round(max(p), 2) if p else "-"),
        ("Daya Reaktif Rata-rata (kVAR)", avg(q)),
        ("Faktor Daya Rata-rata (PF)", avg(pf)),
        ("Frekuensi Rata-rata (Hz)", avg(f)),
        ("Unbalance Tegangan L-L Maks (%)", "N/A (1-Fasa)" if is_1ph else (round(max(v_unb), 2) if v_unb else "-")),
        ("Unbalance Arus Maks (%)", "N/A (1-Fasa)" if is_1ph else (round(max(i_unb), 2) if i_unb else "-")),
        ("THD V Rata-rata (%)", avg(thd_v)),
        ("THD U Rata-rata (%)", "N/A (1-Fasa)" if is_1ph else avg(thd_u)),
        ("THD I Rata-rata (%)", avg(thd_i)),
        ("Energi Aktif Kumulatif Sesi (kWh)", round(state["kwh"], 4)),
        ("Energi Reaktif Kumulatif Sesi (kVARh)", round(state["kvarh"], 4))
    ]
    return summary


# ---------------------------------------------------------------- Ekspor Excel
@app.get("/api/export/xlsx")
def export_xlsx():
    try:
        with lock:
            rows = list(history)
            mode = state.get("system_mode", "1PH")
        if not rows:
            return no_data_response()

        wb = Workbook()
        ws0 = wb.active
        ws0.title = "Ringkasan Metering"

        ws0["A1"] = "LAPORAN RESMI METERING POWER METER PM5350"
        ws0["A1"].font = Font(size=16, bold=True, color="1E3A8A")
        ws0["A2"] = ("Dicetak: " + datetime.now().strftime("%d-%m-%Y %H:%M:%S") + " WIB | Mode: " + mode +
                     " | Periode data: " + row_time(rows[0]) + " s/d " + row_time(rows[-1]))
        ws0["A2"].font = Font(size=11, italic=True, color="64748B")

        thin = Side(style="thin", color="CBD5E1")
        summary = get_summary_metrics(rows)
        r0 = 5
        for i, (k, v) in enumerate(summary, start=r0):
            c1 = ws0.cell(i, 1, k)
            c2 = ws0.cell(i, 2, v)              # angka tetap angka agar bisa dipakai rumus
            c1.font = Font(bold=True, color="0F172A")
            c2.font = Font(bold=True, color="2563EB")
            c2.alignment = Alignment(horizontal="right")
            c1.border = Border(bottom=thin, right=thin)
            c2.border = Border(bottom=thin)
            c1.fill = PatternFill("solid", fgColor="F8FAFC")

        # ---- Tabel statistik semua parameter
        ri = r0 + len(summary) + 2
        ws0.cell(ri, 1, "Statistik Semua Parameter dari Power Meter (selama data terkumpul)").font = Font(size=13, bold=True, color="1E3A8A")
        ri += 1
        for j, h in enumerate(["Parameter", "Satuan", "Terakhir", "Min", "Rata-rata", "Maks"], start=1):
            c = ws0.cell(ri, j, h)
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor="1E40AF")
            c.alignment = Alignment(horizontal="center")
        ri += 1
        stats = param_stats(rows)
        last_group = None
        for key, label, unit, dec, grp in PARAMS:
            if grp != last_group:
                last_group = grp
                for j in range(1, 7):
                    ws0.cell(ri, j).fill = PatternFill("solid", fgColor=GROUP_COLORS.get(grp, "334155"))
                gc = ws0.cell(ri, 1, grp)
                gc.font = Font(bold=True, color="FFFFFF")
                ri += 1
            ws0.cell(ri, 1, label).font = Font(color="0F172A")
            ws0.cell(ri, 2, unit or "-").alignment = Alignment(horizontal="center")
            s = stats[key]
            for j in range(4):
                c = ws0.cell(ri, 3 + j, round(s[j], dec) if s else "-")
                c.alignment = Alignment(horizontal="right")
                if s:
                    c.number_format = num_fmt(dec)
            for j in range(1, 7):
                ws0.cell(ri, j).border = Border(bottom=thin)
            ri += 1
        ri += 1
        ws0.cell(ri, 1, FOOTNOTE).font = Font(italic=True, size=9, color="64748B")

        ws0.column_dimensions["A"].width = 42
        ws0.column_dimensions["B"].width = 26
        for col in "CDEF":
            ws0.column_dimensions[col].width = 16

        # ---- Data lengkap (semua parameter, satu baris per sampel)
        ws = wb.create_sheet("Data Lengkap")
        headers = ["Waktu"] + [param_header(p) for p in PARAMS]
        ws.append(headers)
        ws.row_dimensions[1].height = 34
        for idx, c in enumerate(ws[1]):
            grp = PARAMS[idx - 1][4] if idx > 0 else None
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor=GROUP_COLORS.get(grp, "1E293B"))
            c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

        for r in rows:
            ws.append([row_time(r)] + [r.get(p[0]) for p in PARAMS])

        for idx, p in enumerate(PARAMS, start=2):
            letter = ws.cell(1, idx).column_letter
            fmt_code = num_fmt(p[3])
            for c in ws[letter][1:]:
                c.number_format = fmt_code
            ws.column_dimensions[letter].width = 17 if p[3] == 0 else 13
        ws.column_dimensions["A"].width = 20
        ws.freeze_panes = "B2"
        ws.auto_filter.ref = ws.dimensions

        # ---- Grafik tren daya aktif
        if len(rows) > 2:
            p_col = [p[0] for p in PARAMS].index("p_total") + 2     # tidak rapuh jika kolom ditambah
            ch = LineChart()
            ch.title = "Tren Daya Aktif (kW) PM5350"
            ch.height, ch.width = 10, 22
            ch.add_data(Reference(ws, min_col=p_col, min_row=1, max_row=len(rows) + 1), titles_from_data=True)
            ch.set_categories(Reference(ws, min_col=1, min_row=2, max_row=len(rows) + 1))
            ws0.add_chart(ch, "H5")

        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        filename = datetime.now().strftime("PM5350_Metering_%Y%m%d_%H%M%S.xlsx")
        return send_file(
            buf,
            as_attachment=True,
            download_name=filename,
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
    except Exception as ex:
        app.logger.exception("Ekspor Excel gagal")
        log(f"Ekspor Excel gagal: {ex.__class__.__name__}: {ex}", "err")
        return jsonify(ok=False, error=f"Ekspor Excel gagal: {ex.__class__.__name__}: {ex}"), 500


# ---------------------------------------------------------------- Ekspor PDF
PDF_HISTORY_ROWS = 40      # jumlah baris riwayat per tabel (diambil merata dari seluruh data)


@app.get("/api/export/pdf")
def export_pdf():
    try:
        with lock:
            rows = list(history)
            mode = state.get("system_mode", "1PH")
        if not rows:
            return no_data_response()

        buf = io.BytesIO()
        doc = SimpleDocTemplate(
            buf,
            pagesize=landscape(A4),
            leftMargin=1.0 * cm,
            rightMargin=1.0 * cm,
            topMargin=1.2 * cm,
            bottomMargin=1.2 * cm,
            title="Laporan Power Meter PM5350"
        )
        sty = getSampleStyleSheet()
        avail = landscape(A4)[0] - 2.0 * cm

        navy = colors.HexColor("#1E3A8A")
        blue = colors.HexColor("#2563EB")
        alt_bg = colors.HexColor("#F8FAFC")
        grid = colors.HexColor("#CBD5E1")

        els = [
            Paragraph("<b>LAPORAN LENGKAP MONITORING POWER METER SCHNEIDER PM5350</b>", sty["Title"]),
            Paragraph(
                f"Waktu Ekspor: {datetime.now().strftime('%d-%m-%Y %H:%M:%S')} WIB | Mode Sumber: {mode} | "
                f"Periode data: {row_time(rows[0])} s/d {row_time(rows[-1])} | Jumlah sampel: {len(rows)}",
                sty["Normal"]
            ),
            Spacer(1, 10)
        ]

        # ---- Ringkasan
        summary_data = [[Paragraph(f"<b>{xml_escape(str(k))}</b>", sty["Normal"]), str(v)] for k, v in get_summary_metrics(rows)]
        half = len(summary_data) // 2 + len(summary_data) % 2
        left_side = summary_data[:half]
        right_side = summary_data[half:]
        while len(right_side) < len(left_side):
            right_side.append(["", ""])
        combined = [[k1, v1, k2, v2] for (k1, v1), (k2, v2) in zip(left_side, right_side)]

        t1 = Table(combined, colWidths=[7.0 * cm, 4.5 * cm, 7.0 * cm, 4.5 * cm])
        t1.setStyle(TableStyle([
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("LINEBELOW", (0, 0), (-1, -1), 0.3, colors.lightgrey),
            ("TEXTCOLOR", (1, 0), (1, -1), blue),
            ("TEXTCOLOR", (3, 0), (3, -1), blue),
            ("ALIGN", (1, 0), (1, -1), "RIGHT"),
            ("ALIGN", (3, 0), (3, -1), "RIGHT"),
            ("BACKGROUND", (0, 0), (0, -1), alt_bg),
            ("BACKGROUND", (2, 0), (2, -1), alt_bg)
        ]))
        els += [t1, Spacer(1, 12)]

        # ---- Statistik semua parameter
        els.append(Paragraph("<b>Nilai Terakhir dan Statistik Semua Parameter dari Power Meter</b>", sty["Heading3"]))
        stats = param_stats(rows)
        sdata = [["Parameter", "Satuan", "Terakhir", "Min", "Rata-rata", "Maks"]]
        sstyle = [
            ("BACKGROUND", (0, 0), (-1, 0), navy),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTSIZE", (0, 0), (-1, -1), 7.5),
            ("ALIGN", (1, 0), (1, -1), "CENTER"),
            ("ALIGN", (2, 0), (-1, -1), "RIGHT"),
            ("GRID", (0, 0), (-1, -1), 0.25, grid),
            ("TOPPADDING", (0, 0), (-1, -1), 1.5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5),
        ]
        last_group = None
        for key, label, unit, dec, grp in PARAMS:
            if grp != last_group:
                last_group = grp
                ri = len(sdata)
                sdata.append([grp, "", "", "", "", ""])
                sstyle += [
                    ("SPAN", (0, ri), (-1, ri)),
                    ("BACKGROUND", (0, ri), (-1, ri), colors.HexColor("#E2E8F0")),
                    ("FONTNAME", (0, ri), (-1, ri), "Helvetica-Bold"),
                    ("ALIGN", (0, ri), (-1, ri), "LEFT"),
                ]
            s = stats[key]
            sdata.append([label, unit or "-"] + [fnum(s[j], dec) if s else "-" for j in range(4)])
        t_stats = Table(sdata, colWidths=[7.5 * cm, 2.2 * cm, 4.0 * cm, 4.0 * cm, 4.0 * cm, 4.0 * cm], repeatRows=1)
        t_stats.setStyle(TableStyle(sstyle))
        els += [t_stats, Spacer(1, 8), Paragraph(xml_escape(FOOTNOTE), sty["Italic"])]

        # ---- Riwayat data per kelompok parameter (maks PDF_HISTORY_ROWS baris, diambil merata)
        els.append(PageBreak())
        step = max(1, len(rows) // PDF_HISTORY_ROWS)
        sample = rows[::step][-PDF_HISTORY_ROWS:]
        els.append(Paragraph(
            f"<b>Riwayat Data Semua Parameter</b> (menampilkan {len(sample)} dari {len(rows)} sampel, diambil merata)",
            sty["Heading3"]))

        for grp in PARAM_GROUPS:
            cols = [p for p in PARAMS if p[4] == grp]
            els.append(Spacer(1, 6))
            els.append(Paragraph(f"<b>{xml_escape(grp)}</b>", sty["Heading4"]))
            head = ["Waktu"] + [f"{p[1]}\n({p[2]})" if p[2] else p[1] for p in cols]
            data = [head]
            for r in sample:
                data.append([r["t"]] + [fnum(r.get(p[0]), p[3]) for p in cols])
            w_time = 1.8 * cm
            w_col = (avail - w_time) / len(cols)
            tb = Table(data, colWidths=[w_time] + [w_col] * len(cols), repeatRows=1)
            tb.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), navy),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTSIZE", (0, 0), (-1, 0), 6),
                ("FONTSIZE", (0, 1), (-1, -1), 6.5),
                ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
                ("ALIGN", (1, 0), (-1, 0), "CENTER"),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, alt_bg]),
                ("GRID", (0, 0), (-1, -1), 0.25, grid),
                ("TOPPADDING", (0, 0), (-1, -1), 1.5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5),
            ]))
            els.append(tb)

        doc.build(els)
        buf.seek(0)
        filename = datetime.now().strftime("PM5350_Laporan_%Y%m%d_%H%M%S.pdf")
        return send_file(buf, as_attachment=True, download_name=filename, mimetype="application/pdf")
    except Exception as ex:
        app.logger.exception("Ekspor PDF gagal")
        log(f"Ekspor PDF gagal: {ex.__class__.__name__}: {ex}", "err")
        return jsonify(ok=False, error=f"Ekspor PDF gagal: {ex.__class__.__name__}: {ex}"), 500


if __name__ == "__main__":
    if AUTO_CONNECT:
        com_list = [p.device.upper() for p in serial.tools.list_ports.comports()]
        if "COM5" in com_list:
            worker = threading.Thread(target=serial_loop, args=("COM5", 115200), daemon=True)
            worker.start()
        elif com_list:
            worker = threading.Thread(target=serial_loop, args=(com_list[0], 115200), daemon=True)
            worker.start()
        else:
            worker = threading.Thread(target=ethernet_loop, args=(DEFAULT_HOST,), daemon=True)
            worker.start()
    app.run(host=HOST, port=PORT_WEB, debug=False, threaded=True)