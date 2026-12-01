import docx
import re
import json
import uuid
import os
from datetime import datetime
from docx.oxml.ns import qn

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))

KAB_REF = []
kab_path = os.path.join(CURRENT_DIR, "kab_kota_ref.json")
if os.path.exists(kab_path):
    with open(kab_path, "r", encoding="utf-8") as f:
        KAB_REF = json.load(f)

PROV_CODES = {
    'aceh': '11', 'sumatera utara': '12', 'sumut': '12', 'sumatera barat': '13', 'sumbar': '13',
    'riau': '14', 'jambi': '15', 'sumatera selatan': '16', 'sumsel': '16', 'bengkulu': '17',
    'lampung': '18', 'kepulauan bangka belitung': '19', 'babel': '19', 'kepulauan riau': '21', 'kepri': '21',
    'dki jakarta': '31', 'jakarta': '31', 'jawa barat': '32', 'jabar': '32', 'jawa tengah': '33', 'jateng': '33',
    'di yogyakarta': '34', 'daerah istimewa yogyakarta': '34', 'diy': '34', 'yogyakarta': '34',
    'jawa timur': '35', 'jatim': '35', 'banten': '36', 'bali': '51',
    'nusa tenggara barat': '52', 'ntb': '52', 'nusa tenggara timur': '53', 'ntt': '53',
    'kalimantan barat': '61', 'kalbar': '61', 'kalimantan tengah': '62', 'kalteng': '62',
    'kalimantan selatan': '63', 'kalsel': '63', 'kalimantan timur': '64', 'kaltim': '64', 'kalimantan utara': '65', 'kaltara': '65',
    'sulawesi utara': '71', 'sulut': '71', 'sulawesi tengah': '72', 'sulteng': '72',
    'sulawesi selatan': '73', 'sulsel': '73', 'sulawesi tenggara': '74', 'sultra': '74',
    'gorontalo': '75', 'sulawesi barat': '76', 'sulbar': '76',
    'maluku': '81', 'maluku utara': '82', 'malut': '82',
    'papua barat': '91', 'papua': '94', 'papua selatan': '93', 'papua tengah': '94',
    'papua pegunungan': '95', 'papua barat daya': '96'
}

def match_kabupaten_kota(nama_kab, prov_raw="", full_lokasi=""):
    """
    Mencocokkan nama kabupaten/kota ke referensi resmi KAB_REF (id_sdi DIBI).
    Mengutamakan exact match dan filter kode provinsi untuk mencegah salah cocok
    (seperti 'Purbalingga' salah cocok ke 'Lingga', atau 'Kota Batu' salah cocok ke 'Labuhanbatu').
    """
    prov_code = None
    if prov_raw:
        clean_prov = re.sub(r'^(prov\.|provinsi)\s*', '', prov_raw, flags=re.IGNORECASE).strip().lower()
        for p_name, code in PROV_CODES.items():
            if p_name in clean_prov or clean_prov in p_name:
                prov_code = code
                break

    clean_kab = re.sub(r'^(Kab\.|Kota|Kabupaten)\s*', '', (nama_kab or ''), flags=re.IGNORECASE).strip().lower()

    # Pass 1: Exact match dengan filter provinsi
    if clean_kab:
        for k in KAB_REF:
            k_clean = re.sub(r'^(Kab\.|Kota|Kabupaten)\s*', '', k['nama'], flags=re.IGNORECASE).strip().lower()
            if prov_code and not k['id_sdi'].startswith(prov_code):
                continue
            if k_clean == clean_kab or k['nama'].lower() == clean_kab:
                return k

        # Pass 2: Exact match tanpa filter provinsi (fallback)
        for k in KAB_REF:
            k_clean = re.sub(r'^(Kab\.|Kota|Kabupaten)\s*', '', k['nama'], flags=re.IGNORECASE).strip().lower()
            if k_clean == clean_kab or k['nama'].lower() == clean_kab:
                return k

        # Pass 3: Whole-word match dengan filter provinsi (nama lebih panjang diprioritaskan)
        for k in sorted(KAB_REF, key=lambda x: len(x['nama']), reverse=True):
            k_clean = re.sub(r'^(Kab\.|Kota|Kabupaten)\s*', '', k['nama'], flags=re.IGNORECASE).strip().lower()
            if prov_code and not k['id_sdi'].startswith(prov_code):
                continue
            if re.search(r'\b' + re.escape(k_clean) + r'\b', clean_kab) or re.search(r'\b' + re.escape(clean_kab) + r'\b', k_clean):
                return k

    # Pass 4: Pencarian line-by-line pada full_lokasi (misal Gempa Bumi: MBAY-NAGEKEO-NTT)
    if full_lokasi:
        lines = [l.strip() for l in full_lokasi.split('\n') if l.strip()]
        for line_text in lines:
            line_lower = line_text.lower()
            if line_lower.startswith(('prov.', 'provinsi')):
                continue
            for k in sorted(KAB_REF, key=lambda x: len(x['nama']), reverse=True):
                if prov_code and not k['id_sdi'].startswith(prov_code):
                    continue
                k_clean = re.sub(r'^(Kab\.|Kota|Kabupaten)\s*', '', k['nama'], flags=re.IGNORECASE).strip().lower()
                if len(k_clean) >= 4 and re.search(r'\b' + re.escape(k_clean) + r'\b', line_lower):
                    return k

    return None

TIPE_REF = []
tipe_path = os.path.join(CURRENT_DIR, "tipe_bencana_ref.json")
if os.path.exists(tipe_path):
    with open(tipe_path, "r", encoding="utf-8") as f:
        TIPE_REF = json.load(f)

# Load official DIBI 2024 database schema (174 columns from PostgreSQL PostGIS)
DIBI_COLUMNS_META = []
DIBI_ALL_COLUMNS = []
schema_path = os.path.join(CURRENT_DIR, "dibi_schema_sample.json")
if os.path.exists(schema_path):
    try:
        with open(schema_path, "r", encoding="utf-8", errors="ignore") as f:
            _schema_data = json.load(f)
            DIBI_COLUMNS_META = _schema_data.get('dibi2024', {}).get('columns', [])
            DIBI_ALL_COLUMNS = [c['name'] for c in DIBI_COLUMNS_META]
    except Exception as e:
        print(f"Error loading schema: {e}")

def calculate_is_bencana_threshold(rec):
    """
    Ambang Batas (Threshold) Kejadian Bencana berdasarkan Peraturan BNPB No. 7 Tahun 2023
    tentang Petunjuk Pelaksanaan Standar Data Kejadian dan Dampak Bencana:
    Suatu peristiwa dikategorikan sebagai kejadian bencana (is_bencana = True) apabila
    memenuhi MINIMAL SATU dari kriteria ambang batas berikut:
    1. >= 1 orang meninggal dunia (atau hilang).
    2. >= 50 orang terkena dampak, luka-luka, atau mengungsi.
    3. >= 5 unit rumah dan/atau bangunan fasilitas publik mengalami kerusakan.
    4. >= 1 hektar lahan terdampak.
    5. Adanya permintaan dari Pemerintah Daerah untuk diberikan bantuan nasional.
    6. Telah ditetapkan suatu status keadaan darurat bencana.
    Jika tidak memenuhi satupun kriteria di atas -> is_bencana = False (tidak dicentang).
    """
    # 1. 1 orang meninggal dunia (atau hilang)
    md = (rec.get('meninggal', 0) or 0)
    hl = (rec.get('hilang_', 0) or 0)
    if md >= 1 or hl >= 1:
        detail = []
        if md >= 1: detail.append(f"{md} Meninggal")
        if hl >= 1: detail.append(f"{hl} Hilang")
        return True, f"Memenuhi: Korban Jiwa ({', '.join(detail)})"
        
    # 2. 50 orang terkena dampak, luka-luka, atau mengungsi
    menderita = (rec.get('menderita_', 0) or 0)
    mengungsi = (rec.get('mengungsi_', 0) or 0)
    luka = (rec.get('luka_sakit_', 0) or 0)
    total_jiwa = menderita + mengungsi + luka
    if total_jiwa >= 50:
        return True, f"Memenuhi: Dampak Jiwa ({total_jiwa:,} jiwa >= 50: Terdampak {menderita:,}, Mengungsi {mengungsi:,}, Luka {luka})"
        
    # 3. 5 unit rumah dan/atau bangunan fasilitas publik mengalami kerusakan
    total_bangunan = (
        (rec.get('rumah_rusak_berat', 0) or 0) +
        (rec.get('rumah_rusak_sedang', 0) or 0) +
        (rec.get('rumah_rusak_ringan', 0) or 0) +
        (rec.get('rumah_trdm', 0) or 0) +
        (rec.get('kantor_rusak_berat', 0) or 0) +
        (rec.get('kantor_rusak_ringan', 0) or 0) +
        (rec.get('jembatan_rusak_berat', 0) or 0) +
        (rec.get('pendidikan_rusak_berat', 0) or 0) +
        (rec.get('rumah_ibadat_rusak_berat', 0) or 0) +
        (rec.get('fasyankes_rusak_berat', 0) or 0) +
        (rec.get('pasar_rusak_berat', 0) or 0)
    )
    if total_bangunan >= 5:
        return True, f"Memenuhi: Kerusakan Bangunan/Fasum ({total_bangunan} unit >= 5 unit)"
        
    # 4. 1 hektar lahan terdampak
    total_lahan = (
        float(rec.get('lahan_hektar', 0.0) or 0.0) +
        float(rec.get('sawah_hektar', 0.0) or 0.0) +
        float(rec.get('kebun_hektar', 0.0) or 0.0) +
        float(rec.get('hutan_hektar', 0.0) or 0.0)
    )
    if total_lahan >= 1.0:
        return True, f"Memenuhi: Lahan Terdampak ({total_lahan:.2f} Ha >= 1.0 Ha)"
        
    all_text = f"{rec.get('status_', '')} {rec.get('kronologis', '')} {rec.get('upaya_', '')} {rec.get('sumber', '')} {rec.get('kondisi_mutakhir', '')}".lower()
    
    # 5. Adanya permintaan dari Pemerintah Daerah untuk diberikan bantuan nasional
    bantuan_nasional_keywords = [
        'permintaan bantuan nasional', 'permohonan bantuan nasional', 'bantuan nasional',
        'bantuan pemerintah pusat', 'meminta bantuan bnpb', 'permohonan bantuan bnpb',
        'dukungan nasional', 'permohonan bantuan kepada bnpb', 'surat permohonan bantuan bnpb',
        'permohonan dukungan bnpb'
    ]
    if any(kw in all_text for kw in bantuan_nasional_keywords):
        return True, "Memenuhi: Permintaan Pemda untuk Diberikan Bantuan Nasional"

    # 6. Telah ditetapkan suatu status keadaan darurat bencana (Tanggap Darurat)
    # Catatan: SK Siaga Darurat musiman tingkat provinsi (payung musim) TIDAK otomatis
    # menjadikan kejadian lokal berstatus bencana jika dampak korban/kerusakannya nihil / di bawah ambang batas.
    has_tanggap_darurat = any(kw in all_text for kw in [
        'tanggap darurat', 'keadaan tanggap darurat', 'status tanggap darurat',
        'sk tanggap darurat', 'penetapan status tanggap darurat', 'darurat bencana daerah'
    ])
    if has_tanggap_darurat:
        return True, "Memenuhi: Penetapan Status Keadaan Tanggap Darurat Bencana"
        
    return False, "Di bawah ambang batas (Tidak dicentang: Korban < 50, Rumah < 5, Lahan < 1 Ha)"

