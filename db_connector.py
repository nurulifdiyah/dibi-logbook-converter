import os
import json
import uuid
import re
from difflib import SequenceMatcher
from datetime import datetime
import pandas as pd
import psycopg2
from sqlalchemy import create_engine

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))

MONTH_MAP = {
    'januari': 1, 'februari': 2, 'maret': 3, 'april': 4, 'mei': 5, 'juni': 6,
    'juli': 7, 'agustus': 8, 'september': 9, 'oktober': 10, 'november': 11, 'desember': 12,
    'jan': 1, 'feb': 2, 'mar': 3, 'apr': 4, 'jun': 6, 'jul': 7, 'agu': 8, 'agt': 8, 'sep': 9, 'okt': 10, 'nov': 11, 'des': 12
}

def parse_indo_date(text):
    if not text:
        return None
    m_iso = re.search(r'(\d{4})-(\d{2})-(\d{2})', str(text))
    if m_iso:
        try:
            return datetime(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))).date()
        except Exception:
            pass
    m_txt = re.search(r'(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})', str(text))
    if m_txt:
        d = int(m_txt.group(1))
        m_str = m_txt.group(2).lower()
        y = int(m_txt.group(3))
        m = MONTH_MAP.get(m_str)
        if m:
            try:
                return datetime(y, m, d).date()
            except Exception:
                pass
    return None

# Load available schema columns if exists
SCHEMA_COLS = []
schema_path = os.path.join(CURRENT_DIR, "dibi_schema_sample.json")
if os.path.exists(schema_path):
    try:
        with open(schema_path, "r", encoding="utf-8", errors="ignore") as f:
            schema_data = json.load(f)
            SCHEMA_COLS = [c['name'] for c in schema_data['dibi2024']['columns']]
    except Exception:
        pass

def _norm_area_text(val):
    """Normalisasi nama kecamatan/desa untuk pencocokan anti-duplikat."""
    txt = str(val or '').lower()
    txt = re.sub(r'\b(kec\.?|kecamatan|kel\.?|kelurahan|desa|ds\.?|kampung|kp\.?)\b', ' ', txt)
    txt = re.sub(r'[^a-z0-9\s]+', ' ', txt)
    return re.sub(r'\s+', ' ', txt).strip()

def _extract_hhmm(dt_val, jam_val=None):
    """Ambil jam:menit (HH:MM) dari field jam atau dt."""
    for src in (jam_val, dt_val):
        m = re.search(r'(\d{1,2})[:.](\d{2})', str(src or ''))
        if m:
            hh, mm = int(m.group(1)), int(m.group(2))
            if 0 <= hh <= 23 and 0 <= mm <= 59:
                return f"{hh:02d}:{mm:02d}"
    return ""

def _impact_signature(rec_or_vals):
    """Tanda tangan angka dampak kejadian untuk verifikasi kemiripan."""
    if isinstance(rec_or_vals, dict):
        return (
            int(rec_or_vals.get('meninggal', 0) or 0),
            int(rec_or_vals.get('hilang_', 0) or 0),
            int(rec_or_vals.get('luka_sakit_', 0) or 0),
            int(rec_or_vals.get('mengungsi_', 0) or 0),
            int(rec_or_vals.get('menderita_', 0) or 0),
            int(rec_or_vals.get('rumah_rusak_berat', 0) or 0),
            int(rec_or_vals.get('rumah_rusak_sedang', 0) or 0),
            int(rec_or_vals.get('rumah_rusak_ringan', 0) or 0),
            int(rec_or_vals.get('rumah_trdm', 0) or 0),
            round(float(rec_or_vals.get('lahan_hektar', 0.0) or 0.0), 2),
        )
    return tuple(
        round(float(v or 0), 2) if idx == 9 else int(v or 0)
        for idx, v in enumerate(rec_or_vals)
    )

