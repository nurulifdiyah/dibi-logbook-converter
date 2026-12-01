import os
import re
import json
import uuid
import docx
import pandas as pd
from datetime import datetime
from parser import KAB_REF, TIPE_REF, extract_colored_text_from_cell

try:
    from google import genai
    from google.genai import types
    HAS_GENAI = True
except ImportError:
    HAS_GENAI = False

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))

def extract_raw_rows_from_docx(file_or_path):
    """
    Extract raw rows from the main logbook table in a Word (.docx) document.
    """
    if hasattr(file_or_path, 'tables'):
        doc = file_or_path
    else:
        doc = docx.Document(file_or_path)
    main_table = None

    for t in doc.tables:
        if len(t.columns) >= 5:
            main_table = t
            break

    if not main_table:
        return [], {}

    raw_rows = []
    raw_cells_map = {}
    # Identify header row vs data rows
    for r_idx, row in enumerate(main_table.rows):
        cells = row.cells
        if len(cells) < 5:
            continue

        raw_no = cells[0].text.strip()
        # Skip header or empty rows
        if not raw_no or not re.search(r'\d+', raw_no):
            continue

        waktu_raw = cells[1].text.strip()
        lokasi_raw = cells[2].text.strip()
        dampak_raw = cells[3].text.strip()
        ket_raw = cells[4].text.strip()
        sumber_raw = cells[5].text.strip() if len(cells) > 5 else ""

        # Skip empty draft templates
        is_template = bool(re.search(r'^\s*,\s*[A-Za-z]+\s*\d{4}', waktu_raw)) or not any(
            w in waktu_raw.lower() for w in [
                'karhutla', 'kebakaran', 'banjir', 'longsor', 'angin', 
                'gempa', 'kekeringan', 'cuaca', 'gelombang', 'abrasi', 
                'tsunami', 'letusan', 'erupsi', 'tanah', 'hujan'
            ]
        )
        if is_template:
            continue

        # Extract colored text (highlight changes in logbook)
        colored_updates = {}
        for c_idx, c_name in enumerate(["Waktu", "Lokasi", "Dampak", "Keterangan", "Sumber"]):
            if c_idx + 1 < len(cells):
                c_pieces = extract_colored_text_from_cell(cells[c_idx + 1])
                if c_pieces:
                    colored_updates[c_name] = c_pieces

        raw_rows.append({
            "no": raw_no,
            "waktu_raw": waktu_raw,
            "lokasi_raw": lokasi_raw,
            "dampak_raw": dampak_raw,
            "keterangan_raw": ket_raw,
            "sumber_raw": sumber_raw,
            "colored_updates": colored_updates
        })
        raw_cells_map[raw_no] = cells

    return raw_rows, raw_cells_map

def map_kabupaten_ref(nama_kab):
    """
    Map kabupaten/kota name to ID SDI & kode_kab_kota from reference.
    """
    if not nama_kab:
        return "", ""
    clean_kab = re.sub(r'^(Kab\.|Kota|Kabupaten)\s*', '', nama_kab, flags=re.IGNORECASE).strip().lower()
    for k in KAB_REF:
        ref_name = k.get('nama', '').lower()
        if clean_kab in ref_name or ref_name in clean_kab:
            return k.get('id_sdi', ''), k.get('kode', '')
    return "", ""

AI_SYSTEM_INSTRUCTION = """
Anda adalah AI Spesialis Data Bencana Pusdatin BNPB untuk sistem DIBI (Data Informasi Bencana Indonesia).
Tugas Anda adalah membaca data mentah logbook harian bencana BNPB dan mengekstraknya menjadi JSON terstruktur presisi tinggi untuk target tabel PostGIS `pdsi_staging.dibi2024`.

Untuk setiap baris kejadian bencana, Anda HARUS mengekstrak atribut berikut:
- no: string nomor kejadian
- status_tipe: "BARU" atau "UPDATE" (Bila terdapat kata "Update", revisi tanggal/waktu, atau ada teks update berwarna, beri "UPDATE". Jika kejadian baru, beri "BARU")
- update_note: string catatan waktu update jika ada (contoh: "Update Selasa, 22 September 2026 Pukul 15.49 WIB")
- nama_kejadian: jenis bencana (Banjir, Banjir Bandang, Banjir Rob, Banjir dan Tanah Longsor, Tanah Longsor, Cuaca Ekstrem, Kebakaran Hutan dan Lahan, Kekeringan, Gempabumi, Erupsi Gunung Api, Abrasi)
- kode_bencana: integer kode BNPB (1010: Banjir, 1011: Banjir Rob, 1012: Banjir Bandang, 1013: Banjir dan Tanah Longsor, 1020: Tanah Longsor, 1040: Cuaca Ekstrem, 1050: Kekeringan, 1060: Karhutla, 1070: Gempabumi, 1090: Erupsi Gunung Api)
- dt: string tanggal kejadian format "YYYY-MM-DD HH:MM:SS" (jika jam tidak spesifik, gunakan "YYYY-MM-DD 00:00:00")
- jam: string jam kejadian (contoh: "20.00 WIB" atau "14:30 WITA")
- provinsi: string nama provinsi (contoh: "Prov. Sumatera Barat")
- nama_kabupaten: string nama kabupaten/kota (contoh: "Kab. Solok" atau "Kota Padang")
- kecamatan: string daftar kecamatan
- desa: string daftar desa / nagari / kelurahan
- meninggal: integer jumlah korban meninggal dunia (MD)
- hilang_: integer jumlah korban hilang (HL)
- luka_sakit_: integer total korban luka
- luka_berat: integer korban luka berat (LB)
- luka_ringan: integer korban luka ringan (LR)
- mengungsi_: integer jumlah pengungsi
- menderita_: integer jumlah korban menderita/terdampak
- rumah_rusak_berat: integer jumlah rumah rusak berat (RB)
- rumah_rusak_sedang: integer jumlah rumah rusak sedang (RS)
- rumah_rusak_ringan: integer jumlah rumah rusak ringan (RR)
- rumah_trdm: integer jumlah rumah terendam
- kronologis: string ringkasan kronologi dan penyebab bencana
- upaya_: string tindakan/upaya penanganan dari BPBD atau instansi terkait
- sumber: string instansi atau narahubung pelapor
- dinput_oleh_logbook: string nama petugas pembuat/penginput logbook di dokumen (contoh: "Ari", "Danis", "Hendri", dll.)

Format respon HARUS berupa JSON Array berisi object-object di atas.
"""