def extract_deskripsi_tambahan(dampak_raw, ket_raw, parsed_sections=None):
    """
    Mengisi kolom deskripsi HANYA untuk informasi/elemen dampak atau catatan lapangan
    yang TIDAK MEMILIKI TEMPAT/KOLOM KHUSUS di database DIBI.
    Contoh:
    - Pohon tumbang
    - Akses jalan tertutup / jembatan putus / jalan terputus
    - Pemadaman listrik / jaringan listrik terputus
    - Alat berat yang digunakan (jika ada)
    - Kendala lapangan khusus
    SAMA SEKALI TIDAK MEMASUKKAN elemen yang sudah memiliki kolom sendiri (kronologis, upaya,
    status, sumber_daya_manusia, logistik, atau kondisi_mutakhir).
    """
    pieces = []
    combined = (dampak_raw or "") + "\n" + (ket_raw or "")
    
    # 1. Pohon tumbang
    pohon_matches = re.findall(r'([^.\n]*pohon\s+tumbang[^.\n]*)', combined, re.IGNORECASE)
    for p in pohon_matches:
        p_clean = p.strip(" \t-•*\r")
        if p_clean and p_clean not in pieces:
            pieces.append(p_clean)
            
    # 2. Pemadaman listrik / jaringan listrik terputus
    m_listrik = re.findall(r'([^.\n]*(?:listrik\s+padam|pemadaman\s+listrik|jaringan\s+listrik\s+terputus)[^.\n]*)', combined, re.IGNORECASE)
    for l in m_listrik:
        l_clean = l.strip(" \t-•*\r")
        if l_clean and l_clean not in pieces:
            pieces.append(l_clean)
            
    # 3. Akses jalan terputus / tertutup material
    m_jalan = re.findall(r'([^.\n]*(?:akses\s+jalan\s+terputus|jalan\s+tertutup\s+material|jalan\s+terban|jembatan\s+putus)[^.\n]*)', combined, re.IGNORECASE)
    for j in m_jalan:
        j_clean = j.strip(" \t-•*\r")
        if j_clean and j_clean not in pieces:
            pieces.append(j_clean)

    # 4. Alat berat yg digunakan (jika ada di parsed_sections atau text)
    if parsed_sections and parsed_sections.get('alat_berat'):
        ab = parsed_sections.get('alat_berat').strip()
        if ab and not any(ab.lower() == k for k in ['nihil', 'tidak ada', '-']):
            pieces.append(f"Alat berat: {ab}")
    else:
        m_alat = re.search(r'alat\s+berat(?:\s+yg\s+digunakan)?\s*:\s*([^.\n]+)', ket_raw or "", re.IGNORECASE)
        if m_alat:
            val = m_alat.group(1).strip(" \t-•*\r")
            if val and not any(val.lower() == k.lower() for k in ['nihil', 'tidak ada', '-']):
                pieces.append(f"Alat berat: {val}")

    if pieces:
        return " ; ".join(pieces)
    return None

def parse_keterangan_sections(ket_raw):
    """
    Memecah teks kolom Keterangan (cells[4]) menjadi bagian-bagian terstruktur:
    - kronologis
    - upaya_
    - status_
    - sumber_daya_manusia (Pihak/Unsur/Personel yang terlibat)
    - logistik (Kebutuhan mendesak / bantuan)
    - alat_berat
    - kondisi_mutakhir
    - kendala
    """
    if not ket_raw:
        return {}

    HEADER_DEFS = [
        ('kronologis', r'^(?:kronologi(?:s)?)\s*:?'),
        ('upaya_', r'^(?:upaya(?:\s+penanganan)?)\s*:?'),
        ('status_', r'^(?:status(?:\s+darurat|\s+keadaan\s+darurat)?)\s*:?'),
        ('sumber_daya_manusia', r'^(?:(?:unsur|pihak|personel|personil|instansi)\s+(?:yang\s+)?(?:terlibat|terkait)|personil\s+yang\s+terlibat|personel\s+yang\s+terlibat)\s*:?'),
        ('logistik', r'^(?:kebutuhan(?:\s+mendesak|\s+peralatan)?|bantuan(?:\s+yang\s+disalurkan)?|dukungan\s+bantuan)\s*:?'),
        ('alat_berat', r'^(?:alat\s+berat(?:\s+yg\s+digunakan)?|peralatan\s+yang\s+digunakan)\s*:?'),
        ('kondisi_mutakhir', r'^(?:kondisi\s+mutakhir|kondisi\s+terkini|perkembangan\s+terkini)\s*:?'),
        ('dokumentasi', r'^(?:dokumentasi(?:\s+informasi)?)\s*:?'),
        ('kendala', r'^(?:kendala|rencana\s+tindak\s+lanjut|saran(?:\s*[/]\s*tindak\s+lanjut)?)\s*:?'),
    ]

    lines = ket_raw.splitlines()
    sections = {}
    current_cat = None
    current_lines = []

    for line in lines:
        stripped = line.strip()
        if not stripped:
            if current_cat:
                current_lines.append("")
            continue

        matched_cat = None
        content_after_header = ""
        for cat, pat in HEADER_DEFS:
            m = re.match(pat, stripped, re.IGNORECASE)
            if m:
                matched_cat = cat
                content_after_header = stripped[m.end():].strip(" :-\t")
                break

        if matched_cat:
            if current_cat:
                val = "\n".join(current_lines).strip()
                if val:
                    if current_cat in sections:
                        sections[current_cat] += "\n" + val
                    else:
                        sections[current_cat] = val
            current_cat = matched_cat
            current_lines = [content_after_header] if content_after_header else []
        else:
            if current_cat:
                current_lines.append(line)
            else:
                if 'kronologis' not in sections:
                    current_cat = 'kronologis'
                    current_lines = [line]

    if current_cat and current_lines:
        val = "\n".join(current_lines).strip()
        if val:
            if current_cat in sections:
                sections[current_cat] += "\n" + val
            else:
                sections[current_cat] = val

    return sections