def _find_existing_duplicate_for_insert(cur, schema, table, rec):
    """
    Cek ke tabel target apakah kejadian BARU sudah tercatat di DB
    berdasarkan wilayah (id_sdi/kab_kota, termasuk format tanpa titik),
    jenis bencana (atau kode serumpun), tanggal (+-1 hari), jam, kecamatan/desa,
    dampak, dan kemiripan kronologis agar tidak terjadi double input.
    Mengembalikan tuple (existing_id, created_by) jika duplikat ditemukan, else None.
    """
    dt_str = rec.get('dt')
    dt_date = dt_str.split(' ')[0] if dt_str else None
    kode_bencana = rec.get('kode_bencana')
    id_sdi = str(rec.get('id_sdi') or '').strip()
    id_sdi_nodot = id_sdi.replace('.', '') if id_sdi else ''
    kab = (rec.get('nama_kabupaten') or '').strip()
    kab_clean = re.sub(r'^(Kab\.|Kota|Kabupaten)\s*', '', kab, flags=re.IGNORECASE).strip()

    if not dt_date or not kode_bencana or (not id_sdi and not kab_clean):
        return None

    if id_sdi:
        if kab_clean:
            cur.execute(f"""
                SELECT id, dt, jam, kecamatan, desa, kronologis,
                       meninggal, hilang_, luka_sakit_, mengungsi_, menderita_,
                       rumah_rusak_berat, rumah_rusak_sedang, rumah_rusak_ringan, rumah_trdm,
                       lahan_hektar, created_by, kode_bencana
                FROM {schema}.{table}
                WHERE (id_sdi IN (%s, %s) OR kab_kota IN (%s, %s) OR kab_kota ILIKE %s)
                  AND dt::date BETWEEN (%s::date - INTERVAL '1 day') AND (%s::date + INTERVAL '1 day');
            """, (id_sdi, id_sdi_nodot, id_sdi, id_sdi_nodot, f"%{kab_clean}%", dt_date, dt_date))
        else:
            cur.execute(f"""
                SELECT id, dt, jam, kecamatan, desa, kronologis,
                       meninggal, hilang_, luka_sakit_, mengungsi_, menderita_,
                       rumah_rusak_berat, rumah_rusak_sedang, rumah_rusak_ringan, rumah_trdm,
                       lahan_hektar, created_by, kode_bencana
                FROM {schema}.{table}
                WHERE (id_sdi IN (%s, %s) OR kab_kota IN (%s, %s))
                  AND dt::date BETWEEN (%s::date - INTERVAL '1 day') AND (%s::date + INTERVAL '1 day');
            """, (id_sdi, id_sdi_nodot, id_sdi, id_sdi_nodot, dt_date, dt_date))
    else:
        cur.execute(f"""
            SELECT id, dt, jam, kecamatan, desa, kronologis,
                   meninggal, hilang_, luka_sakit_, mengungsi_, menderita_,
                   rumah_rusak_berat, rumah_rusak_sedang, rumah_rusak_ringan, rumah_trdm,
                   lahan_hektar, created_by, kode_bencana
            FROM {schema}.{table}
            WHERE kab_kota ILIKE %s
              AND dt::date BETWEEN (%s::date - INTERVAL '1 day') AND (%s::date + INTERVAL '1 day');
        """, (f"%{kab_clean}%", dt_date, dt_date))

    rows = cur.fetchall()
    if not rows:
        return None

    rec_kec = _norm_area_text(rec.get('kecamatan'))
    rec_desa = _norm_area_text(rec.get('desa'))
    rec_hhmm = _extract_hhmm(rec.get('dt'), rec.get('jam'))
    rec_kron = re.sub(r'\s+', ' ', str(rec.get('kronologis') or '').lower()).strip()[:400]
    rec_imp = _impact_signature(rec)
    kec_tokens_a = set(rec_kec.split())
    rec_code_int = int(kode_bencana or 0)

    for row in rows:
        db_kec = _norm_area_text(row[3])
        db_desa = _norm_area_text(row[4])
        db_hhmm = _extract_hhmm(row[1], row[2])
        db_kron = re.sub(r'\s+', ' ', str(row[5] or '').lower()).strip()[:400]
        db_imp = _impact_signature(row[6:16])
        db_code_int = int(row[17] or 0) if len(row) > 17 else rec_code_int
        same_code = (db_code_int == rec_code_int)
        same_family = same_code or (str(db_code_int)[:3] == str(rec_code_int)[:3])
        same_day = (str(row[1] or '')[:10] == dt_date)

        kron_sim = SequenceMatcher(None, rec_kron, db_kron).ratio() if (rec_kron and db_kron) else 0.0
        imp_same = (rec_imp == db_imp)
        time_same = bool(rec_hhmm and db_hhmm and rec_hhmm == db_hhmm)

        kec_tokens_b = set(db_kec.split())
        kec_match = bool(rec_kec and db_kec and (rec_kec == db_kec or rec_kec in db_kec or db_kec in rec_kec or (kec_tokens_a & kec_tokens_b)))
        desa_match = bool(rec_desa and db_desa and (rec_desa == db_desa or rec_desa in db_desa or db_desa in rec_desa))
        kec_conflict = bool(rec_kec and db_kec and not kec_match)

        if same_code and same_day:
            is_dup = (
                kron_sim >= 0.85
                or ((kec_match or desa_match) and (time_same or kron_sim >= 0.65 or imp_same))
                or (not kec_conflict and time_same and (imp_same or kron_sim >= 0.60))
                or (not rec_kec and not db_kec and imp_same and (not rec_hhmm or not db_hhmm or time_same))
            )
        else:
            # Toleransi +-1 hari atau kode bencana serumpun (misal 1010 vs 1013) dengan syarat kemiripan ketat
            is_dup = (
                kron_sim >= 0.78
                or (same_family and (kec_match or desa_match) and (imp_same or time_same or kron_sim >= 0.60))
            )

        if is_dup:
            return str(row[0]), row[16]

    return None

def test_connection(host="10.224.18.134", port=5432, dbname="dibi", user="", password="", timeout=5):
    """
    Test basic connectivity to PostgreSQL/PostGIS database.
    """
    try:
        conn = psycopg2.connect(
            host=host,
            port=port,
            dbname=dbname,
            user=user,
            password=password,
            connect_timeout=timeout
        )
        conn.close()
        return True, f"Berhasil terhubung ke database '{dbname}' di {host}:{port}."
    except Exception as e:
        return False, f"Gagal terhubung ke database: {str(e)}"