def parse_batch_with_ai(client, batch_rows, model="gemini-2.5-flash", default_operator=""):
    """
    Send a batch of raw rows to Gemini AI for extraction.
    """
    prompt = f"""
Berikut adalah kumpulan data mentah logbook harian bencana BNPB yang perlu diekstrak:

{json.dumps(batch_rows, ensure_ascii=False, indent=2)}

Ekstrak setiap baris menjadi format JSON Array terstruktur sesuai petunjuk sistem.
"""
    response = client.models.generate_content(
        model=model,
        contents=prompt,
        config=types.GenerateContentConfig(
            system_instruction=AI_SYSTEM_INSTRUCTION,
            response_mime_type="application/json"
        )
    )

    content_text = response.text.strip()
    parsed_json = json.loads(content_text)
    if isinstance(parsed_json, dict) and "data" in parsed_json:
        parsed_json = parsed_json["data"]
    elif isinstance(parsed_json, dict) and "records" in parsed_json:
        parsed_json = parsed_json["records"]
    elif not isinstance(parsed_json, list):
        parsed_json = [parsed_json]

    # Post-process records
    records = []
    for item in parsed_json:
        rec = dict(item)
        rec["id"] = str(uuid.uuid4())
        rec["is_update"] = (rec.get("status_tipe") == "UPDATE")

        # Map SDI code and reference
        id_sdi, kode_kab = map_kabupaten_ref(rec.get("nama_kabupaten", ""))
        rec["id_sdi"] = id_sdi
        rec["kab_kota"] = id_sdi
        rec["kode_kab_kota"] = kode_kab

        # Operator resolution
        inputter = rec.get("dinput_oleh_logbook", "").strip()
        rec["created_by"] = inputter if inputter else (default_operator or "operator")
        rec["modified_by"] = default_operator if default_operator else rec["created_by"]

        records.append(rec)

    return records

def parse_docx_with_ai(file_or_path, api_key: str, model="gemini-2.5-flash", default_operator="", batch_size=5, progress_callback=None):
    """
    Full pipeline: Parse logbook Word document using Google Gemini AI.
    """
    if not HAS_GENAI:
        raise ImportError("Library 'google-genai' belum terpasang. Jalankan 'pip install google-genai'.")
    if not api_key:
        raise ValueError("API Key Google Gemini belum diisi. Silakan masukkan API Key Anda.")

    client = genai.Client(api_key=api_key)
    raw_rows, raw_cells_map = extract_raw_rows_from_docx(file_or_path)

    if not raw_rows:
        return []

    from parser import parse_record_cells

    all_records = []
    total_rows = len(raw_rows)

    # Process in batches
    for i in range(0, total_rows, batch_size):
        batch = raw_rows[i:i + batch_size]
        if progress_callback:
            progress_callback(min(i + len(batch), total_rows), total_rows)

        batch_recs = parse_batch_with_ai(client, batch, model=model, default_operator=default_operator)
        
        # Jaminan tidak ada baris yang hilang/terlewat oleh AI
        returned_nos = {str(r.get('no', '')).strip() for r in batch_recs}
        for item in batch:
            b_no = str(item.get('no', '')).strip()
            if b_no and b_no not in returned_nos and b_no in raw_cells_map:
                fallback_rec = parse_record_cells(raw_cells_map[b_no], default_operator=default_operator)
                batch_recs.append(fallback_rec)

        all_records.extend(batch_recs)

    # Urutkan berdasarkan urutan nomor asli di logbook
    try:
        all_records.sort(key=lambda x: int(re.search(r'\d+', str(x.get('no', '0'))).group() if re.search(r'\d+', str(x.get('no', '0'))) else 0))
    except Exception:
        pass

    return all_records