def enrich_record_with_dibi_schema(rec, default_operator=""):
    """
    Enriches a parsed logbook record with ALL 174 columns from the DIBI database schema
    (pdsi_staging.dibi2024). Ensures data types and default values match PostgreSQL PostGIS.
    """
    op = default_operator or rec.get('created_by') or 'operator'
    
    # 1. Primary identifier and audit trail
    if not rec.get('id'):
        rec['id'] = str(uuid.uuid4())
        
    if not rec.get('jenis_bencana'):
        rec['jenis_bencana'] = (rec.get('nama_kejadian') or '').upper()
        
    # Deskripsi TIDAK menduplikasi kronologis. Jika sama persis atau kosong, jangan disalin.
    if rec.get('deskripsi') == rec.get('kronologis'):
        rec['deskripsi'] = None

    # Kolom jam dikosongkan di database karena sudah menyatu di kolom dt (timestamp)
    rec['jam'] = None
        
    if not rec.get('created_by'):
        rec['created_by'] = op
    if not rec.get('modified_by'):
        rec['modified_by'] = op

    # Standard default indicator flags matching DIBI database rules
    if 'jumlah_kejadian' not in rec or rec['jumlah_kejadian'] is None:
        rec['jumlah_kejadian'] = 1.0
    if 'jumlah_kejadian_prov' not in rec or rec['jumlah_kejadian_prov'] is None:
        rec['jumlah_kejadian_prov'] = 1.0
    if 'jumlah_bencana_kab' not in rec or rec['jumlah_bencana_kab'] is None:
        rec['jumlah_bencana_kab'] = 1.0
    if 'jml_bencana' not in rec or rec['jml_bencana'] is None:
        rec['jml_bencana'] = 0.0
    if 'jml_bcn_prov' not in rec or rec['jml_bcn_prov'] is None:
        rec['jml_bcn_prov'] = 0.0
    if 'jml_bcn_kabkot' not in rec or rec['jml_bcn_kabkot'] is None:
        rec['jml_bcn_kabkot'] = 0.0

    # Ambang batas bencana (Peraturan BNPB No. 7 Tahun 2023)
    is_bcn, reason_bcn = calculate_is_bencana_threshold(rec)
    rec['is_bencana'] = is_bcn
    rec['alasan_ambang_batas'] = reason_bcn

    if 'is_duplicate' not in rec or rec['is_duplicate'] is None:
        rec['is_duplicate'] = False
    if 'is_locked' not in rec or rec['is_locked'] is None:
        rec['is_locked'] = False
    if 'desa_checked' not in rec or rec['desa_checked'] is None:
        rec['desa_checked'] = False
    if 'desa_diinput' not in rec or rec['desa_diinput'] is None:
        rec['desa_diinput'] = False
    if 'only_lvl_kecamatan' not in rec or rec['only_lvl_kecamatan'] is None:
        rec['only_lvl_kecamatan'] = False
    if 'is_klasifikasi_khusus' not in rec or rec['is_klasifikasi_khusus'] is None:
        rec['is_klasifikasi_khusus'] = False

    # Synchronize all 174 columns according to schema metadata
    for col_info in DIBI_COLUMNS_META:
        col_name = col_info['name']
        col_type = col_info['type']
        
        if col_name in rec and rec[col_name] is not None:
            continue
            
        if col_type in ['integer', 'smallint', 'bigint']:
            rec[col_name] = 0
        elif col_type in ['double precision', 'real']:
            rec[col_name] = 0.0
        elif col_type == 'boolean':
            rec[col_name] = False
        else:
            rec[col_name] = None
            
    return rec

MONTH_MAP = {
    'januari': '01', 'februari': '02', 'maret': '03', 'april': '04',
    'mei': '05', 'juni': '06', 'juli': '07', 'agustus': '08',
    'september': '09', 'oktober': '10', 'november': '11', 'desember': '12'
}

def clean_num(val_str):
    if not val_str:
        return 0
    s = str(val_str).strip()
    m = re.search(r'[-+]?\d[\d.,]*', s)
    if not m:
        return 0
    s = m.group(0)

    if '.' in s and ',' in s:
        dot_idx = s.rfind('.')
        comma_idx = s.rfind(',')
        if dot_idx < comma_idx:  # e.g. 1.926,23
            s = s.replace('.', '').replace(',', '.')
        else:  # e.g. 1,926.23
            s = s.replace(',', '')
    elif ',' in s:
        s = s.replace(',', '.')
    elif '.' in s:
        parts = s.split('.')
        if len(parts) > 2:
            s = s.replace('.', '')
        else:
            # Jika setelah titik bukan 3 digit, maka merupakan desimal (misal 1.5, 0.5, 8.58, 23314.04)
            if len(parts[1]) != 3:
                pass  # tetap simpan titik desimal
            else:
                # 3 digit setelah titik adalah pemisah ribuan (misal 12.022, 1.500)
                s = s.replace('.', '')
    try:
        if '.' in s:
            return float(s)
        return int(s)
    except:
        return 0

def extract_people_count(text, context_keywords=['terdampak', 'menderita']):
    """
    Aturan Korban Jiwa (Terdampak & Mengungsi):
    - Jika sudah ada keterangan ada berapa jiwanya (misal: '20 KK / 58 jiwa' atau '58 jiwa (20 KK)'),
      maka angka JIWA tersebut yang dijadikan acuan.
    - Jika di keterangan HANYA tertulis KK (misal: '33 KK terdampak'),
      maka dihitung 1 KK = 5 jiwa (dikalikan 5).
    - Jika hanya tertulis jiwa, maka angka jiwa tersebut yang diambil.
    """
    if not text:
        return 0
    text_lower = text.lower()
    
    for kw in context_keywords:
        # 1. Pola KK lalu Jiwa: e.g. 20 KK / 58 Jiwa terdampak, 12.022 KK dan 57.311 Jiwa terdampak
        m_combo1 = re.search(r'([\d.,]+)\s*kk\s*(?:/|dan|,|\()\s*(?:±|~)?\s*([\d.,]+)\s*jiwa[^\n\r]*?' + kw, text_lower)
        if m_combo1:
            return clean_num(m_combo1.group(2))
            
        # 2. Pola Jiwa lalu KK: e.g. 58 Jiwa / 20 KK terdampak, 58 Jiwa (20 KK) terdampak
        m_combo2 = re.search(r'([\d.,]+)\s*jiwa\s*(?:/|dan|,|\()\s*(?:±|~)?\s*([\d.,]+)\s*kk[^\n\r]*?' + kw, text_lower)
        if m_combo2:
            return clean_num(m_combo2.group(1))

        # 3. Pola KK / Angka [tanpa kata jiwa] terdampak: e.g. 10 KK / 40 terdampak, 10 KK / 40 mengungsi
        m_combo3 = re.search(r'([\d.,]+)\s*kk\s*/\s*(?:±|~)?\s*([\d.,]+)\s*(?:[^\n\r]*?)?' + kw, text_lower)
        if m_combo3:
            return clean_num(m_combo3.group(2))

        # 4. Pola hanya JIWA terkait keyword
        m_jiwa = re.search(r'(?:±|~)?\s*([\d.,]+)\s*jiwa[^\n\r,.]*?' + kw, text_lower)
        if not m_jiwa:
            m_jiwa = re.search(kw + r'[^\n\r,.:]*?:\s*(?:±|~)?\s*([\d.,]+)\s*jiwa', text_lower)
        
        # 5. Pola hanya KK terkait keyword
        m_kk = re.search(r'(?:±|~)?\s*([\d.,]+)\s*kk[^\n\r,.]*?' + kw, text_lower)
        if not m_kk:
            m_kk = re.search(kw + r'[^\n\r,.:]*?:\s*(?:±|~)?\s*([\d.,]+)\s*kk', text_lower)

        if m_jiwa:
            return clean_num(m_jiwa.group(1))
        elif m_kk:
            # HANYA KK: kalikan 5 jiwa!
            kk_val = clean_num(m_kk.group(1))
            return int(kk_val * 5)

    # Fallback jika tidak ada kata spesifik tapi ada baris KK atau Jiwa di kolom dampak
    if any(k in context_keywords for k in ['terdampak', 'menderita']):
        lines = [l.strip() for l in text_lower.split('\n') if l.strip()]
        for l in lines:
            if 'mengungsi' in l or 'md' in l or 'meninggal' in l or 'hilang' in l or 'luka' in l:
                continue
            m_c1 = re.search(r'([\d.,]+)\s*kk\s*(?:/|dan|,|\()\s*(?:±|~)?\s*([\d.,]+)\s*jiwa', l)
            if m_c1:
                return clean_num(m_c1.group(2))
            m_c2 = re.search(r'([\d.,]+)\s*jiwa\s*(?:/|dan|,|\()\s*(?:±|~)?\s*([\d.,]+)\s*kk', l)
            if m_c2:
                return clean_num(m_c2.group(1))
            m_j = re.search(r'(?:±|~)?\s*([\d.,]+)\s*jiwa', l)
            if m_j:
                return clean_num(m_j.group(1))
            m_k = re.search(r'(?:±|~)?\s*([\d.,]+)\s*kk', l)
            if m_k:
                return int(clean_num(m_k.group(1)) * 5)

    return 0

def clean_sql_str(val):
    if val is None or str(val).strip() == '':
        return "NULL"
    s = str(val).replace("'", "''").strip()
    return f"'{s}'"

def clean_sql_val(val, ctype):
    if val is None or (isinstance(val, str) and val.strip() == ''):
        if ctype in ['integer', 'smallint', 'bigint']:
            return "0"
        elif ctype in ['double precision', 'real']:
            return "0.0"
        elif ctype == 'boolean':
            return "FALSE"
        else:
            return "NULL"
    
    if ctype == 'boolean':
        return "TRUE" if bool(val) else "FALSE"
    elif ctype in ['integer', 'smallint', 'bigint']:
        try:
            return str(int(float(val)))
        except:
            return "0"
    elif ctype in ['double precision', 'real']:
        try:
            return str(float(val))
        except:
            return "0.0"
    elif ctype == 'uuid':
        return f"'{val}'"
    elif 'timestamp' in ctype:
        return f"'{val}'"
    else:
        s = str(val).replace("'", "''")
        return f"'{s}'"