def check_and_match_database(records, host="10.224.18.134", port=5432, dbname="dibi", user="", password="", schema="pdsi_staging", table="dibi2024", current_operator=""):
    """
    SISTEM VALIDASI DUA ACUAN (LOGBOOK HINT + DATABASE MATCHING):
    1. ACUAN 1 (DOKUMEN LOGBOOK):
       - Jika tidak ada kata 'Update', 'Pemutakhiran', atau teks berwarna pembaruan di kolom inti,
         maka status mutlak adalah BARU (INSERT).
    2. ACUAN 2 (PENCOCOKAN & VERIFIKASI DATABASE):
       - Khusus untuk kejadian yang berstatus UPDATE dari Acuan 1, disisihkan dan dicek ke database:
         a. Jika data riwayat DITEMUKAN di database (db_row is not None):
            -> Tetap UPDATE. Gunakan UUID asli DB, lakukan diff, tambahkan link dokumentasi baru.
         b. Jika data riwayat TIDAK DITEMUKAN di database (db_row is None):
            -> Seringkali Pusdalops salah catat (ditulis update padahal baru), atau input awal & update
               hanya berjarak 1 hari dan belum sempat masuk ke database staging.
            -> Otomatis DIALIHKAN menjadi BARU (INSERT) dengan UUID baru agar data bencana tidak hilang!
    """
    if not records:
        return records

    try:
        conn = psycopg2.connect(
            host=host,
            port=port,
            dbname=dbname,
            user=user,
            password=password,
            connect_timeout=5
        )
        cur = conn.cursor()

        for rec in records:
            # LANGKAH 1: Keterangan awal / judul di logbook adalah penentu mutlak!
            is_update_logbook = (rec.get('status_tipe') == 'UPDATE')

            if not is_update_logbook:
                # KALAU TIDAK ADA TULISAN UPDATE MAUPUN REKAP -> STATUS BARU (INSERT),
                # tetapi tetap dicek ke DB target agar kejadian serupa tidak ter-insert ganda.
                rec['status_tipe'] = 'BARU'
                rec['is_update'] = False
                dup_match = _find_existing_duplicate_for_insert(cur, schema, table, rec)
                if dup_match:
                    dup_id, dup_creator = dup_match
                    rec['db_exists'] = True
                    rec['existing_db_id'] = dup_id
                    rec['is_duplicate_in_db'] = True
                    rec['db_created_by'] = dup_creator
                    rec['id'] = dup_id
                    rec['detection_reason'] = f"SUDAH ADA DI DB (DUPLIKAT): Data serupa sudah tercatat di {table} (UUID: {dup_id}) - Dilewati"
                    rec['diff_summary'] = f"Duplikat di {table} (dibuat oleh: {dup_creator or '-'}) - tidak di-insert ulang"
                else:
                    rec['db_exists'] = False
                    rec['existing_db_id'] = None
                    rec['is_duplicate_in_db'] = False
                    if not rec.get('id'):
                        rec['id'] = str(uuid.uuid4())
                    rec['detection_reason'] = "INPUT BARU (INSERT): Tidak ada keterangan update/rekap di logbook (belum ada di DB)"
                    rec['diff_summary'] = "Data Laporan Baru (Siap INSERT)"
                rec['created_by'] = current_operator
                rec['modified_by'] = current_operator
                continue

            # LANGKAH 2: HANYA untuk baris yang memiliki keterangan UPDATE/REKAP di logbook,
            # kita cari record riwayat aslinya di database untuk mengambil UUID dan membandingkan isinya!
            id_sdi = rec.get('id_sdi')
            kode_bencana = rec.get('kode_bencana')
            dt_str = rec.get('dt')
            dt_date = dt_str.split(' ')[0] if dt_str else None

            # Hitung selisih tanggal kejadian vs tanggal update/pelaporan
            dt_inc_date = parse_indo_date(rec.get('dt'))
            dt_upd_date = parse_indo_date(rec.get('update_note')) or parse_indo_date(rec.get('_source_file'))
            if not dt_upd_date and rec.get('colored_updates'):
                for v in rec.get('colored_updates', {}).values():
                    for t in v:
                        parsed = parse_indo_date(t)
                        if parsed:
                            dt_upd_date = parsed
                            break
                    if dt_upd_date:
                        break

            delta_days = None
            if dt_inc_date and dt_upd_date:
                delta_days = abs((dt_upd_date - dt_inc_date).days)
            
            is_significant_diff = (delta_days is not None and delta_days >= 3)

            db_row = None
            if id_sdi and kode_bencana:
                # Prioritas 1: Cocokkan id_sdi/kab_kota, kode_bencana, dan tanggal yang sama persis
                if dt_date:
                    cur.execute(f"""
                        SELECT id, created_by, created_at,
                               meninggal, hilang_, luka_sakit_, mengungsi_, menderita_,
                               rumah_rusak_berat, rumah_rusak_sedang, rumah_rusak_ringan, rumah_trdm,
                               lahan_hektar, kronologis, upaya_, kondisi_mutakhir, status_,
                               kecamatan, desa, dt, link_dokumentasi, deskripsi
                        FROM {schema}.{table}
                        WHERE (id_sdi = %s OR kab_kota = %s) 
                          AND dt::date = %s 
                          AND kode_bencana = %s
                        ORDER BY dt DESC
                        LIMIT 1;
                    """, (str(id_sdi), str(id_sdi), dt_date, kode_bencana))
                    db_row = cur.fetchone()

                    # Prioritas 2: Selisih wajar maksimal 2 hari (koreksi pencatatan tanggal hari H)
                    if not db_row:
                        cur.execute(f"""
                            SELECT id, created_by, created_at,
                                   meninggal, hilang_, luka_sakit_, mengungsi_, menderita_,
                                   rumah_rusak_berat, rumah_rusak_sedang, rumah_rusak_ringan, rumah_trdm,
                                   lahan_hektar, kronologis, upaya_, kondisi_mutakhir, status_,
                                   kecamatan, desa, dt, link_dokumentasi, deskripsi
                            FROM {schema}.{table}
                            WHERE (id_sdi = %s OR kab_kota = %s) 
                              AND kode_bencana = %s
                              AND dt::date BETWEEN (%s::date - INTERVAL '2 days') AND (%s::date + INTERVAL '2 days')
                            ORDER BY dt DESC
                            LIMIT 1;
                        """, (str(id_sdi), str(id_sdi), kode_bencana, dt_date, dt_date))
                        db_row = cur.fetchone()

                    # Prioritas 3: Bencana musiman/berkelanjutan (Kekeringan 1050, Karhutla 1060)
                    # Jika tanggal H sedikit berbeda karena pencatatan bulanan/rekap, cari di bulan & tahun yang sama
                    if not db_row and kode_bencana in [1050, 1060] and dt_date:
                        cur.execute(f"""
                            SELECT id, created_by, created_at,
                                   meninggal, hilang_, luka_sakit_, mengungsi_, menderita_,
                                   rumah_rusak_berat, rumah_rusak_sedang, rumah_rusak_ringan, rumah_trdm,
                                   lahan_hektar, kronologis, upaya_, kondisi_mutakhir, status_,
                                   kecamatan, desa, dt, link_dokumentasi, deskripsi
                            FROM {schema}.{table}
                            WHERE (id_sdi = %s OR kab_kota = %s) 
                              AND kode_bencana = %s
                              AND EXTRACT(YEAR FROM dt) = EXTRACT(YEAR FROM %s::date)
                              AND EXTRACT(MONTH FROM dt) = EXTRACT(MONTH FROM %s::date)
                            ORDER BY dt DESC
                            LIMIT 1;
                        """, (str(id_sdi), str(id_sdi), kode_bencana, dt_date, dt_date))
                        db_row = cur.fetchone()

            if db_row:
                existing_id = db_row[0]
                rec['db_exists'] = True
                rec['id'] = str(existing_id) # AMBIL UUID ASLI DATABASE!
                rec['existing_db_id'] = str(existing_id)
                rec['db_created_by'] = db_row[1]
                rec['db_created_at'] = str(db_row[2]) if db_row[2] else None
                rec['detection_reason'] = f"UPDATE: Riwayat Cocok dengan DB (UUID: {existing_id})"

                # Komparasi teliti isi dalam data (Diff: DB vs Logbook Baru)
                diffs = []
                updated_fields = list(rec.get('updated_fields') or [])
                def mark_upd(col):
                    if col not in updated_fields:
                        updated_fields.append(col)

                m_db, m_lb = db_row[3] or 0, rec.get('meninggal', 0)
                if m_lb != m_db:
                    diffs.append(f"Meninggal: {m_db} -> {m_lb}")
                    mark_upd('meninggal')

                h_db, h_lb = db_row[4] or 0, rec.get('hilang_', 0)
                if h_lb != h_db:
                    diffs.append(f"Hilang: {h_db} -> {h_lb}")
                    mark_upd('hilang_')

                l_db, l_lb = db_row[5] or 0, rec.get('luka_sakit_', 0)
                if l_lb != l_db:
                    diffs.append(f"Luka/Sakit: {l_db} -> {l_lb}")
                    mark_upd('luka_sakit_')

                u_db, u_lb = db_row[6] or 0, rec.get('mengungsi_', 0)
                if u_lb != u_db:
                    diffs.append(f"Mengungsi: {u_db:,} -> {u_lb:,}")
                    mark_upd('mengungsi_')

                d_db, d_lb = db_row[7] or 0, rec.get('menderita_', 0)
                if d_lb != d_db:
                    diffs.append(f"Menderita: {d_db:,} -> {d_lb:,}")
                    mark_upd('menderita_')

                rb_db, rb_lb = db_row[8] or 0, rec.get('rumah_rusak_berat', 0)
                if rb_lb != rb_db:
                    diffs.append(f"Rumah RB: {rb_db} -> {rb_lb}")
                    mark_upd('rumah_rusak_berat')

                rs_db, rs_lb = db_row[9] or 0, rec.get('rumah_rusak_sedang', 0)
                if rs_lb != rs_db:
                    diffs.append(f"Rumah RS: {rs_db} -> {rs_lb}")
                    mark_upd('rumah_rusak_sedang')

                rr_db, rr_lb = db_row[10] or 0, rec.get('rumah_rusak_ringan', 0)
                if rr_lb != rr_db:
                    diffs.append(f"Rumah RR: {rr_db} -> {rr_lb}")
                    mark_upd('rumah_rusak_ringan')

                tr_db, tr_lb = db_row[11] or 0, rec.get('rumah_trdm', 0)
                if tr_lb != tr_db:
                    diffs.append(f"Rumah Terendam: {tr_db} -> {tr_lb}")
                    mark_upd('rumah_trdm')

                lh_db, lh_lb = float(db_row[12] or 0.0), float(rec.get('lahan_hektar', 0.0))
                if abs(lh_lb - lh_db) > 0.01:
                    diffs.append(f"Lahan Terbakar: {lh_db:.2f} Ha -> {lh_lb:.2f} Ha")
                    mark_upd('lahan_hektar')

                kr_db = (db_row[13] or '').strip()
                kr_lb = (rec.get('kronologis') or '').strip()
                if kr_lb and kr_lb != kr_db:
                    diffs.append("Kronologis diperbarui")
                    mark_upd('kronologis')

                up_db = (db_row[14] or '').strip()
                up_lb = (rec.get('upaya_') or '').strip()
                if up_lb and up_lb != up_db:
                    diffs.append("Upaya Penanganan diperbarui")
                    mark_upd('upaya_')

                km_db = (db_row[15] or '').strip()
                km_lb = (rec.get('kondisi_mutakhir') or '').strip()
                if km_lb and km_lb != km_db:
                    diffs.append("Kondisi Mutakhir diperbarui dari logbook")
                    mark_upd('kondisi_mutakhir')

                st_db = (db_row[16] or '').strip()
                st_lb = (rec.get('status_') or '').strip()
                if st_lb and st_lb != st_db:
                    diffs.append("Status darurat diperbarui")
                    mark_upd('status_')

                kc_db = (db_row[17] or '').strip()
                kc_lb = (rec.get('kecamatan') or '').strip()
                if kc_lb and kc_lb != kc_db:
                    diffs.append("Kecamatan terdampak diperbarui")
                    mark_upd('kecamatan')

                ds_db = (db_row[18] or '').strip()
                ds_lb = (rec.get('desa') or '').strip()
                if ds_lb and ds_lb != ds_db:
                    diffs.append("Desa terdampak diperbarui")
                    mark_upd('desa')

                # Link Dokumentasi:
                # User rule: "klo itu update ya tambahin link yang terbaru atau yang tulisannya paling beda gitu"
                db_link = (db_row[20] or '').strip() if len(db_row) > 20 else ''
                all_doc_links = rec.get('all_doc_links') or []
                colored_doc_links = rec.get('colored_doc_links') or []
                current_rec_link = (rec.get('link_dokumentasi') or '').strip()

                target_new_links = []
                # 1. Prioritas link yang tulisannya paling beda (ada warna khusus pembaruan)
                if colored_doc_links:
                    for cl in colored_doc_links:
                        if cl not in db_link and cl not in target_new_links:
                            target_new_links.append(cl)

                # 2. Jika tidak ada warna khusus, cari link dari logbook yang belum tersimpan di DB
                if not target_new_links and all_doc_links:
                    for u in all_doc_links:
                        if u not in db_link and u not in target_new_links:
                            target_new_links.append(u)

                # 3. Fallback jika dari current_rec_link ada yang baru
                if not target_new_links and current_rec_link:
                    for cl in [x.strip() for x in current_rec_link.split('|') if x.strip()]:
                        if cl not in db_link and cl not in target_new_links:
                            target_new_links.append(cl)

                if target_new_links:
                    new_links_str = " | ".join(target_new_links)
                    if db_link:
                        rec['link_dokumentasi'] = f"{db_link} | {new_links_str}"
                        diffs.append(f"Link dokumentasi terbaru ditambahkan ({len(target_new_links)} tautan)")
                    else:
                        rec['link_dokumentasi'] = new_links_str
                        diffs.append(f"Link dokumentasi ditambahkan ({len(target_new_links)} tautan)")
                    mark_upd('link_dokumentasi')
                elif db_link:
                    rec['link_dokumentasi'] = db_link

                # Deskripsi non-tabel (pohon tumbang, kebutuhan mendesak, alat berat)
                db_desc = (db_row[21] or '').strip() if len(db_row) > 21 else ''
                new_desc = (rec.get('deskripsi') or '').strip()
                if new_desc and new_desc != db_desc:
                    if db_desc and new_desc not in db_desc:
                        rec['deskripsi'] = f"{db_desc} ; {new_desc}"
                        diffs.append("Deskripsi tambahan (pohon tumbang/kebutuhan) diperbarui")
                    else:
                        rec['deskripsi'] = new_desc
                    mark_upd('deskripsi')
                elif db_desc:
                    rec['deskripsi'] = db_desc

                rec['updated_fields'] = updated_fields
                rec['db_diffs'] = diffs

                # Cek apakah DB sudah punya angka lebih mutakhir (logbook lama tidak perlu update mundur)
                # atau sudah identik dengan DB (tidak ada perubahan sama sekali)
                num_pairs = [
                    (db_row[3] or 0, rec.get('meninggal', 0)),
                    (db_row[4] or 0, rec.get('hilang_', 0)),
                    (db_row[5] or 0, rec.get('luka_sakit_', 0)),
                    (db_row[6] or 0, rec.get('mengungsi_', 0)),
                    (db_row[7] or 0, rec.get('menderita_', 0)),
                    (db_row[8] or 0, rec.get('rumah_rusak_berat', 0)),
                    (db_row[9] or 0, rec.get('rumah_rusak_sedang', 0)),
                    (db_row[10] or 0, rec.get('rumah_rusak_ringan', 0)),
                    (db_row[11] or 0, rec.get('rumah_trdm', 0)),
                    (float(db_row[12] or 0.0), float(rec.get('lahan_hektar', 0.0))),
                ]
                any_db_higher = any((db_v - lb_v) > 0.01 for db_v, lb_v in num_pairs)
                any_lb_higher = any((lb_v - db_v) > 0.01 for db_v, lb_v in num_pairs)

                rec['is_db_up_to_date'] = (len(diffs) == 0)
                rec['is_db_newer'] = bool(any_db_higher and not any_lb_higher)
                rec['is_duplicate_in_db'] = (rec['is_db_up_to_date'] or rec['is_db_newer'])

                if rec['is_db_newer']:
                    rec['detection_reason'] = f"SUDAH ADA DI DB (DB LEBIH BARU): Data di {table} sudah lebih mutakhir (UUID: {existing_id}) - Dilewati"
                    rec['diff_summary'] = "[DB LEBIH BARU — TIDAK UPDATE MUNDUR] " + "; ".join(diffs)
                elif rec['is_db_up_to_date']:
                    rec['detection_reason'] = f"SUDAH MUTAKHIR DI DB: Data identik dengan {table} (UUID: {existing_id}) - Dilewati"
                    rec['diff_summary'] = "Data logbook identik dengan database (sudah mutakhir)"
                else:
                    rec['diff_summary'] = "; ".join(diffs)

                # Aturan Audit: created_by asli DB dipertahankan, modified_by diisi operator sesi ini
                rec['created_by'] = db_row[1] or current_operator
                rec['modified_by'] = current_operator

            else:
                # ACUAN 2 (PENCOCOKAN DATABASE):
                # Jika di logbook terdapat keterangan UPDATE/pembaruan data, status tetap dipertahankan
                # sebagai UPDATE agar tidak tercatat ganda sebagai baris baru saat operator melakukan rekonsiliasi.
                rec['status_tipe'] = 'UPDATE'
                rec['is_update'] = True
                rec['db_exists'] = False
                rec['existing_db_id'] = None
                rec['is_duplicate_in_db'] = False
                rec['is_db_newer'] = False
                rec['is_db_up_to_date'] = False
                if not rec.get('id'):
                    rec['id'] = str(uuid.uuid4())
                
                diff_txt = f" ({delta_days} hari setelah kejadian)" if delta_days else ""
                upd_label = rec.get('update_note') or 'Logbook'
                rec['detection_reason'] = f"UPDATE: Tanda Pembaruan Terdeteksi di Logbook ({upd_label}) | Belum ada di DB {table}{diff_txt}"
                rec['diff_summary'] = f"Data pembaruan logbook (Belum tercatat di database {table})"
                
                rec['created_by'] = current_operator
                rec['modified_by'] = current_operator

        cur.close()
        conn.close()
    except Exception as e:
        print(f"Warning check_and_match_database: {e}")
        for rec in records:
            rec['is_duplicate_in_db'] = False
            rec['is_db_newer'] = False
            rec['is_db_up_to_date'] = False
            dt_inc_date = parse_indo_date(rec.get('dt'))
            dt_upd_date = parse_indo_date(rec.get('update_note')) or parse_indo_date(rec.get('_source_file'))
            delta_days = abs((dt_upd_date - dt_inc_date).days) if (dt_inc_date and dt_upd_date) else None

            if rec.get('status_tipe') == 'UPDATE':
                rec['is_update'] = True
                rec['db_exists'] = False
                upd_label = rec.get('update_note') or 'Logbook'
                rec['detection_reason'] = f"UPDATE: Tanda Pembaruan Terdeteksi di Logbook ({upd_label}) (Mode Standby/Offline)"
                rec['diff_summary'] = "Mode Standby/Offline: Mengikuti tanda dokumen logbook"
            else:
                rec['status_tipe'] = 'BARU'
                rec['is_update'] = False
                rec['db_exists'] = False
                if not rec.get('detection_reason'):
                    rec['detection_reason'] = "INPUT BARU (INSERT): Laporan kejadian bencana baru di logbook"
                if not rec.get('diff_summary'):
                    rec['diff_summary'] = "Data Baru (Siap INSERT)"

            rec['created_by'] = current_operator
            rec['modified_by'] = current_operator
            if not rec.get('id'):
                rec['id'] = str(uuid.uuid4())

    return records