def get_run_color(run):
    if run.font.color and run.font.color.rgb:
        return str(run.font.color.rgb).upper()
    rPr = run._r.find(qn('w:rPr'))
    if rPr is not None:
        color_elem = rPr.find(qn('w:color'))
        if color_elem is not None:
            val = color_elem.get(qn('w:val'))
            if val and val.lower() not in ['000000', 'auto']:
                return val.upper()
    return None

def is_cell_red(cell):
    """
    Memeriksa apakah nomor atau teks pada cell berwarna MERAH (arsip/shift lama/draft).
    Logbook resmi Pusdalops BNPB menggunakan nomor berwarna HITAM untuk kejadian hari aktif.
    """
    for p in cell.paragraphs:
        pPr = p._p.find(qn('w:pPr'))
        if pPr is not None:
            rPr = pPr.find(qn('w:rPr'))
            if rPr is not None:
                color_elem = rPr.find(qn('w:color'))
                if color_elem is not None:
                    val = color_elem.get(qn('w:val'))
                    if val and (val.lower() in ['ff0000', 'red'] or val.lower().startswith('ff0') or val.lower().startswith('c0')):
                        return True
        for r in p.runs:
            c = get_run_color(r)
            if c and (c in ['FF0000', 'RED'] or c.startswith('FF0') or c.startswith('C0')):
                return True
    return False

def is_blank_or_template(cells):
    """
    Memeriksa apakah baris tabel merupakan baris template kosong sisa draft.
    """
    c1 = cells[1].text.strip()
    c2 = cells[2].text.strip() if len(cells) > 2 else ''
    
    # Template tanggal kosong seperti 'November 2026 Pukul.' atau ', Oktober 2026 Pukul. WIB'
    if re.match(r'^[A-Za-z]+\s+\d{4}\s*Pukul\.\s*$', c1, re.IGNORECASE):
        return True
    if re.match(r'^\s*,\s*[A-Za-z]+\s*\d{4}', c1):
        return True
    if re.match(r'^\s*[A-Za-z]+\s*\d{4}\s*Pukul\.\s*WIB\s*$', c1, re.IGNORECASE):
        return True
        
    # Template placeholder lokasi: 'Prov. \nKab. \n( Kecamatan / Desa)\nKec. \nDs.'
    loc_clean = re.sub(r'[\s\(\)/]', '', c2)
    if loc_clean in ['Prov.Kab.KecamatanDesaKec.Ds.', 'Prov.Kab.KecamatanDesa']:
        return True
        
    if len(c1) < 5 or len(c2) < 5:
        return True
        
    return False

def is_activity_or_omc(cells):
    """
    Memeriksa apakah baris tabel merupakan baris kegiatan/OMC (bukan kejadian bencana).
    """
    txt = " ".join(c.text.strip().lower() for c in cells[:3])
    return 'kegiatan, hari' in txt or 'modifikasi cuaca' in txt or 'operasi modifikasi' in txt

def extract_colored_text_from_cell(cell):
    colored_pieces = []
    for p in cell.paragraphs:
        curr_color = None
        curr_text = []
        for r in p.runs:
            c = get_run_color(r)
            if c:
                if c == curr_color:
                    curr_text.append(r.text)
                else:
                    if curr_color and curr_text:
                        t = "".join(curr_text).strip()
                        if len(t) > 1: colored_pieces.append(t)
                    curr_color = c
                    curr_text = [r.text]
            else:
                if curr_color and curr_text:
                    t = "".join(curr_text).strip()
                    if len(t) > 1: colored_pieces.append(t)
                curr_color = None
                curr_text = []
        if curr_color and curr_text:
            t = "".join(curr_text).strip()
            if len(t) > 1: colored_pieces.append(t)
    return colored_pieces

def extract_cell_hyperlinks_with_meta(cell):
    """
    Ekstrak semua URL hyperlink dari sebuah cell docx lengkap dengan metadata warnanya:
    - url: Alamat URL lengkap
    - color: Kode warna teks (jika diformat khusus / beda warna)
    - is_colored: Boolean True jika memiliki warna pembaruan
    - p_idx: Indeks paragraf
    """
    items = []
    if cell is None:
        return items

    part = getattr(cell, 'part', None)
    if not part and hasattr(cell, 'paragraphs') and cell.paragraphs:
        part = getattr(cell.paragraphs[0], 'part', None)

    try:
        tc = getattr(cell, '_tc', None)
        if tc is not None:
            for p_idx, p in enumerate(cell.paragraphs):
                p_elem = p._p
                for hl in p_elem.xpath('.//w:hyperlink'):
                    r_id = hl.get(qn('r:id')) or hl.get('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id')
                    if not r_id:
                        for k, v in hl.attrib.items():
                            if k.endswith('id'):
                                r_id = v
                                break
                    if r_id and part and hasattr(part, 'rels') and r_id in part.rels:
                        rel = part.rels[r_id]
                        target = getattr(rel, 'target_ref', None) or getattr(rel, '_target', None)
                        if target:
                            t_str = str(target).strip()
                            if t_str.startswith('www.'):
                                t_str = 'https://' + t_str
                            if t_str.startswith(('http://', 'https://')):
                                color_val = None
                                run_texts = []
                                for r in hl.xpath('.//w:r'):
                                    run_texts.append(''.join(r.xpath('.//w:t/text()')))
                                    c_nodes = r.xpath('.//w:color')
                                    if c_nodes:
                                        cv = c_nodes[0].get(qn('w:val'))
                                        if cv and cv.lower() not in ['000000', 'auto']:
                                            color_val = cv.upper()
                                is_colored = bool(color_val and color_val not in ['000000', 'AUTO'])
                                items.append({
                                    'url': t_str,
                                    'text': "".join(run_texts).strip(),
                                    'color': color_val,
                                    'is_colored': is_colored,
                                    'p_idx': p_idx
                                })
                for fs in p_elem.xpath('.//w:fldSimple'):
                    instr = fs.get(qn('w:instr')) or fs.get('{http://schemas.openxmlformats.org/wordprocessingml/2006/main}instr') or ''
                    m = re.search(r'HYPERLINK\s+["\']?([^"\'\s>]+)', instr, re.IGNORECASE)
                    if m:
                        u = m.group(1).strip()
                        if u.startswith('www.'): u = 'https://' + u
                        if u.startswith(('http://', 'https://')):
                            items.append({'url': u, 'text': '', 'color': None, 'is_colored': False, 'p_idx': p_idx})
                for it in p_elem.xpath('.//w:instrText'):
                    txt = it.text or ''
                    m = re.search(r'HYPERLINK\s+["\']?([^"\'\s>]+)', txt, re.IGNORECASE)
                    if m:
                        u = m.group(1).strip()
                        if u.startswith('www.'): u = 'https://' + u
                        if u.startswith(('http://', 'https://')):
                            items.append({'url': u, 'text': '', 'color': None, 'is_colored': False, 'p_idx': p_idx})
    except Exception as e:
        pass

    try:
        plain_matches = re.findall(r'https?://[^\s)\]">,]+', cell.text or "")
        existing_urls = [it['url'] for it in items]
        for pm in plain_matches:
            pm_clean = pm.rstrip(".,;)")
            if pm_clean and pm_clean not in existing_urls:
                items.append({'url': pm_clean, 'text': '', 'color': None, 'is_colored': False, 'p_idx': -1})
    except Exception as e:
        pass

    return items

def extract_cell_hyperlinks(cell):
    """
    Ekstrak semua URL hyperlink dari sebuah cell docx unik.
    """
    items = extract_cell_hyperlinks_with_meta(cell)
    urls = []
    for it in items:
        if it['url'] not in urls:
            urls.append(it['url'])
    return urls

def extract_dokumentasi_from_keterangan(cell):
    """
    Ekstrak tautan dokumentasi khusus dari bagian di bawah 'Kondisi Mutakhir:'
    (pada seksi 'Dokumentasi:' atau link yang terletak langsung di bawahnya).
    Menangkap URL hyperlink XML, warna font hyperlink (misal #1155CC / #FF00FF),
    serta tautan plain-text https?://.
    """
    items = []
    if cell is None:
        return items
    
    part = getattr(cell, 'part', None)
    in_dok = False
    after_km = False
    
    for p_idx, p in enumerate(cell.paragraphs):
        txt = p.text.strip().lower()
        if 'kondisi mutakhir' in txt:
            after_km = True
        if 'dokumentasi' in txt:
            in_dok = True
        
        # Link dokumentasi berada di bawah Kondisi Mutakhir (di seksi Dokumentasi atau langsung di bawahnya)
        if in_dok or (after_km and ('http' in txt or bool(p._p.xpath('.//w:hyperlink')))):
            # Berhenti jika menemukan heading seksi berikutnya (seperti 'Saran', 'Rekomendasi', 'Kesimpulan')
            if any(k in txt for k in ['saran:', 'rekomendasi:', 'kesimpulan:']):
                break
            
            p_elem = p._p
            for hl in p_elem.xpath('.//w:hyperlink'):
                r_id = hl.get(qn('r:id')) or hl.get('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id')
                if r_id and part and r_id in part.rels:
                    try:
                        target = str(part.rels[r_id].target_ref).strip()
                        if target:
                            colors = []
                            for c in hl.xpath('.//w:color'):
                                cv = c.get(qn('w:val'))
                                if cv and cv.lower() not in ['000000', 'auto', 'none']:
                                    colors.append(cv.upper())
                            color_val = colors[0] if colors else None
                            items.append({
                                'url': target,
                                'text': p.text.strip(),
                                'color': color_val,
                                'is_colored': bool(color_val),
                                'p_idx': p_idx
                            })
                    except Exception:
                        pass
            
            for it in p_elem.xpath('.//w:instrText'):
                it_txt = it.text or ''
                m = re.search(r'HYPERLINK\s+["\']?([^"\'\s>]+)', it_txt, re.IGNORECASE)
                if m:
                    u = m.group(1).strip()
                    if u.startswith('www.'): u = 'https://' + u
                    if u.startswith(('http://', 'https://')):
                        items.append({'url': u, 'text': p.text.strip(), 'color': None, 'is_colored': False, 'p_idx': p_idx})
            
            for pm in re.findall(r'https?://[^\s)\]">,]+', p.text or ""):
                pm_clean = pm.rstrip(".,;)")
                if pm_clean and not any(it['url'] == pm_clean for it in items):
                    items.append({'url': pm_clean, 'text': '', 'color': None, 'is_colored': False, 'p_idx': p_idx})
                    
    return items

def parse_record_cells(cells, default_operator="", doc_date=None):
    raw_no = cells[0].text.strip()
    m_no = re.match(r'^\d+', raw_no)
    no = m_no.group(0) if m_no else raw_no
    
    waktu_raw = cells[1].text.strip()
    lokasi_raw = cells[2].text.strip()
    dampak_raw = cells[3].text.strip()
    ket_raw = cells[4].text.strip()
    sumber_raw = cells[5].text.strip()
    
    # 1. Detect UPDATE vs INPUT BARU murni berdasarkan dokumen logbook
    has_update_keyword = bool(
        re.search(r'\b(update|pemutakhiran)\b', waktu_raw, re.IGNORECASE) or 
        re.search(r'\b(update|pemutakhiran)\b', ket_raw[:250], re.IGNORECASE) or
        re.search(r'\b(update|pemutakhiran)\b', dampak_raw, re.IGNORECASE) or
        re.search(r'\b(update|pemutakhiran)\b', lokasi_raw, re.IGNORECASE)
    )
    
    # 2. Extract colored text
    colored_updates = {}
    for c_idx, c_name in enumerate(["Waktu", "Lokasi", "Dampak", "Keterangan", "Sumber"]):
        c_pieces = extract_colored_text_from_cell(cells[c_idx+1])
        if c_pieces:
            if c_name == "Keterangan":
                # Abaikan teks berwarna yang semata-mata kutipan SK/Keputusan Kepala Daerah (template aturan)
                real_pieces = [
                    p for p in c_pieces 
                    if not re.search(r'^(?:keputusan|surat keputusan|nomor\s*:?|sk\s+|peraturan)', p.strip(), re.IGNORECASE)
                ]
                if real_pieces:
                    colored_updates[c_name] = real_pieces
            elif c_name != "Sumber":
                colored_updates[c_name] = c_pieces
            
    # Kejadian dikategorikan sebagai UPDATE jika ada indikasi kata "update"/"pemutakhiran"
    # atau terdapat teks perubahan berwarna di Waktu, Lokasi, atau Dampak
    has_colored_change = bool(colored_updates.get("Waktu") or colored_updates.get("Dampak") or colored_updates.get("Lokasi"))
    status_tipe = "UPDATE" if (has_update_keyword or has_colored_change) else "BARU"
    
    m_upd_time = re.search(r'update\s*:?\s*([A-Za-z]+,\s*\d{1,2}\s+[A-Za-z]+\s+(?:\d{4})?[^\n]*)', waktu_raw, re.IGNORECASE)
    update_note = m_upd_time.group(1).strip() if m_upd_time else ""

    # Parse who inputted in Word logbook
    author_logbook = ""
    m_user = re.search(r'Dinput\s*oleh\s*:\s*([^\n\r]+)', sumber_raw, re.IGNORECASE)
    if m_user:
        raw_val = m_user.group(1).strip()
        raw_val = re.split(r'Simampu|Dokumentasi|Update', raw_val, flags=re.IGNORECASE)[0].strip()
        author_logbook = raw_val.rstrip('.,-').strip()

    # Determine created_by: use logbook inputter if present, otherwise current operator
    created_by_val = author_logbook if author_logbook else (default_operator or "operator")
    modified_by_val = default_operator if default_operator else created_by_val

    rec = {
        "id": str(uuid.uuid4()),
        "no": no,
        "status_tipe": status_tipe,
        "is_update": (status_tipe == "UPDATE"),
        "update_note": update_note,
        "colored_updates": colored_updates,
        "kode_bencana": 1010,
        "nama_kejadian": "Banjir",
        "dt": None,
        "jam": None,
        "provinsi": "",
        "kab_kota": "",
        "id_sdi": "",
        "nama_kabupaten": "",
        "kecamatan": "",
        "desa": "",
        "kronologis": "",
        "upaya_": "",
        "status_": "",
        "kondisi_mutakhir": "",
        "sumber_daya_manusia": "",
        "logistik": "",
        "sumber": "",
        "link_dokumentasi": "",
        "dinput_oleh_logbook": author_logbook,
        "created_by": created_by_val,
        "modified_by": modified_by_val,
        "doc_date": str(doc_date) if doc_date else None,
        # Dampak Jiwa
        "meninggal": 0,
        "hilang_": 0,
        "luka_sakit_": 0,
        "luka_berat": 0,
        "luka_ringan": 0,
        "mengungsi_": 0,
        "menderita_": 0,
        # Dampak Rumah & Bangunan
        "rumah_rusak_berat": 0,
        "rumah_rusak_sedang": 0,
        "rumah_rusak_ringan": 0,
        "rumah_trdm": 0,
        "kantor_rusak_berat": 0,
        "kantor_rusak_ringan": 0,
        "jembatan_rusak_berat": 0,
        "lahan_hektar": 0.0,
        "sawah_hektar": 0.0,
    }
    
    # 1. Parse Waktu
    date_match = re.search(r'(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})', waktu_raw)
    dt_str = None
    if date_match:
        day = date_match.group(1).zfill(2)
        month_name = date_match.group(2).lower()
        month = MONTH_MAP.get(month_name, '01')
        year = date_match.group(3)
        dt_str = f"{year}-{month}-{day}"
    
    time_match = re.search(r'(?:Pukul\.?|pkl\.?)\s*(\d{1,2})[.:](\d{2})\s*(WIB|WITA|WIT)?', waktu_raw, re.IGNORECASE)
    if time_match:
        hour = time_match.group(1).zfill(2)
        minute = time_match.group(2)
        # Kolom jam dikosongkan karena jam sudah menyatu di kolom dt (timestamp)
        rec['jam'] = None
        if dt_str:
            rec['dt'] = f"{dt_str} {hour}:{minute}:00"
    elif dt_str:
        rec['dt'] = f"{dt_str} 00:00:00"
        rec['jam'] = None

    # -------------------------------------------------------------
    # ATURAN USER (PANDUAN MUTLAK PENENTUAN STATUS INPUT vs UPDATE):
    # 1. Update di Hari yang Sama:
    #    "kalo update nya di hari yang sama itu masuknya input, pokok klo kurang dari 24 jam"
    #    - Jika update terjadi di hari yang sama dengan tanggal dokumen logbook (d_upd == doc_date), ATAU
    #    - Jika tanggal kejadian berjarak <= 1 hari / <= 24 jam dari periode logbook (doc_date and abs((doc_date - d_inc).days) <= 1), ATAU
    #    - Jika selisih kejadian ke waktu update <= 1 hari (d_inc and d_upd and abs((d_upd - d_inc).days) <= 1):
    #    -> STATUS MUTLAK ADALAH INPUT (BARU / INSERT)!
    # 2. Update Masa Lalu (> 24 Jam):
    #    - Jika kejadian telah berlangsung lama (> 2 hari dari tanggal logbook / update)
    #      DAN terdapat keterangan update/rekapitulasi:
    #    -> Diberi status awal UPDATE untuk diverifikasi ke database.
    #    - Ingat aturan user: "kalo update tapi trnyta gaada di database nah itu brarti input"!
    # -------------------------------------------------------------
    d_inc = None
    if dt_str:
        m_inc = re.search(r'(\d{4})-(\d{2})-(\d{2})', dt_str)
        if m_inc:
            from datetime import date
            d_inc = date(int(m_inc.group(1)), int(m_inc.group(2)), int(m_inc.group(3)))

    d_upd = None
    check_texts = [update_note] + colored_updates.get("Waktu", []) + colored_updates.get("Keterangan", []) + [ket_raw]
    for t in check_texts:
        m_p = re.search(r'(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})', str(t))
        if m_p:
            day = int(m_p.group(1))
            mo = int(MONTH_MAP.get(m_p.group(2).lower(), '0'))
            yr = int(m_p.group(3))
            if mo > 0:
                from datetime import date
                d_upd = date(yr, mo, day)
                break

    if not (has_update_keyword or has_colored_change):
        status_tipe = "BARU"
        rec['status_tipe'] = "BARU"
        rec['is_update'] = False
        rec['detection_reason'] = "🟢 INPUT BARU (INSERT): Tidak ada keterangan update/rekap di logbook"
        rec['diff_summary'] = "Data Laporan Baru (Siap INSERT)"
    else:
        # Ada indikasi kata update atau teks berwarna: tandai UPDATE agar divalidasi ke database
        status_tipe = "UPDATE"
        rec['status_tipe'] = "UPDATE"
        rec['is_update'] = True
        rec['detection_reason'] = f"🟠 UPDATE: Terindikasi Pembaruan Data di Logbook ({update_note or 'Teks Berwarna'})"
        rec['diff_summary'] = f"Pembaruan Data ({update_note or 'Teks Berwarna'})"
        
    waktu_lower = waktu_raw.lower()
    best_tipe = None
    if "banjir bandang" in waktu_lower:
        best_tipe = (1012, "Banjir Bandang")
    elif "banjir rob" in waktu_lower:
        best_tipe = (1011, "Banjir Rob")
    elif "banjir" in waktu_lower and "longsor" in waktu_lower:
        best_tipe = (1013, "Banjir dan Tanah Longsor")
    elif "banjir" in waktu_lower:
        best_tipe = (1010, "Banjir")
    elif "karhutla" in waktu_lower or "kebakaran  hutan" in waktu_lower or "kebakaran hutan" in waktu_lower:
        best_tipe = (1060, "Kebakaran Hutan dan Lahan")
    elif "kekeringan" in waktu_lower:
        best_tipe = (1050, "Kekeringan")
    elif "longsor" in waktu_lower or "gerakan tanah" in waktu_lower:
        best_tipe = (1020, "Tanah Longsor")
    elif "angin kencang" in waktu_lower or "puting beliung" in waktu_lower or "cuaca ekstrem" in waktu_lower:
        best_tipe = (1040, "Cuaca Ekstrem")
    elif "gempa" in waktu_lower:
        best_tipe = (1070, "Gempabumi")
    elif "erupsi" in waktu_lower or "gunung api" in waktu_lower:
        best_tipe = (1090, "Erupsi Gunung Api")
    elif "gagal teknologi" in waktu_lower or "kegagalan teknologi" in waktu_lower or "semburan" in waktu_lower:
        best_tipe = (2030, "Gagal Teknologi")
    elif "kebakaran gedung" in waktu_lower or "kebakaran permukiman" in waktu_lower or "kebakaran rumah" in waktu_lower:
        best_tipe = (2020, "Kebakaran Gedung dan Permukiman")
    elif "wabah" in waktu_lower or "epidemi" in waktu_lower:
        best_tipe = (2010, "Epidemi dan Wabah Penyakit")
    elif "konflik sosial" in waktu_lower or "kerusuhan" in waktu_lower:
        best_tipe = (3010, "Konflik Sosial")
    elif "teror" in waktu_lower:
        best_tipe = (3012, "Teror")
    else:
        for t in TIPE_REF:
            if t['label'].lower() in waktu_lower:
                best_tipe = (t['id'], t['label'])
                break
                
    if best_tipe:
        rec['kode_bencana'] = best_tipe[0]
        rec['nama_kejadian'] = best_tipe[1]

    # 2. Parse Lokasi
    lines = [l.strip() for l in lokasi_raw.split('\n') if l.strip()]
    kec_lines = []
    desa_lines = []
    for l in lines:
        if l.lower().startswith('prov.') or l.lower().startswith('provinsi'):
            rec['provinsi'] = l
        elif l.lower().startswith(('kab.', 'kabupaten', 'kota')):
            if not rec['nama_kabupaten']:
                rec['nama_kabupaten'] = l
        elif l.lower().startswith(('kec.', 'kecamatan')):
            kec_lines.append(l)
        elif l.lower().startswith(('ds.', 'desa', 'kel.', 'kelurahan', 'nagari')):
            desa_lines.append(l)
        else:
            m_kab = re.search(r'(Kab\.|Kota|Kabupaten)\s+([A-Za-z\s]+)', l)
            if m_kab and not rec['nama_kabupaten']:
                rec['nama_kabupaten'] = m_kab.group(0)

    rec['kecamatan'] = "\n".join(kec_lines) if kec_lines else ""
    rec['desa'] = "\n".join(desa_lines) if desa_lines else ""
    
    # Pencocokan referensi resmi kabupaten/kota (id_sdi DIBI)
    matched_k = match_kabupaten_kota(rec['nama_kabupaten'], rec.get('provinsi', ''), lokasi_raw)
    if matched_k:
        rec['id_sdi'] = matched_k['id_sdi']
        rec['kab_kota'] = matched_k['id_sdi']
        if not rec['nama_kabupaten']:
            rec['nama_kabupaten'] = matched_k['nama']

    # 3. Parse Dampak
    dampak_lower = dampak_raw.lower()
    
    m_md = re.search(r'(\d+)\s*(?:\([^)]*\))?\s*(?:jiwa\s*)?(?:meninggal(?:\s*dunia)?|md)', dampak_lower)
    if m_md: rec['meninggal'] = int(m_md.group(1))
        
    m_hl = re.search(r'(\d+)\s*(?:\([^)]*\))?\s*(?:jiwa\s*)?(?:hilang|hl)', dampak_lower)
    if m_hl: rec['hilang_'] = int(m_hl.group(1))
        
    m_lb = re.search(r'(\d+)\s*(?:\([^)]*\))?\s*(?:jiwa\s*)?luka berat', dampak_lower)
    if m_lb: rec['luka_berat'] = int(m_lb.group(1))
        
    m_lr = re.search(r'(\d+)\s*(?:\([^)]*\))?\s*(?:jiwa\s*)?luka ringan', dampak_lower)
    if m_lr: rec['luka_ringan'] = int(m_lr.group(1))
        
    rec['luka_sakit_'] = rec['luka_berat'] + rec['luka_ringan']
    
    # Parsing Mengungsi & Menderita/Terdampak dengan Aturan KK vs Jiwa:
    # - Jika ada keterangan Jiwa: jadikan angka Jiwa sebagai acuan.
    # - Jika HANYA keterangan KK: dihitung 1 KK = 5 jiwa (dikalikan 5).
    rec['mengungsi_'] = extract_people_count(dampak_raw, ['mengungsi', 'pengungsi'])
    rec['menderita_'] = extract_people_count(dampak_raw, ['terdampak', 'menderita', 'terkena dampak'])

    # Rumah & Bangunan
    m_rb = re.search(r'(\d+)\s*unit\s*rumah\s*rb', dampak_lower)
    if m_rb: rec['rumah_rusak_berat'] = int(m_rb.group(1))
    m_rr = re.search(r'(\d+)\s*unit\s*rumah\s*rr', dampak_lower)
    if m_rr: rec['rumah_rusak_ringan'] = int(m_rr.group(1))
    m_rs = re.search(r'(\d+)\s*unit\s*rumah\s*rs', dampak_lower)
    if m_rs: rec['rumah_rusak_sedang'] = int(m_rs.group(1))
    m_trdm = re.search(r'(?:±|~)?\s*(\d+)\s*unit\s*rumah\s*(?:terendam|terdampak)', dampak_lower)
    if m_trdm: rec['rumah_trdm'] = int(m_trdm.group(1))

    m_krb = re.search(r'(\d+)\s*unit\s*kantor\s*rb', dampak_lower)
    if m_krb: rec['kantor_rusak_berat'] = int(m_krb.group(1))
    m_krr = re.search(r'(\d+)\s*unit\s*kantor\s*rr', dampak_lower)
    if m_krr: rec['kantor_rusak_ringan'] = int(m_krr.group(1))
    m_jbt = re.search(r'(\d+)\s*unit\s*jembatan\s*(?:putus|rusak|rb)', dampak_lower)
    if m_jbt: rec['jembatan_rusak_berat'] = int(m_jbt.group(1))

    m_lhn = re.search(r'(?:±|~)?\s*([\d.,]+)\s*ha', dampak_lower)
    if m_lhn: rec['lahan_hektar'] = clean_num(m_lhn.group(1))

    # 4. Parse Keterangan dengan parser terstruktur
    parsed_sec = parse_keterangan_sections(ket_raw)
    
    rec['kronologis'] = parsed_sec.get('kronologis') or ""
    rec['upaya_'] = parsed_sec.get('upaya_') or ""
    rec['status_'] = parsed_sec.get('status_') or ""
    rec['kondisi_mutakhir'] = parsed_sec.get('kondisi_mutakhir') or ""
    rec['sumber_daya_manusia'] = parsed_sec.get('sumber_daya_manusia') or ""
    rec['logistik'] = parsed_sec.get('logistik') or ""

    # Deskripsi khusus menampung elemen yang TIDAK ADA tempatnya di kolom tabel DIBI
    # (pohon tumbang, alat berat, akses jalan terputus, pemadaman listrik, kendala)
    # TIDAK menduplikasi kronologis, logistik, atau pihak yang terlibat!
    rec['deskripsi'] = extract_deskripsi_tambahan(dampak_raw, ket_raw, parsed_sections=parsed_sec)

    # 5. Parse Sumber & Link Dokumentasi
    # ATURAN USER: Link dokumentasi diambil dari bagian 'Dokumentasi:' di kolom Keterangan (cells[4]),
    # yang posisinya berada di bawah 'Kondisi Mutakhir:', BUKAN dari kolom Sumber Informasi (cells[5]).
    all_link_items = []
    if len(cells) > 4:
        all_link_items = extract_dokumentasi_from_keterangan(cells[4])
    
    # Fallback jika di cells[4] tidak ditemukan 'Dokumentasi:', tapi ada di cell lain selain cells[5]
    if not all_link_items:
        for c_idx in range(len(cells)):
            if c_idx not in (4, 5):
                items_c = extract_dokumentasi_from_keterangan(cells[c_idx])
                if items_c:
                    all_link_items = items_c
                    break

    unique_all_urls = []
    for it in all_link_items:
        u = it['url']
        if u not in unique_all_urls:
            unique_all_urls.append(u)

    colored_urls = []
    for it in all_link_items:
        if it['is_colored'] and it['url'] not in colored_urls:
            colored_urls.append(it['url'])

    rec['all_doc_links'] = unique_all_urls
    rec['colored_doc_links'] = colored_urls

    if status_tipe == 'BARU':
        # ATURAN USER: Jika input baru, masukkan SEMUA link yang ada (misal ada 3 link ya dimasukkan semuanya)
        if unique_all_urls:
            rec['link_dokumentasi'] = " | ".join(unique_all_urls)
        else:
            rec['link_dokumentasi'] = None
    else:
        # ATURAN USER: Jika update, ambil link yang TERBARU atau yang TULISANNYA PALING BEDA
        if colored_urls:
            # Prioritas 1: Link yang tulisannya paling beda (ada warna khusus pembaruan)
            rec['link_dokumentasi'] = " | ".join(colored_urls)
        elif unique_all_urls:
            # Prioritas 2: Link yang paling baru (link di paragraf paling akhir yang ditambahkan)
            max_p_idx = max(it.get('p_idx', 0) for it in all_link_items)
            latest_p_urls = [it['url'] for it in all_link_items if it.get('p_idx') == max_p_idx]
            if latest_p_urls:
                seen = set()
                latest_p_urls_clean = [x for x in latest_p_urls if not (x in seen or seen.add(x))]
                rec['link_dokumentasi'] = " | ".join(latest_p_urls_clean)
            else:
                rec['link_dokumentasi'] = unique_all_urls[-1]
        else:
            rec['link_dokumentasi'] = None
    
    m_sumber = re.split(r'Dokumentasi\s*Informasi|Dinput\s*oleh|Simampu', sumber_raw, flags=re.IGNORECASE)
    if m_sumber:
        rec['sumber'] = m_sumber[0].strip()

    # Ambang batas bencana (Peraturan BNPB No. 7 Tahun 2023)
    is_bcn, reason_bcn = calculate_is_bencana_threshold(rec)
    rec['is_bencana'] = is_bcn
    rec['alasan_ambang_batas'] = reason_bcn

    rec['updated_fields'] = detect_updated_fields_from_logbook(colored_updates, colored_urls, parsed_sec, rec)
    rec['pilih'] = True

    return rec