def _build_exec_item(rec, rec_id):
    """Ringkasan baris hasil eksekusi INSERT/UPDATE untuk ditampilkan di UI."""
    return {
        'No': str(rec.get('no', '-')),
        'Kejadian': rec.get('nama_kejadian') or '-',
        'Kabupaten/Kota': rec.get('nama_kabupaten') or '-',
        'Tanggal': str(rec.get('dt') or '-')[:10],
        'Keterangan': rec.get('diff_summary') or '',
        'ID': str(rec_id),
    }

def execute_direct_upsert(records, host="10.224.18.134", port=5432, dbname="dibi", user="", password="", schema="pdsi_staging", table="dibi2024", return_details=False):
    """
    Executes direct UPSERT into PostgreSQL:
    - Records with db_exists == True (or status_tipe == 'UPDATE') -> executed as UPDATE by primary key id.
    - Records with db_exists == False (or status_tipe == 'BARU') -> executed as INSERT with new id.
    All wrapped inside a single database transaction with automatic rollback on error.
    """
    empty_details = {'inserted': [], 'updated': [], 'skipped_update': [], 'skipped_duplicate': []}
    active_records = [r for r in records if r.get('pilih', True)]
    if not active_records:
        msg = "Tidak ada kejadian yang dipilih untuk dieksekusi. Silakan centang minimal satu kejadian."
        return (False, 0, 0, msg, empty_details) if return_details else (False, 0, 0, msg)

    try:
        conn = psycopg2.connect(
            host=host,
            port=port,
            dbname=dbname,
            user=user,
            password=password,
            connect_timeout=8
        )
        cur = conn.cursor()

        inserted_count = 0
        updated_count = 0
        details = {'inserted': [], 'updated': [], 'skipped_update': [], 'skipped_duplicate': []}

        for rec in active_records:
            is_upd = (str(rec.get('status_tipe', '')).upper() == 'UPDATE')
            if not is_upd and rec.get('db_exists'):
                rec['id'] = str(uuid.uuid4())
                rec['db_exists'] = False
            rec_id = str(rec.get('id') or uuid.uuid4())

            if is_upd:
                # ATURAN USER: Jika UPDATE, HANYA UPDATE baris yang ada, DILARANG menambah baris/inputan baru (INSERT)!
                cur.execute(f"""
                    UPDATE {schema}.{table}
                    SET
                        meninggal = %s,
                        hilang_ = %s,
                        luka_sakit_ = %s,
                        mengungsi_ = %s,
                        menderita_ = %s,
                        rumah_rusak_berat = %s,
                        rumah_rusak_sedang = %s,
                        rumah_rusak_ringan = %s,
                        rumah_trdm = %s,
                        kantor_rusak_berat = %s,
                        kantor_rusak_ringan = %s,
                        jembatan_rusak_berat = %s,
                        lahan_hektar = %s,
                        kronologis = %s,
                        deskripsi = %s,
                        upaya_ = %s,
                        status_ = %s,
                        kondisi_mutakhir = %s,
                        sumber_daya_manusia = %s,
                        logistik = %s,
                        sumber = %s,
                        link_dokumentasi = %s,
                        is_bencana = %s,
                        modified_by = %s,
                        modified_at = NOW()
                    WHERE id = %s;
                """, (
                    rec.get('meninggal', 0),
                    rec.get('hilang_', 0),
                    rec.get('luka_sakit_', 0),
                    rec.get('mengungsi_', 0),
                    rec.get('menderita_', 0),
                    rec.get('rumah_rusak_berat', 0),
                    rec.get('rumah_rusak_sedang', 0),
                    rec.get('rumah_rusak_ringan', 0),
                    rec.get('rumah_trdm', 0),
                    rec.get('kantor_rusak_berat', 0),
                    rec.get('kantor_rusak_ringan', 0),
                    rec.get('jembatan_rusak_berat', 0),
                    rec.get('lahan_hektar', 0.0),
                    rec.get('kronologis') or None,
                    rec.get('deskripsi') or None,
                    rec.get('upaya_') or None,
                    rec.get('status_') or None,
                    rec.get('kondisi_mutakhir') or None,
                    rec.get('sumber_daya_manusia') or None,
                    rec.get('logistik') or None,
                    rec.get('sumber') or None,
                    rec.get('link_dokumentasi') or None,
                    bool(rec.get('is_bencana', False)),
                    rec.get('modified_by') or 'operator',
                    rec_id
                ))
                if cur.rowcount > 0:
                    updated_count += 1
                    details['updated'].append(_build_exec_item(rec, rec_id))
                else:
                    # Fallback jika target_id belum cocok (misal di tabel percobaan 'dibimagang' tetapi ada di 'dibi2024'):
                    dt_val = rec.get('dt')
                    dt_date = dt_val.split(' ')[0] if dt_val else None
                    kab = rec.get('nama_kabupaten') or ''
                    id_sdi = rec.get('id_sdi') or ''
                    kd_bcn = rec.get('kode_bencana')
                    
                    matched_fallback = False
                    if dt_date and (kab or id_sdi):
                        cur.execute(f"""
                            UPDATE {schema}.{table}
                            SET
                                meninggal = %s,
                                hilang_ = %s,
                                luka_sakit_ = %s,
                                mengungsi_ = %s,
                                menderita_ = %s,
                                rumah_rusak_berat = %s,
                                rumah_rusak_sedang = %s,
                                rumah_rusak_ringan = %s,
                                rumah_trdm = %s,
                                kantor_rusak_berat = %s,
                                kantor_rusak_ringan = %s,
                                jembatan_rusak_berat = %s,
                                lahan_hektar = %s,
                                kronologis = %s,
                                deskripsi = %s,
                                upaya_ = %s,
                                status_ = %s,
                                kondisi_mutakhir = %s,
                                sumber_daya_manusia = %s,
                                logistik = %s,
                                sumber = %s,
                                link_dokumentasi = %s,
                                is_bencana = %s,
                                modified_by = %s,
                                modified_at = NOW()
                            WHERE (id_sdi = %s OR kab_kota ILIKE %s)
                              AND dt::date = %s
                              AND (kode_bencana = %s OR %s IS NULL);
                        """, (
                            rec.get('meninggal', 0),
                            rec.get('hilang_', 0),
                            rec.get('luka_sakit_', 0),
                            rec.get('mengungsi_', 0),
                            rec.get('menderita_', 0),
                            rec.get('rumah_rusak_berat', 0),
                            rec.get('rumah_rusak_sedang', 0),
                            rec.get('rumah_rusak_ringan', 0),
                            rec.get('rumah_trdm', 0),
                            rec.get('kantor_rusak_berat', 0),
                            rec.get('kantor_rusak_ringan', 0),
                            rec.get('jembatan_rusak_berat', 0),
                            rec.get('lahan_hektar', 0.0),
                            rec.get('kronologis') or None,
                            rec.get('deskripsi') or None,
                            rec.get('upaya_') or None,
                            rec.get('status_') or None,
                            rec.get('kondisi_mutakhir') or None,
                            rec.get('sumber_daya_manusia') or None,
                            rec.get('logistik') or None,
                            rec.get('sumber') or None,
                            rec.get('link_dokumentasi') or None,
                            bool(rec.get('is_bencana', False)),
                            rec.get('modified_by') or 'operator',
                            id_sdi, f"%{kab}%", dt_date, kd_bcn, kd_bcn
                        ))
                        if cur.rowcount > 0:
                            updated_count += 1
                            matched_fallback = True
                            details['updated'].append(_build_exec_item(rec, rec_id))

                    # ATURAN USER: Jika data update tidak ada di tabel target,
                    # lewati saja, JANGAN disalin dari master dan JANGAN di-insert baru.
                    if not matched_fallback:
                        details['skipped_update'].append(_build_exec_item(rec, rec_id))
                        print(f"Pemberitahuan: Data UPDATE #{rec.get('no')} tidak ditemukan di tabel '{table}'. Dilewati dan TIDAK dibuat baris baru (Sesuai Aturan).")
            else:
                # INSERT statement (Khusus BARU) — pastikan belum ada kejadian serupa di tabel target
                dup_match = _find_existing_duplicate_for_insert(cur, schema, table, rec)
                if dup_match:
                    dup_id, dup_creator = dup_match
                    item = _build_exec_item(rec, dup_id)
                    item['Keterangan'] = f"Sudah ada di {table} (dibuat oleh: {dup_creator or '-'})"
                    details['skipped_duplicate'].append(item)
                    print(f"Pemberitahuan: Data BARU #{rec.get('no')} sudah ada di tabel '{table}' (ID: {dup_id}). Dilewati untuk mencegah duplikat.")
                    continue

                cur.execute(f"""
                    INSERT INTO {schema}.{table} (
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
                        %s, %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s,
                        %s, %s, %s, %s, %s,
                        %s, %s, %s, %s,
                        %s, %s, %s, %s,
                        1.0, 1.0, 1.0, 0.0, 0.0, 0.0,
                        %s, FALSE, FALSE, FALSE, FALSE, FALSE, FALSE,
                        %s, %s, NOW(), NOW()
                    );
                """, (
                    rec_id,
                    rec.get('kode_bencana', 1010),
                    rec.get('nama_kejadian', 'Banjir'),
                    rec.get('dt') or None,
                    rec.get('jam') or None,
                    rec.get('kab_kota') or None,
                    rec.get('id_sdi') or None,
                    rec.get('kecamatan') or None,
                    rec.get('desa') or None,
                    rec.get('kronologis') or None,
                    rec.get('deskripsi') or None,
                    rec.get('upaya_') or None,
                    rec.get('status_') or None,
                    rec.get('kondisi_mutakhir') or None,
                    rec.get('sumber_daya_manusia') or None,
                    rec.get('logistik') or None,
                    rec.get('sumber') or None,
                    rec.get('link_dokumentasi') or None,
                    rec.get('meninggal', 0),
                    rec.get('hilang_', 0),
                    rec.get('luka_sakit_', 0),
                    rec.get('mengungsi_', 0),
                    rec.get('menderita_', 0),
                    rec.get('rumah_rusak_berat', 0),
                    rec.get('rumah_rusak_sedang', 0),
                    rec.get('rumah_rusak_ringan', 0),
                    rec.get('rumah_trdm', 0),
                    rec.get('kantor_rusak_berat', 0),
                    rec.get('kantor_rusak_ringan', 0),
                    rec.get('jembatan_rusak_berat', 0),
                    rec.get('lahan_hektar', 0.0),
                    bool(rec.get('is_bencana', False)),
                    rec.get('created_by') or 'operator',
                    rec.get('modified_by') or 'operator'
                ))
                inserted_count += 1
                details['inserted'].append(_build_exec_item(rec, rec_id))

        # Commit all changes in a single transaction
        conn.commit()
        cur.close()
        conn.close()

        msg = f"Transaksi UPSERT sukses: {updated_count} kejadian diperbarui dan {inserted_count} kejadian baru ditambahkan ke '{schema}.{table}'."
        return (True, updated_count, inserted_count, msg, details) if return_details else (True, updated_count, inserted_count, msg)

    except Exception as e:
        if 'conn' in locals() and conn:
            conn.rollback()
            conn.close()
        msg = f"Terjadi kesalahan saat UPSERT ke database: {str(e)}"
        return (False, 0, 0, msg, empty_details) if return_details else (False, 0, 0, msg)

def save_dataframe_to_db(df: pd.DataFrame, host="10.224.18.134", port=5432, dbname="dibi", user="", password="", schema="pdsi_staging", table="dibi2024", if_exists="append"):
    """
    Backward-compatible wrapper around execute_direct_upsert.
    """
    recs = df.to_dict(orient="records")
    ok, upd_cnt, ins_cnt, msg = execute_direct_upsert(
        records=recs,
        host=host,
        port=port,
        dbname=dbname,
        user=user,
        password=password,
        schema=schema,
        table=table
    )
    return ok, msg