def detect_updated_fields_from_logbook(colored_updates, colored_urls, parsed_sec, rec):
    """Memetakan teks perubahan berwarna pada logbook ke daftar kolom database DIBI yang ter-update."""
    fields = []
    if rec.get('status_tipe') != 'UPDATE':
        return fields

    def add_field(col):
        if col not in fields:
            fields.append(col)

    lok_texts = colored_updates.get("Lokasi", [])
    if lok_texts:
        lok_join = " ".join(lok_texts).lower()
        if any(k in lok_join for k in ['kec.', 'kecamatan']):
            add_field('kecamatan')
        if any(k in lok_join for k in ['ds.', 'desa', 'kel.', 'kelurahan', 'nagari']):
            add_field('desa')
        if any(k in lok_join for k in ['kab.', 'kota', 'kabupaten']):
            add_field('nama_kabupaten')
        if not any(c in fields for c in ['kecamatan', 'desa', 'nama_kabupaten']):
            add_field('desa')
            add_field('kecamatan')

    dmp_texts = colored_updates.get("Dampak", [])
    if dmp_texts:
        dmp_join = " ".join(dmp_texts).lower()
        if re.search(r'\b(meninggal|md)\b', dmp_join):
            add_field('meninggal')
        if re.search(r'\bhilang\b', dmp_join):
            add_field('hilang_')
        if 'luka' in dmp_join:
            add_field('luka_sakit_')
        if 'mengungsi' in dmp_join or 'pengungsi' in dmp_join:
            add_field('mengungsi_')
        if any(k in dmp_join for k in ['menderita', 'terdampak', 'jiwa', 'kk']):
            add_field('menderita_')
        if re.search(r'\b(rb|rusak berat)\b', dmp_join):
            add_field('rumah_rusak_berat')
        if re.search(r'\b(rs|rusak sedang)\b', dmp_join):
            add_field('rumah_rusak_sedang')
        if re.search(r'\b(rr|rusak ringan)\b', dmp_join):
            add_field('rumah_rusak_ringan')
        if 'terendam' in dmp_join:
            add_field('rumah_trdm')
        if re.search(r'\bha\b|hektar|terbakar|lahan', dmp_join):
            add_field('lahan_hektar')

    ket_texts = colored_updates.get("Keterangan", [])
    if ket_texts:
        sec_map = [
            ('kondisi_mutakhir', parsed_sec.get('kondisi_mutakhir') or ''),
            ('upaya_', parsed_sec.get('upaya_') or ''),
            ('status_', parsed_sec.get('status_') or ''),
            ('kronologis', parsed_sec.get('kronologis') or ''),
            ('sumber_daya_manusia', parsed_sec.get('sumber_daya_manusia') or ''),
            ('logistik', parsed_sec.get('logistik') or ''),
            ('deskripsi', rec.get('deskripsi') or ''),
        ]
        for kt in ket_texts:
            kt_clean = kt.strip()
            if len(kt_clean) < 6:
                continue
            kt_low = kt_clean.lower()
            matched_sec = False
            for col_name, sec_val in sec_map:
                if sec_val and kt_low in sec_val.lower():
                    add_field(col_name)
                    matched_sec = True
            if not matched_sec:
                if any(k in kt_low for k in ['padam', 'surut', 'terkendali', 'kondisi mutakhir', 'saat ini']):
                    add_field('kondisi_mutakhir')
                elif any(k in kt_low for k in ['tangki', 'liter', 'pemadaman', 'distribusi', 'evakuasi', 'bpbd', 'penanganan']):
                    add_field('upaya_')
                elif any(k in kt_low for k in ['tanggap darurat', 'siaga darurat', 'transisi']):
                    add_field('status_')

    if colored_urls:
        add_field('link_dokumentasi')

    return fields

def parse_docx_file(file_obj, default_operator=""):
    doc = docx.Document(file_obj)
    if not doc.tables:
        return []
    
    # Ekstraksi tanggal dokumen logbook (dari nama file atau header paragraf)
    doc_date = None
    fname = getattr(file_obj, 'name', '') if hasattr(file_obj, 'name') else str(file_obj)
    m_fn = re.search(r'(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})', fname)
    if m_fn:
        mo = int(MONTH_MAP.get(m_fn.group(2).lower(), '0'))
        if mo > 0:
            doc_date = datetime(int(m_fn.group(3)), mo, int(m_fn.group(1))).date()
    
    if not doc_date:
        for p in doc.paragraphs[:15]:
            m_p = re.search(r'(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})', p.text)
            if m_p:
                mo = int(MONTH_MAP.get(m_p.group(2).lower(), '0'))
                if mo > 0:
                    doc_date = datetime(int(m_p.group(3)), mo, int(m_p.group(1))).date()
                    break

    # Cari tabel logbook utama yang memuat baris data kejadian bencana
    target_table = None
    max_valid_rows = -1
    for tbl in doc.tables:
        valid_rows = 0
        for r in tbl.rows:
            if len(r.cells) >= 6:
                no_clean = r.cells[0].text.strip().rstrip('.')
                if no_clean.isdigit() and not is_cell_red(r.cells[0]) and not is_activity_or_omc(r.cells) and not is_blank_or_template(r.cells):
                    valid_rows += 1
        if valid_rows > max_valid_rows:
            max_valid_rows = valid_rows
            target_table = tbl

    table = target_table if target_table is not None else doc.tables[0]
    records = []
    for r_idx in range(len(table.rows)):
        cells = table.rows[r_idx].cells
        if len(cells) < 6:
            continue
        no_clean = cells[0].text.strip().rstrip('.')
        if not no_clean.isdigit():
            continue
            
        # Sesuai aturan logbook BNPB: Kejadian yang dihitung/diproses HANYA baris bernomor HITAM
        # Baris bernomor MERAH (FF0000) adalah arsip shift/hari sebelumnya dan tidak boleh dihitung
        if is_cell_red(cells[0]):
            continue
            
        # Abaikan baris OMC (Operasi Modifikasi Cuaca) atau giat non-kejadian bencana
        if is_activity_or_omc(cells):
            continue
            
        # Abaikan baris template draft kosong di bagian bawah dokumen
        if is_blank_or_template(cells):
            continue
            
        rec = parse_record_cells(cells, default_operator, doc_date=doc_date)
        rec = enrich_record_with_dibi_schema(rec, default_operator)
        records.append(rec)
    return records

def generate_sql_statements(records, target_table="pdsi_staging.dibi2024", mode="all"):
    # Only include records selected by user (pilih == True)
    filtered_recs = [r for r in records if r.get('pilih', True)]
    if mode == "insert_only":
        filtered_recs = [r for r in filtered_recs if r.get("status_tipe") == "BARU"]
    elif mode == "update_only":
        filtered_recs = [r for r in filtered_recs if r.get("status_tipe") == "UPDATE"]

    if not filtered_recs:
        return f"-- Tidak ada transaksi terpilih untuk mode: {mode}.\n"

    lines = []
    lines.append(f"-- ==========================================================================")
    lines.append(f"-- HASIL GENERATE SQL DIBI LOGBOOK BNPB")
    lines.append(f"-- Target Tabel : {target_table}")
    lines.append(f"-- Mode Ekspor  : {mode.upper()}")
    lines.append(f"-- Waktu Ekspor : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    lines.append(f"-- Total Baris  : {len(filtered_recs)} kejadian")
    lines.append(f"-- ==========================================================================\n")
    lines.append("BEGIN;\n")

    for rec in filtered_recs:
        is_upd = (str(rec.get("status_tipe", "")).upper() == "UPDATE")
        if not is_upd and rec.get('db_exists'):
            rec_id = str(uuid.uuid4())
            rec['id'] = rec_id
        else:
            rec_id = rec.get("id") or str(uuid.uuid4())
        dt_val = f"'{rec['dt']}'" if rec.get('dt') else "NULL"
        created_by_val = clean_sql_str(rec.get('created_by'))
        modified_by_val = clean_sql_str(rec.get('modified_by'))

        if is_upd:
            where_clause = []
            # Crucial: If record already exists in DB, target exact existing primary key UUID!
            if rec.get('existing_db_id') or rec.get('db_exists'):
                where_clause.append(f"id = '{rec_id}'")
            else:
                if rec.get('id_sdi'):
                    where_clause.append(f"(id_sdi = '{rec['id_sdi']}' OR kab_kota = '{rec['id_sdi']}')")
                elif rec.get('nama_kabupaten'):
                    escaped_kab = str(rec['nama_kabupaten']).replace("'", "''")
                    where_clause.append(f"kab_kota ILIKE '%{escaped_kab}%'")
                    
                if rec.get('kode_bencana'):
                    where_clause.append(f"kode_bencana = {rec['kode_bencana']}")
                    
                if rec.get('dt'):
                    where_clause.append(f"dt::date = '{rec['dt'].split(' ')[0]}'")
                    
                if not where_clause:
                    where_clause.append(f"id = '{rec_id}'")

            sql = f"""-- [UPDATE Kejadian #{rec.get('no', '')}] {rec.get('nama_kejadian', '')} - {rec.get('nama_kabupaten', '')} (ID Database: {rec_id})
UPDATE {target_table}
SET
    meninggal = {rec.get('meninggal', 0)},
    hilang_ = {rec.get('hilang_', 0)},
    luka_sakit_ = {rec.get('luka_sakit_', 0)},
    mengungsi_ = {rec.get('mengungsi_', 0)},
    menderita_ = {rec.get('menderita_', 0)},
    rumah_rusak_berat = {rec.get('rumah_rusak_berat', 0)},
    rumah_rusak_sedang = {rec.get('rumah_rusak_sedang', 0)},
    rumah_rusak_ringan = {rec.get('rumah_rusak_ringan', 0)},
    rumah_trdm = {rec.get('rumah_trdm', 0)},
    kantor_rusak_berat = {rec.get('kantor_rusak_berat', 0)},
    kantor_rusak_ringan = {rec.get('kantor_rusak_ringan', 0)},
    jembatan_rusak_berat = {rec.get('jembatan_rusak_berat', 0)},
    lahan_hektar = {rec.get('lahan_hektar', 0.0)},
    kronologis = {clean_sql_str(rec.get('kronologis'))},
    deskripsi = {clean_sql_str(rec.get('deskripsi'))},
    upaya_ = {clean_sql_str(rec.get('upaya_'))},
    status_ = {clean_sql_str(rec.get('status_'))},
    kondisi_mutakhir = {clean_sql_str(rec.get('kondisi_mutakhir'))},
    sumber_daya_manusia = {clean_sql_str(rec.get('sumber_daya_manusia'))},
    logistik = {clean_sql_str(rec.get('logistik'))},
    sumber = {clean_sql_str(rec.get('sumber'))},
    link_dokumentasi = {clean_sql_str(rec.get('link_dokumentasi'))},
    is_bencana = {'TRUE' if rec.get('is_bencana') else 'FALSE'},
    modified_by = {modified_by_val},
    modified_at = NOW()
WHERE {' AND '.join(where_clause)};
"""
        else:
            if DIBI_ALL_COLUMNS:
                col_map = {c['name']: c['type'] for c in DIBI_COLUMNS_META}
                target_cols = [c for c in DIBI_ALL_COLUMNS if c != 'index']
                col_names_str = ',\n    '.join(f'"{c}"' for c in target_cols)
                val_strs = []
                for c in target_cols:
                    if c in ['created_at', 'modified_at']:
                        val_strs.append("NOW()")
                    else:
                        val_strs.append(clean_sql_val(rec.get(c), col_map.get(c, 'text')))
                vals_str = ',\n    '.join(val_strs)
                sql = f"""-- [INPUT BARU Kejadian #{rec.get('no', '')}] {rec.get('nama_kejadian', '')} - {rec.get('nama_kabupaten', '')} (Diinput logbook oleh: {rec.get('dinput_oleh_logbook', '-')})
INSERT INTO {target_table} (
    {col_names_str}
) VALUES (
    {vals_str}
);
"""
            else:
                sql = f"""-- [INPUT BARU Kejadian #{rec.get('no', '')}] {rec.get('nama_kejadian', '')} - {rec.get('nama_kabupaten', '')} (Diinput logbook oleh: {rec.get('dinput_oleh_logbook', '-')})
INSERT INTO {target_table} (
    id, kode_bencana, nama_kejadian, dt, jam, kab_kota, id_sdi,
    kecamatan, desa, kronologis, deskripsi, upaya_, status_, kondisi_mutakhir,
    sumber_daya_manusia, logistik, sumber, link_dokumentasi,
    meninggal, hilang_, luka_sakit_, mengungsi_, menderita_,
    rumah_rusak_berat, rumah_rusak_sedang, rumah_rusak_ringan, rumah_trdm,
    kantor_rusak_berat, kantor_rusak_ringan, jembatan_rusak_berat, lahan_hektar,
    jumlah_kejadian, jumlah_kejadian_prov, jumlah_bencana_kab, jml_bencana, jml_bcn_prov, jml_bcn_kabkot,
    is_bencana, is_duplicate, is_locked, desa_checked, desa_diinput, only_lvl_kecamatan, is_klasifikasi_khusus,
    created_by, modified_by, created_at, modified_at
) VALUES (
    '{rec_id}', {rec.get('kode_bencana', 1010)}, {clean_sql_str(rec.get('nama_kejadian'))}, {dt_val}, {clean_sql_str(rec.get('jam'))}, {clean_sql_str(rec.get('kab_kota'))}, {clean_sql_str(rec.get('id_sdi'))},
    {clean_sql_str(rec.get('kecamatan'))}, {clean_sql_str(rec.get('desa'))}, {clean_sql_str(rec.get('kronologis'))}, {clean_sql_str(rec.get('deskripsi'))}, {clean_sql_str(rec.get('upaya_'))}, {clean_sql_str(rec.get('status_'))}, {clean_sql_str(rec.get('kondisi_mutakhir'))},
    {clean_sql_str(rec.get('sumber_daya_manusia'))}, {clean_sql_str(rec.get('logistik'))}, {clean_sql_str(rec.get('sumber'))}, {clean_sql_str(rec.get('link_dokumentasi'))},
    {rec.get('meninggal', 0)}, {rec.get('hilang_', 0)}, {rec.get('luka_sakit_', 0)}, {rec.get('mengungsi_', 0)}, {rec.get('menderita_', 0)},
    {rec.get('rumah_rusak_berat', 0)}, {rec.get('rumah_rusak_sedang', 0)}, {rec.get('rumah_rusak_ringan', 0)}, {rec.get('rumah_trdm', 0)},
    {rec.get('kantor_rusak_berat', 0)}, {rec.get('kantor_rusak_ringan', 0)}, {rec.get('jembatan_rusak_berat', 0)}, {rec.get('lahan_hektar', 0.0)},
    1.0, 1.0, 1.0, 0.0, 0.0, 0.0,
    {'TRUE' if rec.get('is_bencana') else 'FALSE'}, FALSE, FALSE, FALSE, FALSE, FALSE, FALSE,
    {created_by_val}, {modified_by_val}, NOW(), NOW()
);
"""
        lines.append(sql)

    lines.append("COMMIT;")
    return "\n".join(lines)
