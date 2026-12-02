import streamlit as st
import pandas as pd
import json
import os
import io
import re
import getpass
import textwrap
import base64
from datetime import datetime
from parser import (
    parse_docx_file, generate_sql_statements, KAB_REF, TIPE_REF,
    DIBI_ALL_COLUMNS, DIBI_COLUMNS_META, enrich_record_with_dibi_schema
)
from db_connector import test_connection, check_and_match_database, execute_direct_upsert

def get_bnpb_logo_html():
    logo_file = "logo_bnpb.png"
    if os.path.exists(logo_file):
        try:
            with open(logo_file, "rb") as f:
                b64 = base64.b64encode(f.read()).decode("utf-8")
            return f'<img src="data:image/png;base64,{b64}" alt="Logo BNPB" style="height: 56px; width: auto; object-fit: contain; display: block;" />'
        except Exception:
            pass
    return '<img src="https://upload.wikimedia.org/wikipedia/commons/b/b7/Logo_BNPB.png" alt="Logo BNPB" style="height: 56px; width: auto; object-fit: contain; display: block;" />'

def is_large_karhutla_disaster(r):
    """
    Mendeteksi bencana besar Karhutla yang TIDAK menjadi wewenang magang:
    - Bencana Karhutla skala besar nasional (seperti Karhutla Kalimantan/Sumatera yang update-nya berhalaman-halaman)
    - Luas lahan sangat besar (>= 500 Ha)
    - Atau kejadian sebelum Mei 2026
    - Atau update berulang skala besar di Kalimantan
    Catatan: Karhutla biasa/kecil-kecilan (seperti Luwu, Bombana, Serang, Banggai, Nunukan) yang terjadi 
    setelah Mei 2026 DIPERBOLEHKAN untuk diisi magang.
    """
    nm = (r.get('nama_kejadian') or '').lower()
    kd = str(r.get('kode_bencana', ''))
    is_karhutla = ('kebakaran' in nm and 'hutan' in nm) or ('lahan' in nm) or ('karhutla' in nm) or (kd in ['106', '1060', '1061', '1062', '1063'])
    if not is_karhutla:
        return False

    lahan = float(r.get('lahan_hektar', 0.0) or 0.0)
    if lahan >= 500:
        return True

    dt_val = r.get('dt')
    if dt_val:
        try:
            m_dt = re.search(r'(\d{4})-(\d{1,2})-(\d{1,2})', str(dt_val))
            if m_dt:
                yr, mo = int(m_dt.group(1)), int(m_dt.group(2))
                if yr < 2026 or (yr == 2026 and mo < 5):
                    return True
        except Exception:
            pass

    kab = (r.get('nama_kabupaten') or '').lower()
    prov = (r.get('provinsi') or '').lower()
    is_kalimantan = any(k in prov or k in kab for k in ['kalimantan', 'kalsel', 'kalteng', 'kalbar', 'kaltim', 'kaltra'])
    if is_kalimantan and (r.get('status_tipe') == 'UPDATE' or lahan >= 100):
        return True

    return False

def is_way_kambas_disaster(r):
    """Mendeteksi kejadian kawasan konservasi/Taman Nasional Way Kambas (Status Kuning / Perlu Konfirmasi Staf)."""
    txt = " ".join([
        str(r.get('nama_kejadian') or ''),
        str(r.get('nama_kabupaten') or ''),
        str(r.get('kronologis') or ''),
        str(r.get('deskripsi') or ''),
        str(r.get('keterangan') or ''),
        str(r.get('kecamatan') or ''),
        str(r.get('desa') or '')
    ]).lower()
    return ('way kambas' in txt or 'tnwk' in txt or 'taman nasional way kambas' in txt)

def is_default_dibi_disaster(r, is_admin_mode=False):
    """
    Menentukan apakah kejadian bencana dicentang secara default:
    - Mode Pegawai (is_admin_mode == True):
      Akses penuh ke seluruh tanggal kejadian dan jenis bencana (selalu dicentang).
    - Mode Anak Magang (is_admin_mode == False):
      Otomatis TIDAK DICENTANG (False) untuk:
      1. Tanggal kejadian sebelum Mei 2026 (< Mei 2026).
      2. Bencana Karhutla skala besar nasional (ribuan Ha Kalimantan/Sumatera yang berhalaman-halaman).
      3. Bencana Gempa Bumi NTT.
      4. Kasus Taman Nasional Way Kambas (status kuning / perlu konfirmasi izin staf).
      Seluruh kejadian logbook lainnya (>= Mei 2026 wewenang magang) dicentang secara default.
    """
    if r.get('is_duplicate_in_db'):
        return False

    if is_admin_mode:
        return True

    dt_val = r.get('dt')
    is_before_may = False
    if dt_val:
        try:
            m_dt = re.search(r'(\d{4})-(\d{1,2})-(\d{1,2})', str(dt_val))
            if m_dt:
                yr, mo = int(m_dt.group(1)), int(m_dt.group(2))
                if yr < 2026 or (yr == 2026 and mo < 5):
                    is_before_may = True
        except Exception:
            pass

    nm = (r.get('nama_kejadian') or '').lower()
    prov = (r.get('provinsi') or '').lower()
    is_gempa_ntt = ('gempa' in nm and ('nusa tenggara timur' in prov or 'ntt' in prov))
    is_karhutla_besar = is_large_karhutla_disaster(r)
    is_wk = is_way_kambas_disaster(r)
    
    # Hanya kejadian wewenang magang bersih yang dicentang secara default
    return not is_before_may and not is_karhutla_besar and not is_gempa_ntt and not is_wk

def get_magang_permission_tag(r, is_admin_mode=False):
    """
    Menentukan status wewenang operator berdasarkan rules yang disepakati:
    1. Sebelum Mei 2026 (< Mei 2026) -> 🔴 Dilewati (< Mei 2026)
    2. Karhutla besar nasional ribuan Ha -> 🔴 Dilewati (Karhutla Besar)
    3. Gempa NTT -> 🔴 Dilewati (Gempa NTT)
    4. Kasus Way Kambas / Wilayah Konservasi -> 🟡 Konfirmasi Staf (Way Kambas)
    5. Selain itu (mulai Mei 2026 ke atas):
       - Jika Update -> 🟢 Boleh Update
       - Jika Baru   -> 🟢 Boleh Input (Baru)
    """
    st_type = str(r.get('status_tipe', 'BARU')).upper()

    if r.get('is_db_newer'):
        return "Sudah Ada di DB (DB Lebih Baru)"
    if r.get('is_db_up_to_date'):
        return "Sudah Ada di DB (Sudah Mutakhir)"
    if r.get('is_duplicate_in_db') and st_type != 'UPDATE':
        return "Sudah Ada di DB (Dilewati)"

    if is_admin_mode:
        if st_type == 'UPDATE':
            return "Pegawai: Boleh Update"
        else:
            return "Pegawai: Boleh Input (Baru)"

    # Mode Anak Magang:
    dt_val = r.get('dt')
    is_before_may = False
    if dt_val:
        try:
            m_dt = re.search(r'(\d{4})-(\d{1,2})-(\d{1,2})', str(dt_val))
            if m_dt:
                yr, mo = int(m_dt.group(1)), int(m_dt.group(2))
                if yr < 2026 or (yr == 2026 and mo < 5):
                    is_before_may = True
        except Exception:
            pass

    nm = (r.get('nama_kejadian') or '').lower()
    prov = (r.get('provinsi') or '').lower()
    is_gempa_ntt = ('gempa' in nm and ('nusa tenggara timur' in prov or 'ntt' in prov))
    is_kh_besar = is_large_karhutla_disaster(r)
    is_wk = is_way_kambas_disaster(r)

    if is_before_may:
        return "Dilewati (< Mei 2026)"
    elif is_kh_besar:
        return "Dilewati (Karhutla Besar)"
    elif is_gempa_ntt:
        return "Dilewati (Gempa NTT)"
    elif is_wk:
        return "Konfirmasi Staf (Way Kambas / Konservasi)"
    else:
        if st_type == 'UPDATE':
            return "Boleh Update"
        else:
            return "Boleh Input (Baru)"

# ---------------------------------------------------------
# Page Configuration
# ---------------------------------------------------------
st.set_page_config(
    page_title="DIBI BNPB - Logbook to Database & SQL",
    page_icon="logo_bnpb.png" if os.path.exists("logo_bnpb.png") else None,
    layout="wide",
    initial_sidebar_state="expanded"
)

# ---------------------------------------------------------
# Standar Desain Portal Resmi Pemerintah (BNPB Enterprise)
# ---------------------------------------------------------
st.markdown("""
<style>
    @import url('https://fonts.googleapis.com/css2?family=IBM+Plex+Sans:wght@400;500;600;700&display=swap');

    html, body, [class*="css"] {
        font-family: 'IBM Plex Sans', 'Segoe UI', -apple-system, BlinkMacSystemFont, sans-serif;
        color: #1e293b;
    }

    /* Header Navbar Resmi Instansi */
    .bnpb-navbar {
        background: #ffffff;
        border: 1px solid #d5dce4;
        border-bottom: 2px solid #1b365d;
        border-radius: 6px;
        padding: 15px 22px;
        margin-bottom: 18px;
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 20px;
        box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04);
    }

    .bnpb-navbar-left {
        display: flex;
        align-items: center;
        gap: 16px;
    }

    .bnpb-logo-container {
        flex-shrink: 0;
        display: flex;
        align-items: center;
        justify-content: center;
    }

    .bnpb-header-text {
        display: flex;
        flex-direction: column;
    }

    .bnpb-agency-label {
        font-size: 11px;
        font-weight: 700;
        letter-spacing: 0.6px;
        text-transform: uppercase;
        color: #b45309;
        margin-bottom: 2px;
    }

    .bnpb-main-title {
        font-size: 19px;
        font-weight: 700;
        color: #111827;
        margin: 0;
        line-height: 1.25;
        letter-spacing: -0.2px;
    }

    .bnpb-sub-title {
        font-size: 12.5px;
        color: #475569;
        margin-top: 3px;
        line-height: 1.4;
    }

    .bnpb-navbar-meta {
        display: flex;
        align-items: center;
        gap: 14px;
        flex-shrink: 0;
        border-left: 1px solid #e2e8f0;
        padding-left: 20px;
    }

    @media (max-width: 900px) {
        .bnpb-navbar {
            flex-direction: column;
            align-items: flex-start;
        }
        .bnpb-navbar-meta {
            border-left: none;
            padding-left: 0;
            border-top: 1px solid #e2e8f0;
            padding-top: 10px;
            width: 100%;
        }
    }

    .bnpb-meta-item {
        display: flex;
        flex-direction: column;
    }

    .bnpb-meta-item .meta-label {
        font-size: 10.5px;
        font-weight: 600;
        text-transform: uppercase;
        color: #64748b;
        letter-spacing: 0.5px;
    }

    .bnpb-meta-item .meta-value {
        font-size: 12.5px;
        font-weight: 700;
        color: #0f172a;
        margin-top: 1px;
    }

    /* Sidebar Kartu Profil Operator */
    .bnpb-operator-card {
        background: #ffffff;
        border: 1px solid #d5dce4;
        border-left: 3px solid #1b365d;
        border-radius: 6px;
        padding: 14px 16px;
        margin-bottom: 16px;
        box-shadow: 0 1px 2px rgba(15, 23, 42, 0.03);
    }

    .bnpb-operator-header {
        font-size: 11px;
        text-transform: uppercase;
        letter-spacing: 0.8px;
        color: #64748b;
        font-weight: 700;
        margin-bottom: 6px;
        display: flex;
        justify-content: space-between;
        align-items: center;
    }

    .bnpb-operator-name {
        font-size: 15px;
        font-weight: 700;
        color: #0f172a;
    }

    .bnpb-server-status {
        background: #f8fafc;
        border: 1px solid #e2e8f0;
        border-radius: 6px;
        padding: 10px 12px;
        font-size: 11.5px;
        margin-top: 10px;
        line-height: 1.5;
        color: #334155;
    }

    /* Streamlit Metrics Styling (Bebas Truncation / Tidak Terpotong) */
    [data-testid="stMetric"] {
        background: #ffffff;
        border-radius: 6px;
        padding: 12px 18px;
        border: 1px solid #d5dce4;
        box-shadow: 0 1px 2px rgba(15, 23, 42, 0.03);
        min-width: 0;
    }

    [data-testid="stMetricLabel"] {
        font-size: 12px !important;
        font-weight: 600 !important;
        color: #475569 !important;
        white-space: normal !important;
        word-break: normal !important;
        line-height: 1.3 !important;
    }

    [data-testid="stMetricLabel"] > div {
        white-space: normal !important;
        overflow: visible !important;
        text-overflow: clip !important;
    }

    [data-testid="stMetricValue"] {
        font-size: 20px !important;
        font-weight: 700 !important;
        color: #111827 !important;
        white-space: normal !important;
        overflow: visible !important;
    }

    /* Buttons Solid Flat */
    button[kind="primary"] {
        background: #1b365d !important;
        border: 1px solid #142847 !important;
        color: #ffffff !important;
        font-weight: 600 !important;
        border-radius: 6px !important;
        box-shadow: 0 1px 2px rgba(0, 0, 0, 0.05) !important;
        transition: background 0.15s ease, border-color 0.15s ease !important;
    }

    button[kind="primary"]:hover {
        background: #142847 !important;
        border-color: #0f1e36 !important;
    }

    button[kind="secondary"] {
        background: #ffffff !important;
        border: 1px solid #cbd5e1 !important;
        color: #1e293b !important;
        font-weight: 600 !important;
        border-radius: 6px !important;
    }

    button[kind="secondary"]:hover {
        background: #f8fafc !important;
        border-color: #94a3b8 !important;
    }

    /* Segmented Filter Control Bar (Khusus di Halaman Utama / Main Content) */
    .main div[data-testid="stRadio"] {
        margin-top: 6px;
        margin-bottom: 12px;
    }
    .main div[data-testid="stRadio"] > label {
        font-size: 13px !important;
        font-weight: 700 !important;
        color: #0f172a !important;
        margin-bottom: 6px !important;
    }
    .main div[data-testid="stRadio"] > div[role="radiogroup"] {
        display: flex !important;
        flex-direction: row !important;
        flex-wrap: nowrap !important;
        gap: 8px !important;
        overflow-x: auto !important;
        padding-bottom: 4px;
    }
    .main div[data-testid="stRadio"] > div[role="radiogroup"] > label {
        background: #ffffff !important;
        border: 1px solid #cbd5e1 !important;
        border-radius: 6px !important;
        padding: 6px 14px !important;
        margin: 0 !important;
        font-size: 12.5px !important;
        font-weight: 600 !important;
        color: #334155 !important;
        box-shadow: 0 1px 2px rgba(15, 23, 42, 0.03) !important;
        transition: all 0.15s ease !important;
        cursor: pointer !important;
        white-space: nowrap !important;
    }
    .main div[data-testid="stRadio"] > div[role="radiogroup"] > label:hover {
        background: #f8fafc !important;
        border-color: #94a3b8 !important;
    }

    /* Radio di Sidebar: Tampilan Vertikal Tersusun Rapi untuk Kedua Opsi */
    section[data-testid="stSidebar"] div[data-testid="stRadio"] > div[role="radiogroup"] {
        display: flex !important;
        flex-direction: column !important;
        flex-wrap: wrap !important;
        gap: 8px !important;
        width: 100% !important;
        overflow-x: visible !important;
    }
    section[data-testid="stSidebar"] div[data-testid="stRadio"] > div[role="radiogroup"] > label {
        display: flex !important;
        flex-direction: row !important;
        align-items: center !important;
        width: 100% !important;
        white-space: normal !important;
        word-break: normal !important;
        background: #ffffff !important;
        border: 1px solid #cbd5e1 !important;
        border-radius: 6px !important;
        padding: 8px 12px !important;
        margin: 0 0 4px 0 !important;
        font-size: 12.5px !important;
        font-weight: 600 !important;
        color: #1e293b !important;
        box-shadow: 0 1px 2px rgba(15, 23, 42, 0.03) !important;
    }
    section[data-testid="stSidebar"] div[data-testid="stRadio"] > div[role="radiogroup"] > label:hover {
        background: #f8fafc !important;
        border-color: #94a3b8 !important;
    }

    /* Policy & Rules Panel */
    .bnpb-policy-panel {
        background: #ffffff;
        border: 1px solid #e2e8f0;
        border-radius: 8px;
        padding: 16px 20px;
        margin: 14px 0 18px 0;
        box-shadow: 0 1px 3px rgba(15, 23, 42, 0.03);
    }

    .bnpb-policy-header {
        display: flex;
        justify-content: space-between;
        align-items: center;
        flex-wrap: wrap;
        gap: 12px;
        padding-bottom: 10px;
        border-bottom: 1px solid #f1f5f9;
        margin-bottom: 12px;
    }

    .bnpb-policy-title-wrap {
        display: flex;
        align-items: center;
        gap: 10px;
    }

    .bnpb-policy-title {
        font-size: 14px;
        font-weight: 700;
        color: #0f172a;
    }

    .bnpb-policy-subtitle {
        font-size: 12px;
        color: #64748b;
        margin-top: 1px;
    }

    .bnpb-policy-badges {
        display: flex;
        align-items: center;
        gap: 8px;
    }

    .policy-badge {
        font-size: 11px;
        font-weight: 700;
        padding: 3px 10px;
        border-radius: 4px;
        display: inline-flex;
        align-items: center;
        gap: 4px;
    }

    .policy-badge.role-magang {
        background: #fef3c7;
        color: #92400e;
        border: 1px solid #fde68a;
    }

    .policy-badge.role-admin {
        background: #e0f2fe;
        color: #0369a1;
        border: 1px solid #bae6fd;
    }

    .policy-badge.target-badge {
        background: #f0fdf4;
        color: #166534;
        border: 1px solid #bbf7d0;
    }

    .policy-badge.target-test-badge {
        background: #fff7ed;
        color: #c2410c;
        border: 1px solid #fed7aa;
    }

    .bnpb-policy-grid {
        display: grid;
        grid-template-columns: repeat(3, 1fr);
        gap: 14px;
    }

    @media (max-width: 992px) {
        .bnpb-policy-grid {
            grid-template-columns: 1fr;
        }
    }

    .bnpb-policy-card {
        background: #f8fafc;
        border: 1px solid #e2e8f0;
        border-radius: 6px;
        padding: 12px 14px;
        display: flex;
        flex-direction: column;
    }

    .policy-card-role {
        border-left: 3px solid #2563eb;
    }

    .policy-card-upsert {
        border-left: 3px solid #16a34a;
    }

    .policy-card-data {
        border-left: 3px solid #ea580c;
    }

    .policy-card-header {
        display: flex;
        align-items: center;
        gap: 6px;
        margin-bottom: 8px;
        padding-bottom: 6px;
        border-bottom: 1px solid #e2e8f0;
    }

    .policy-card-title {
        font-size: 13px;
        font-weight: 700;
        color: #1e293b;
    }

    .policy-card-list {
        margin: 0;
        padding-left: 16px;
        font-size: 12px;
        color: #334155;
        line-height: 1.55;
    }

    .policy-card-list li {
        margin-bottom: 4px;
    }

    .policy-card-list li:last-child {
        margin-bottom: 0;
    }

    /* Empty State Cards */
    .bnpb-feature-grid {
        display: grid;
        grid-template-columns: repeat(2, 1fr);
        gap: 14px;
        margin: 20px 0 16px 0;
    }

    @media (min-width: 1200px) {
        .bnpb-feature-grid {
            grid-template-columns: repeat(4, 1fr);
        }
    }

    @media (max-width: 640px) {
        .bnpb-feature-grid {
            grid-template-columns: 1fr;
        }
    }

    .bnpb-feature-card {
        background: #ffffff;
        border: 1px solid #d5dce4;
        border-top: 2px solid #1b365d;
        border-radius: 6px;
        padding: 16px 18px;
        box-shadow: 0 1px 2px rgba(15, 23, 42, 0.03);
        display: flex;
        flex-direction: column;
    }

    .bnpb-feature-num {
        font-size: 11px;
        font-weight: 700;
        color: #1b365d;
        text-transform: uppercase;
        margin-bottom: 4px;
        letter-spacing: 0.4px;
    }

    .bnpb-feature-title {
        font-size: 14px;
        font-weight: 700;
        color: #111827;
        margin-bottom: 6px;
    }

    .bnpb-feature-text {
        font-size: 12px;
        color: #475569;
        line-height: 1.5;
        margin: 0;
    }

    .bnpb-hero-callout {
        display: flex;
        align-items: center;
        gap: 14px;
        background: #f8f9fb;
        border: 1px solid #d5dce4;
        border-left: 3px solid #1b365d;
        border-radius: 6px;
        padding: 14px 18px;
        margin-top: 14px;
    }

    /* Panduan Impor SQL (Clean Enterprise Layout) */
    .tut-header {
        background: #ffffff;
        border: 1px solid #e2e8f0;
        border-left: 4px solid #1e3a6c;
        border-radius: 8px;
        padding: 16px 20px;
        margin-bottom: 14px;
        display: flex;
        flex-wrap: wrap;
        align-items: center;
        justify-content: space-between;
        gap: 14px;
        box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04);
    }
    .tut-header-title {
        font-size: 16px;
        font-weight: 700;
        color: #0f172a;
        margin-bottom: 4px;
    }
    .tut-header-sub {
        font-size: 13px;
        color: #475569;
        line-height: 1.5;
    }
    .tut-meta-pills {
        display: flex;
        flex-wrap: wrap;
        gap: 8px;
    }
    .tut-pill {
        background: #f8fafc;
        border: 1px solid #e2e8f0;
        border-radius: 6px;
        padding: 5px 10px;
        font-size: 12px;
        color: #334155;
    }
    .tut-pill b {
        color: #0f172a;
        font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
        font-size: 11.5px;
    }
    .tut-intro {
        font-size: 13.5px;
        color: #475569;
        margin: 6px 0 14px 0;
        line-height: 1.55;
    }
    .tut-step-list {
        display: flex;
        flex-direction: column;
        gap: 10px;
        margin-bottom: 14px;
    }
    .tut-step {
        display: flex;
        align-items: flex-start;
        gap: 14px;
        background: #ffffff;
        border: 1px solid #e2e8f0;
        border-radius: 8px;
        padding: 12px 16px;
        box-shadow: 0 1px 2px rgba(15, 23, 42, 0.02);
    }
    .tut-step-num {
        flex-shrink: 0;
        width: 28px;
        height: 28px;
        border-radius: 6px;
        background: #f1f5f9;
        border: 1px solid #cbd5e1;
        color: #1e3a6c;
        font-size: 12px;
        font-weight: 700;
        display: flex;
        align-items: center;
        justify-content: center;
        margin-top: 1px;
    }
    .tut-step-num.final {
        background: #fff7ed;
        border-color: #fdba74;
        color: #c2410c;
    }
    .tut-step-title {
        font-size: 13.5px;
        font-weight: 700;
        color: #0f172a;
        margin-bottom: 2px;
    }
    .tut-step-desc {
        font-size: 13px;
        color: #475569;
        line-height: 1.55;
    }
    .tut-step-desc code, .tut-faq-card code {
        background: #f1f5f9;
        color: #0f172a;
        padding: 1px 5px;
        border-radius: 4px;
        font-size: 12px;
        border: 1px solid #e2e8f0;
    }
    .tut-step-desc kbd {
        background: #ffffff;
        color: #0f172a;
        border: 1px solid #cbd5e1;
        border-bottom-width: 2px;
        border-radius: 4px;
        padding: 1px 6px;
        font-size: 11.5px;
        font-weight: 600;
        font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    }
    .tut-split {
        display: grid;
        grid-template-columns: 1fr 1fr;
        gap: 10px;
        margin-top: 8px;
    }
    @media (max-width: 768px) {
        .tut-split { grid-template-columns: 1fr; }
    }
    .tut-option-box {
        background: #f8fafc;
        border: 1px solid #e2e8f0;
        border-radius: 6px;
        padding: 10px 12px;
    }
    .tut-option-label {
        font-size: 12px;
        font-weight: 700;
        color: #1e3a6c;
        margin-bottom: 4px;
    }
    .tut-faq-card {
        background: #ffffff;
        border: 1px solid #e2e8f0;
        border-radius: 8px;
        padding: 14px 18px;
        margin-bottom: 12px;
    }
    .tut-faq-title {
        font-size: 14px;
        font-weight: 700;
        color: #0f172a;
        margin-bottom: 6px;
    }
    .tut-badge {
        display: inline-block;
        font-size: 11px;
        font-weight: 700;
        padding: 2px 8px;
        border-radius: 4px;
        margin-right: 6px;
        vertical-align: middle;
    }
    .tut-badge-ins { background: #dcfce7; color: #166534; border: 1px solid #bbf7d0; }
    .tut-badge-upd { background: #ffedd5; color: #c2410c; border: 1px solid #fed7aa; }
    .tut-badge-all { background: #e0f2fe; color: #0369a1; border: 1px solid #bae6fd; }
</style>
""", unsafe_allow_html=True)

# ---------------------------------------------------------
# Application Header (Navbar Resmi Instansi BNPB)
# ---------------------------------------------------------
bnpb_logo_img = get_bnpb_logo_html()

st.markdown(f"""
<div class="bnpb-navbar">
    <div class="bnpb-navbar-left">
        <div class="bnpb-logo-container">
            {bnpb_logo_img}
        </div>
        <div class="bnpb-header-text">
            <div class="bnpb-agency-label">BADAN NASIONAL PENANGGULANGAN BENCANA</div>
            <h1 class="bnpb-main-title">Sistem Integrasi Logbook Harian ke Basis Data DIBI</h1>
            <div class="bnpb-sub-title">Direktorat Pengelolaan Data dan Sistem Informasi Bencana (PDSI) &bull; Pusdatinkom BNPB</div>
        </div>
    </div>
    <div class="bnpb-navbar-meta">
        <div class="bnpb-meta-item">
            <span class="meta-label">Basis Data Target</span>
            <span class="meta-value">dibi (PostGIS)</span>
        </div>
        <div class="bnpb-meta-item">
            <span class="meta-label">Tabel Aktif</span>
            <span class="meta-value">pdsi_staging.dibi2024</span>
        </div>
        <div class="bnpb-meta-item">
            <span class="meta-label">Host Server</span>
            <span class="meta-value">10.224.18.134:5432</span>
        </div>
    </div>
</div>
""", unsafe_allow_html=True)

# ---------------------------------------------------------
# Sidebar Configuration & Operator Profile
# ---------------------------------------------------------
system_user = ""
try:
    system_user = getpass.getuser()
except:
    system_user = os.environ.get("USERNAME", "")

with st.sidebar:
    # Reset dan kunci default database ke tabel produksi utama dibi2024 (bukan tabel uji coba)
    if 'db_table_fixed_v3' not in st.session_state:
        st.session_state['db_table'] = 'dibi2024'
        st.session_state['db_table_fixed_v3'] = True

    op_name = st.session_state.get('current_operator', system_user) or 'Operator Pusdatin'
    saved_role_init = st.session_state.get('user_role', 'magang')
    badge_role_html = """<span style="font-size: 10.5px; background: #e0f2fe; color: #0369a1; padding: 2px 8px; border-radius: 4px; border: 1px solid #bae6fd; font-weight: 700;">PEGAWAI PUSDATIN (AKSES PENUH)</span>""" if saved_role_init == 'admin' else """<span style="font-size: 10.5px; background: #fef3c7; color: #92400e; padding: 2px 8px; border-radius: 4px; border: 1px solid #fde68a; font-weight: 700;">ANAK MAGANG (TERBATAS)</span>"""
    
    st.markdown(textwrap.dedent(f"""
        <div class="bnpb-operator-card">
            <div class="bnpb-operator-header">
                <span>PROFIL OPERATOR</span>
                {badge_role_html}
            </div>
            <div class="bnpb-operator-name">{op_name}</div>
            <div style="font-size: 11.5px; color: #64748b; margin-top: 2px;">Pusat Data, Informasi dan Komunikasi Kebencanaan</div>
            <div class="bnpb-server-status">
                <div style="color: #166534; font-weight: 700; margin-bottom: 4px;">KONEKSI BASIS DATA POSTGIS</div>
                <div>Host: <code style="color: #0f172a; background: #e2e8f0; padding: 1px 5px; border-radius: 4px;">10.224.18.134:5432</code></div>
                <div>Basis Data: <b>dibi (PostGIS)</b></div>
                <div>Tabel Target: <b>{st.session_state.get('db_table', 'dibi2024')}</b></div>
            </div>
        </div>
    """).strip(), unsafe_allow_html=True)

    current_operator = st.text_input(
        "Nama Operator:",
        value=st.session_state.get('current_operator', system_user),
        placeholder="Ketik nama Anda di sini...",
        help="Nama operator yang saat ini sedang memproses logbook."
    )
    st.session_state['current_operator'] = current_operator

    # Selector Peran / Hak Akses Pengguna
    user_roles = [
        "Anak Magang (Wewenang: Mulai Mei 2026)",
        "Pegawai Pusdatin (Akses Penuh)"
    ]
    saved_role = st.session_state.get('user_role', 'magang')
    role_idx = 0 if saved_role == 'magang' else 1
    selected_role_label = st.radio(
        "Peran / Hak Akses Operator:",
        options=user_roles,
        index=role_idx,
        help="• Anak Magang: Hak wewenang dibatasi (hanya memproses kejadian mulai Mei 2026, non-bencana besar nasional seperti Karhutla besar ribuan Ha dan Gempa NTT).\n• Pegawai Pusdatin: Akses penuh ke seluruh tanggal kejadian dan semua jenis bencana."
    )
    is_admin_mode = ("Pegawai" in selected_role_label)
    new_role = 'admin' if is_admin_mode else 'magang'

    if st.session_state.get('user_role') != new_role:
        st.session_state['user_role'] = new_role
        if 'parsed_records' in st.session_state and st.session_state['parsed_records']:
            for r in st.session_state['parsed_records']:
                r['pilih'] = is_default_dibi_disaster(r, is_admin_mode=is_admin_mode)
            st.session_state['editor_key_idx'] = st.session_state.get('editor_key_idx', 0) + 1
        st.rerun()

    st.divider()
    st.markdown("##### Konfigurasi Basis Data PostGIS")
    db_host = st.text_input("Host Database:", value=st.session_state.get('db_host', "10.224.18.134"))
    db_port = st.number_input("Port Database:", value=int(st.session_state.get('db_port', 5432)), step=1)
    db_name = st.text_input("Nama Database:", value=st.session_state.get('db_name', "dibi"))
    db_schema = st.text_input("Nama Schema:", value=st.session_state.get('db_schema', "pdsi_staging"))
    db_table_options = ["dibi2024", "dibimagang", "dibi2024_staging", "dibi2024_xlsx1"]
    current_tbl = st.session_state.get('db_table', "dibi2024")
    tbl_idx = db_table_options.index(current_tbl) if current_tbl in db_table_options else 0
    db_table = st.selectbox(
        "Nama Tabel Target:",
        options=db_table_options,
        index=tbl_idx,
        help="Target database operasional utama adalah 'dibi2024'. Pilihan 'dibimagang' disediakan khusus untuk uji coba / testing pengembang."
    )
    db_user = st.text_input("User PostgreSQL:", value=st.session_state.get('db_user', ""), placeholder="Masukkan username PostgreSQL...")
    db_password = st.text_input("Password PostgreSQL:", type="password", value=st.session_state.get('db_password', ""), placeholder="Masukkan password database...")

    # Save DB credentials in session
    st.session_state['db_host'] = db_host
    st.session_state['db_port'] = db_port
    st.session_state['db_name'] = db_name
    st.session_state['db_schema'] = db_schema
    st.session_state['db_table'] = db_table
    st.session_state['db_user'] = db_user
    st.session_state['db_password'] = db_password

    # Otomatis sinkronisasi validasi jika operator mengganti tabel target di sidebar
    if 'last_validated_table' not in st.session_state:
        st.session_state['last_validated_table'] = db_table
    elif st.session_state['last_validated_table'] != db_table:
        st.session_state['last_validated_table'] = db_table
        if 'parsed_records' in st.session_state and st.session_state['parsed_records']:
            rechecked = check_and_match_database(
                st.session_state['parsed_records'],
                host=db_host,
                port=int(db_port),
                dbname=db_name,
                user=db_user,
                password=db_password,
                schema=db_schema,
                table=db_table,
                current_operator=current_operator
            )
            for r in rechecked:
                r['wewenang_magang'] = get_magang_permission_tag(r, is_admin_mode=is_admin_mode)
                r['pilih'] = is_default_dibi_disaster(r, is_admin_mode=is_admin_mode)
            st.session_state['parsed_records'] = rechecked
            st.session_state['editor_key_idx'] = st.session_state.get('editor_key_idx', 0) + 1
            st.rerun()

    if st.button("Uji Koneksi Basis Data", use_container_width=True):
        with st.spinner("Menguji koneksi ke PostgreSQL PostGIS..."):
            is_ok, msg = test_connection(
                host=db_host,
                port=int(db_port),
                dbname=db_name,
                user=db_user,
                password=db_password,
                timeout=4
            )
            if is_ok:
                st.success(msg)
            else:
                st.error(msg)

    st.divider()
    st.markdown(f"""
        <div style="background: #f8fafc; border: 1px solid #cbd5e1; border-radius: 8px; padding: 12px 16px; margin-bottom: 10px;">
            <b style="color: #0f172a; font-size: 13px;">Aturan Audit Trail Operator:</b>
            <div style="font-size: 12px; color: #475569; margin-top: 5px; line-height: 1.5;">
                • <b>created_by</b>: Penginput pertama kali ke database (data baru = <code>{current_operator or 'operator'}</code>; data update = mempertahankan pembuat awal di DB).<br/>
                • <b>modified_by</b>: Operator yang melakukan update saat ini (<code>{current_operator or 'operator'}</code>).<br/>
                • <i>Nama petugas di logbook pusdalops daerah tidak masuk ke database.</i>
            </div>
        </div>
    """, unsafe_allow_html=True)

# ---------------------------------------------------------
# ---------------------------------------------------------
# Step 1: Input Logbook & Ekstraksi Data
# ---------------------------------------------------------
st.markdown("""
<div style="background: white; border: 1px solid #e2e8f0; border-radius: 12px; padding: 18px 22px; margin-bottom: 20px;">
    <div class="pipeline-step-badge">TAHAP 1 & 2</div>
    <h3 style="margin: 8px 0 4px 0; color: #0f172a;">Input Dokumen Logbook & Ekstraksi Data</h3>
    <p style="font-size: 13.5px; color: #64748b; margin: 0;">
        Ekstraksi otomatis logbook harian bencana BNPB secara instan, presisi, dan offline. Data narasi, wilayah, dampak, dan status pembaruan dibaca secara terstruktur.
    </p>
</div>
""", unsafe_allow_html=True)

tab_upload, tab_sample, tab_tutorial = st.tabs([
    "Unggah Dokumen Logbook (.docx)",
    "Pilih Dokumen Lokal",
    "Panduan Impor SQL & QGIS"
])

records = []
source_filename = ""

with tab_upload:
    uploaded_files = st.file_uploader(
        "Unggah file Word logbook harian bencana (.docx):",
        type=["docx"],
        accept_multiple_files=True,
        help="Mendukung banyak file sekaligus untuk dikompilasi menjadi satu DataFrame & script."
    )
    if uploaded_files:
        current_upload_signature = "|".join(f"{f.name}_{getattr(f, 'size', 0)}" for f in uploaded_files)
        if st.session_state.get('last_upload_signature') != current_upload_signature:
            st.session_state['last_upload_signature'] = current_upload_signature
            st.session_state.pop('parsed_records', None)
            st.session_state.pop('db_upsert_result', None)

        should_extract = st.button("Proses Ekstraksi Dokumen", type="primary", key="btn_upload_start")
        if not should_extract and 'parsed_records' not in st.session_state:
            # Otomatis ekstrak jika berkas baru diunggah dan belum pernah diekstrak
            should_extract = True

        if should_extract:
            all_recs = []
            progress_bar = st.progress(0)
            status_text = st.empty()

            for u_idx, uf in enumerate(uploaded_files):
                status_text.text(f"Mengekstrak file {u_idx + 1}/{len(uploaded_files)}: {uf.name}...")
                recs = parse_docx_file(uf, default_operator=current_operator)
                for r in recs:
                    r['_source_file'] = uf.name
                    if 'pilih' not in r:
                        r['pilih'] = is_default_dibi_disaster(r, is_admin_mode=is_admin_mode)
                all_recs.extend(recs)
                progress_bar.progress(int(((u_idx + 1) / len(uploaded_files)) * 60))

            if all_recs:
                status_text.text("Membandingkan data dengan database (Pencocokan ID & Status)...")
                all_recs = check_and_match_database(
                    all_recs,
                    host=db_host,
                    port=int(db_port),
                    dbname=db_name,
                    user=db_user,
                    password=db_password,
                    schema=db_schema,
                    table=db_table,
                    current_operator=current_operator
                )
                for r in all_recs:
                    r['wewenang_magang'] = get_magang_permission_tag(r, is_admin_mode=is_admin_mode)
                    r['pilih'] = is_default_dibi_disaster(r, is_admin_mode=is_admin_mode)

            progress_bar.progress(100)
            status_text.text("Ekstraksi Logbook Selesai!")
            if all_recs:
                st.session_state['parsed_records'] = all_recs
                st.session_state['source_filename'] = f"rekap_{len(uploaded_files)}_dokumen"
                st.session_state['show_db_confirm_panel'] = False
                st.session_state.pop('db_upsert_result', None)
                records = all_recs

with tab_sample:
    local_files = [f for f in os.listdir(".") if f.endswith(".docx")]
    if local_files:
        selected_file = st.selectbox("Pilih file logbook sampel di folder proyek:", sorted(local_files))
        if st.session_state.get('last_sample_file') != selected_file:
            st.session_state['last_sample_file'] = selected_file
            st.session_state.pop('parsed_records', None)
            st.session_state.pop('db_upsert_result', None)

        if st.button("Proses Ekstraksi Dokumen", key="btn_sample", type="primary"):
            progress_bar = st.progress(0)
            status_text = st.empty()
            status_text.text(f"Sedang mengekstrak {selected_file}...")

            with open(selected_file, "rb") as f:
                recs = parse_docx_file(f, default_operator=current_operator)

            for r in recs:
                r['_source_file'] = selected_file
                if 'pilih' not in r:
                    r['pilih'] = is_default_dibi_disaster(r, is_admin_mode=is_admin_mode)

            progress_bar.progress(60)
            if recs:
                status_text.text("Membandingkan data dengan database (Pencocokan ID & Status)...")
                recs = check_and_match_database(
                    recs,
                    host=db_host,
                    port=int(db_port),
                    dbname=db_name,
                    user=db_user,
                    password=db_password,
                    schema=db_schema,
                    table=db_table,
                    current_operator=current_operator
                )
                for r in recs:
                    r['wewenang_magang'] = get_magang_permission_tag(r, is_admin_mode=is_admin_mode)
                    r['pilih'] = is_default_dibi_disaster(r, is_admin_mode=is_admin_mode)

            progress_bar.progress(100)
            status_text.text("Ekstraksi Dokumen Selesai")
            st.session_state['parsed_records'] = recs
            st.session_state['source_filename'] = os.path.splitext(selected_file)[0]
            st.session_state['show_db_confirm_panel'] = False
            st.session_state.pop('db_upsert_result', None)
            records = recs
    else:
        st.info("Tidak ada file .docx di folder ini.")

def render_tutorial_steps(steps):
    """Render daftar langkah panduan dengan layout kartu bernomor."""
    items = []
    total = len(steps)
    for idx, (title, desc) in enumerate(steps, 1):
        num_cls = "tut-step-num final" if idx == total else "tut-step-num"
        items.append(
            f'<div class="tut-step">'
            f'<div class="{num_cls}">{idx:02d}</div>'
            f'<div><div class="tut-step-title">{title}</div><div class="tut-step-desc">{desc}</div></div>'
            f'</div>'
        )
    st.markdown(f'<div class="tut-step-list">{"".join(items)}</div>', unsafe_allow_html=True)

with tab_tutorial:
    st.markdown(
        '<div class="tut-header">'
        '<div>'
        '<div class="tut-header-title">Panduan Impor File SQL ke Database PostgreSQL / QGIS</div>'
        '<div class="tut-header-sub">Pilih salah satu metode di bawah setelah mengunduh file <code>.sql</code> (INSERT atau UPDATE) dari aplikasi ini.</div>'
        '</div>'
        '<div class="tut-meta-pills">'
        '<div class="tut-pill">Host <b>10.224.18.134:5432</b></div>'
        '<div class="tut-pill">Database <b>dibi</b></div>'
        '<div class="tut-pill">Tabel <b>pdsi_staging.dibi2024</b></div>'
        '</div>'
        '</div>',
        unsafe_allow_html=True
    )

    tut_tab1, tut_tab2, tut_tab3, tut_tab4, tut_tab5 = st.tabs([
        "1. QGIS DB Manager",
        "2. pgAdmin 4",
        "3. DBeaver / Navicat",
        "4. Terminal (psql)",
        "5. Catatan & FAQ"
    ])

    with tut_tab1:
        st.markdown('<div class="tut-intro">Cocok digunakan jika project QGIS (<code>input_dibi_magang</code>) sudah terbuka, karena layer <code>dibi2024</code> bisa langsung di-refresh di aplikasi yang sama.</div>', unsafe_allow_html=True)
        render_tutorial_steps([
            ("Buka project di QGIS", "Jalankan <b>QGIS</b> lalu buka project <code>input_dibi_magang</code>."),
            ("Masuk ke DB Manager", "Pada menu bar atas, pilih <b>Database</b> &rarr; <b>DB Manager...</b> (atau klik ikon silinder database di toolbar)."),
            ("Pilih koneksi database", "Di panel kiri DB Manager, buka <b>PostGIS</b> lalu klik koneksi <code>tanggap_darurat</code> (<code>10.224.18.134</code>)."),
            ("Buka SQL Window", "Klik ikon <b>SQL Window</b> (lembar kertas dengan kunci pas) atau tekan <kbd>F2</kbd>."),
            (
                "Masukkan isi file SQL",
                '<div class="tut-split">'
                '<div class="tut-option-box"><div class="tut-option-label">Opsi A — Buka File Langsung</div>Klik ikon <b>Open File</b> di toolbar SQL Window, lalu pilih file <code>.sql</code> yang sudah diunduh.</div>'
                '<div class="tut-option-box"><div class="tut-option-label">Opsi B — Copy-Paste</div>Buka file <code>.sql</code> di Notepad, tekan <kbd>Ctrl</kbd> + <kbd>A</kbd> lalu <kbd>Ctrl</kbd> + <kbd>C</kbd>, kemudian tempel ke SQL Window (<kbd>Ctrl</kbd> + <kbd>V</kbd>).</div>'
                '</div>'
            ),
            ("Jalankan query", "Klik tombol <b>Execute</b> atau tekan <kbd>F5</kbd>, lalu pastikan bagian status bawah menampilkan <code>Query returned successfully</code>."),
            ("Refresh layer di QGIS", "Tutup DB Manager, klik kanan layer <code>dibi2024</code> di panel <b>Layers</b> &rarr; <b>Open Attribute Table</b>, lalu tekan <kbd>F5</kbd> untuk melihat data terbaru."),
        ])

    with tut_tab2:
        st.markdown('<div class="tut-intro">Alternatif menggunakan antarmuka resmi PostgreSQL (pgAdmin 4).</div>', unsafe_allow_html=True)
        render_tutorial_steps([
            ("Buka pgAdmin 4", "Jalankan aplikasi <b>pgAdmin 4</b> di komputer Anda."),
            ("Hubungkan ke database dibi", "Di panel <b>Browser</b> kiri, buka <b>Servers</b> &rarr; server PostgreSQL DIBI (<b>Host:</b> <code>10.224.18.134</code>, <b>Port:</b> <code>5432</code>, <b>User:</b> <code>&lt;username_anda&gt;</code>), lalu buka <b>Databases</b> &rarr; <code>dibi</code>."),
            ("Buka Query Tool", "Klik kanan pada database <code>dibi</code> &rarr; <b>Query Tool</b> (atau lewat menu <b>Tools</b> &rarr; <b>Query Tool</b>)."),
            ("Muat dan jalankan file SQL", "Klik ikon <b>Open File</b> (<kbd>Ctrl</kbd> + <kbd>O</kbd>), pilih file <code>.sql</code> hasil unduhan, lalu klik <b>Execute / Refresh</b> (<kbd>F5</kbd>)."),
            ("Verifikasi dan refresh QGIS", "Pastikan panel <b>Messages</b> di bawah menampilkan <code>Query returned successfully</code> dan <code>COMMIT</code>, lalu refresh layer <code>dibi2024</code> di QGIS."),
        ])

    with tut_tab3:
        st.markdown('<div class="tut-intro">Untuk pengguna database client universal seperti DBeaver atau Navicat.</div>', unsafe_allow_html=True)
        render_tutorial_steps([
            ("Aktifkan koneksi database", "Buka <b>DBeaver</b> dan pastikan koneksi ke database <code>dibi</code> sudah terhubung."),
            ("Buka SQL Script baru", "Tekan <kbd>Ctrl</kbd> + <kbd>]</kbd> atau pilih menu <b>SQL Editor</b> &rarr; <b>New SQL Script</b>."),
            ("Masukkan file SQL", "Buka file <code>.sql</code> atau tempel seluruh isinya ke dalam editor."),
            ("Eksekusi seluruh script", "Tekan <kbd>Alt</kbd> + <kbd>X</kbd> (Execute SQL Script) dan pastikan log eksekusi selesai sampai <code>COMMIT;</code> tanpa error."),
        ])

    with tut_tab4:
        st.markdown('<div class="tut-intro">Metode cepat langsung dari Command Prompt atau PowerShell tanpa membuka aplikasi GUI.</div>', unsafe_allow_html=True)
        render_tutorial_steps([
            ("Buka terminal", "Buka <b>Command Prompt (CMD)</b> atau <b>PowerShell</b>."),
            ("Pindah ke folder file SQL", "Arahkan direktori ke lokasi file <code>.sql</code> disimpan (misalnya folder <code>Downloads</code>)."),
            ("Jalankan perintah psql", "Salin perintah di bawah, ganti <code>&lt;username_anda&gt;</code> dan nama file sesuai file yang diunduh, lalu masukkan password saat diminta."),
            ("Cek konfirmasi transaksi", "Terminal akan menampilkan <code>BEGIN</code>, daftar <code>INSERT</code>/<code>UPDATE</code>, dan ditutup dengan <code>COMMIT</code>."),
        ])
        st.code('cd "C:\\Users\\...\\Downloads"\npsql -h 10.224.18.134 -p 5432 -U <username_anda> -d dibi -f nama_file_hasil_download.sql', language="bash")

    with tut_tab5:
        st.markdown(
            '<div class="tut-faq-card">'
            '<div class="tut-faq-title">1. Mengapa file SQL selalu diawali <code>BEGIN;</code> dan diakhiri <code>COMMIT;</code>?</div>'
            '<div class="tut-step-desc">Seluruh query dibungkus dalam satu transaksi database. Jika ada satu baris yang gagal (misalnya tipe data tidak sesuai atau koneksi terputus di tengah jalan), PostgreSQL otomatis membatalkan seluruh perubahan (<code>ROLLBACK</code>) sehingga data tidak masuk sebagian.</div>'
            '</div>',
            unsafe_allow_html=True
        )
        st.code("BEGIN;\n-- Query INSERT atau UPDATE\nCOMMIT;", language="sql")
        st.markdown(
            '<div class="tut-faq-card">'
            '<div class="tut-faq-title">2. Perbedaan tiga tombol download SQL</div>'
            '<div class="tut-step-desc" style="display: flex; flex-direction: column; gap: 6px; margin-top: 6px;">'
            '<div><span class="tut-badge tut-badge-ins">SQL INSERT</span> Khusus kejadian baru yang belum pernah tercatat di database.</div>'
            '<div><span class="tut-badge tut-badge-upd">SQL UPDATE</span> Khusus pemutakhiran data kejadian sebelumnya (memperbarui jumlah korban, dampak, dan kondisi mutakhir berdasarkan wilayah dan tanggal kejadian).</div>'
            '<div><span class="tut-badge tut-badge-all">SQL LENGKAP</span> Gabungan <code>INSERT</code> dan <code>UPDATE</code> sekaligus dalam satu file transaksi.</div>'
            '</div>'
            '</div>'
            '<div class="tut-faq-card">'
            '<div class="tut-faq-title">3. Data belum muncul di QGIS setelah impor</div>'
            '<div class="tut-step-desc">Klik kanan layer <code>dibi2024</code> di panel <b>Layers</b> &rarr; <b>Update / Refresh</b> (atau buka Attribute Table lalu tekan <kbd>F5</kbd>). QGIS membaca tabel PostgreSQL secara langsung sehingga tidak perlu restart aplikasi.</div>'
            '</div>',
            unsafe_allow_html=True
        )

# ---------------------------------------------------------
# State Management
# ---------------------------------------------------------
if not records and 'parsed_records' in st.session_state and st.session_state['parsed_records']:
    records = st.session_state['parsed_records']
    source_filename = st.session_state.get('source_filename', 'rekap_bencana')
elif records:
    st.session_state['parsed_records'] = records
    st.session_state['source_filename'] = source_filename

# ---------------------------------------------------------
# Step 3 & 4: Pandas DataFrame & Review Datanya Dulu
# ---------------------------------------------------------
if records:
    # Synchronize created_by and modified_by and enrich with full 174 DIBI schema columns
    for r in records:
        enrich_record_with_dibi_schema(r, default_operator=current_operator)
        r['modified_by'] = current_operator or 'operator'
        if r.get('status_tipe') == 'UPDATE' and r.get('db_created_by'):
            r['created_by'] = r['db_created_by']
        elif not r.get('created_by') or r.get('created_by') == 'operator':
            r['created_by'] = current_operator or 'operator'

    # Data kejadian tetap mempertahankan urutan asli dari tabel logbook (No. 1 s.d. N)

    for r in records:
        r['wewenang_magang'] = get_magang_permission_tag(r, is_admin_mode=is_admin_mode)

    total_records = len(records)
    total_baru = sum(1 for r in records if r.get('status_tipe') == 'BARU')
    total_update = sum(1 for r in records if r.get('status_tipe') == 'UPDATE')
    total_bencana = sum(1 for r in records if r.get('is_bencana', False))
    total_non_bencana = total_records - total_bencana
    
    total_meninggal = sum(r.get('meninggal', 0) for r in records)
    total_mengungsi = sum(r.get('mengungsi_', 0) for r in records)
    total_terdampak = sum(r.get('menderita_', 0) for r in records)
    total_rumah = sum((r.get('rumah_rusak_berat', 0) + r.get('rumah_rusak_sedang', 0) + r.get('rumah_rusak_ringan', 0) + r.get('rumah_trdm', 0)) for r in records)

    siap_baru = sum(1 for r in records if "Boleh Input" in r.get('wewenang_magang', ''))
    siap_update = sum(1 for r in records if "Boleh Update" in r.get('wewenang_magang', ''))
    total_siap = siap_baru + siap_update
    total_kuning = sum(1 for r in records if "Konfirmasi" in r.get('wewenang_magang', ''))
    total_duplikat_db = sum(1 for r in records if r.get('is_duplicate_in_db') or "Sudah Ada di DB" in r.get('wewenang_magang', ''))
    total_dilewati = sum(1 for r in records if "Dilewati" in r.get('wewenang_magang', '') and "Sudah Ada di DB" not in r.get('wewenang_magang', ''))

    dilewati_tgl = sum(1 for r in records if "< Mei 2026" in r.get('wewenang_magang', ''))
    dilewati_karhutla = sum(1 for r in records if "Karhutla Besar" in r.get('wewenang_magang', ''))
    dilewati_gempa = sum(1 for r in records if "Gempa NTT" in r.get('wewenang_magang', ''))
    matched_db = sum(1 for r in records if r.get('db_exists', False))

    st.markdown(textwrap.dedent(f"""
        <div style="background: #ffffff; border: 1px solid #d5dce4; border-left: 3px solid #1b365d; padding: 12px 18px; border-radius: 6px; margin: 14px 0 10px 0; display: flex; align-items: center; justify-content: space-between;">
            <div>
                <div style="font-size: 15px; font-weight: 700; color: #111827;">
                    Dataframe Hasil Ekstraksi & Pemetaan: {total_records} Kejadian Bencana
                </div>
                <div style="font-size: 12.5px; color: #475569; margin-top: 2px;">
                    Teridentifikasi <b>{total_baru} Laporan Baru (INSERT)</b> dan <b>{total_update} Pembaruan Data (UPDATE)</b> | Ambang Batas: <b>{total_bencana} Memenuhi Bencana (Perka 7/2023)</b>, <b>{total_non_bencana} Di Bawah Ambang</b>.
                </div>
            </div>
            <div style="font-size: 11px; font-weight: 700; background: #eef2f7; color: #1b365d; border: 1px solid #cbd5e1; padding: 4px 12px; border-radius: 4px; white-space: nowrap;">
                DATA SIAP DIPROSES
            </div>
        </div>
    """).strip(), unsafe_allow_html=True)

    # Metric Cards (2 Baris Seimbang: Alur Pemetaan, Ambang Batas & Akumulasi Dampak)
    m_row1_col1, m_row1_col2, m_row1_col3, m_row1_col4 = st.columns(4)
    m_row1_col1.metric("Total Kejadian Logbook", f"{total_records} Kejadian", help=f"Terdiri dari {total_baru} Laporan Baru (INSERT) dan {total_update} Pembaruan Data (UPDATE)")
    m_row1_col2.metric("Ambang Batas Perka 7/2023", f"{total_bencana} Bencana", help=f"Parameter Is Bencana: {total_bencana} kejadian memenuhi kriteria ambang batas bencana, {total_non_bencana} di bawah ambang batas (is_bencana=False)")
    m_row1_col3.metric("Wewenang Siap Diproses", f"{total_siap} Kejadian", help=f"Kejadian wewenang operator: {siap_baru} Baru (INSERT) dan {siap_update} Pembaruan (UPDATE)")
    m_row1_col4.metric("Kejadian Dilewati", f"{total_dilewati} Kejadian", help=f"Rincian: {dilewati_tgl} Tanggal < Mei 2026, {dilewati_karhutla} Karhutla Besar Nasional, {dilewati_gempa} Gempa NTT")

    m_row2_col1, m_row2_col2, m_row2_col3 = st.columns(3)
    m_row2_col1.metric("Korban Meninggal / Hilang", f"{total_meninggal:,} jiwa")
    m_row2_col2.metric("Warga Mengungsi / Terdampak", f"{total_mengungsi:,} jiwa", help=f"Total Pengungsi: {total_mengungsi:,} jiwa | Total Terdampak/Menderita: {total_terdampak:,} jiwa")
    m_row2_col3.metric("Kerusakan Rumah", f"{total_rumah:,} unit", help="Akumulasi Rumah Rusak Berat, Sedang, Ringan, dan Terendam")

    # Panel Matriks Pemetaan Status (Jelas, Transparan & Konsisten)
    matrix_html = f"""
    <div style="background: #ffffff; border: 1px solid #d5dce4; border-radius: 6px; padding: 14px 18px; margin: 12px 0 16px 0;">
        <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px;">
            <span style="font-size: 13.5px; font-weight: 700; color: #111827;">Matriks Pemetaan Status Kejadian Bencana</span>
            <span style="font-size: 11px; font-weight: 700; background: #f1f5f9; color: #475569; padding: 3px 8px; border-radius: 4px;">STANDAR AUDIT PUSDATIN</span>
        </div>
        <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 12px;">
            <div style="background: #f0fdf4; border: 1px solid #bbf7d0; border-radius: 6px; padding: 10px 14px;">
                <div style="font-size: 11px; font-weight: 700; color: #166534; text-transform: uppercase; display: flex; align-items: center; gap: 6px;"><span style="width:8px; height:8px; border-radius:2px; background:#16a34a; display:inline-block;"></span>Boleh Input (Baru)</div>
                <div style="font-size: 18px; font-weight: 700; color: #15803d; margin: 2px 0;">{siap_baru} Kejadian</div>
                <div style="font-size: 11.5px; color: #166534;">Bencana baru (&ge; Mei 2026) siap di-INSERT ke DB</div>
            </div>
            <div style="background: #fff7ed; border: 1px solid #fed7aa; border-radius: 6px; padding: 10px 14px;">
                <div style="font-size: 11px; font-weight: 700; color: #9a3412; text-transform: uppercase; display: flex; align-items: center; gap: 6px;"><span style="width:8px; height:8px; border-radius:2px; background:#ea580c; display:inline-block;"></span>Boleh Update (Pembaruan)</div>
                <div style="font-size: 18px; font-weight: 700; color: #c2410c; margin: 2px 0;">{siap_update} Kejadian</div>
                <div style="font-size: 11.5px; color: #9a3412;">Pembaruan data logbook yang cocok / siap sinkron</div>
            </div>
            <div style="background: #fffde7; border: 1px solid #fef08a; border-radius: 6px; padding: 10px 14px;">
                <div style="font-size: 11px; font-weight: 700; color: #a16207; text-transform: uppercase; display: flex; align-items: center; gap: 6px;"><span style="width:8px; height:8px; border-radius:2px; background:#ca8a04; display:inline-block;"></span>Konfirmasi Staf</div>
                <div style="font-size: 18px; font-weight: 700; color: #b45309; margin: 2px 0;">{total_kuning} Kejadian</div>
                <div style="font-size: 11.5px; color: #a16207;">Kawasan Way Kambas / Konservasi</div>
            </div>
            <div style="background: #fef2f2; border: 1px solid #fecaca; border-radius: 6px; padding: 10px 14px;">
                <div style="font-size: 11px; font-weight: 700; color: #991b1b; text-transform: uppercase; display: flex; align-items: center; gap: 6px;"><span style="width:8px; height:8px; border-radius:2px; background:#dc2626; display:inline-block;"></span>Dilewati (Non-Wewenang)</div>
                <div style="font-size: 18px; font-weight: 700; color: #dc2626; margin: 2px 0;">{total_dilewati} Kejadian</div>
                <div style="font-size: 11.5px; color: #b91c1c;">{dilewati_tgl} &lt; Mei 2026 • {dilewati_karhutla} Karhutla Besar • {dilewati_gempa} Gempa NTT</div>
            </div>
            {f'''<div style="background: #f5f3ff; border: 1px solid #ddd6fe; border-radius: 6px; padding: 10px 14px;">
                <div style="font-size: 11px; font-weight: 700; color: #5b21b6; text-transform: uppercase; display: flex; align-items: center; gap: 6px;"><span style="width:8px; height:8px; border-radius:2px; background:#7c3aed; display:inline-block;"></span>Sudah Ada di DB</div>
                <div style="font-size: 18px; font-weight: 700; color: #6d28d9; margin: 2px 0;">{total_duplikat_db} Kejadian</div>
                <div style="font-size: 11.5px; color: #5b21b6;">Tercatat di {db_table} (dilewati agar tidak duplikat)</div>
            </div>''' if total_duplikat_db > 0 else ''}
        </div>
    </div>
    """
    st.markdown("\n".join(line.strip() for line in matrix_html.splitlines() if line.strip()), unsafe_allow_html=True)

    # Baris Aksi Validasi ke Database
    bar_col1, bar_col2 = st.columns([7.2, 2.8])
    with bar_col1:
        if not is_admin_mode:
            banner_raw = f"""
            <div style="background: #ffffff; border: 1px solid #e2e8f0; border-left: 4px solid #16a34a; border-radius: 6px; padding: 10px 16px; display: flex; align-items: center; justify-content: space-between; gap: 10px; min-height: 44px;">
                <div style="font-size: 12.5px; color: #166534; line-height: 1.5;">
                    <b>Status Wewenang Operator:</b> Total <b>{total_siap} kejadian siap diproses</b> ({siap_baru} Baru, {siap_update} Update). Sebanyak <b>{total_dilewati} kejadian dilewati</b> secara otomatis.
                </div>
                <div style="font-size: 11px; background: #dcfce7; color: #166534; padding: 3px 10px; border-radius: 4px; font-weight: 700; white-space: nowrap;">
                    FILTER AKTIF
                </div>
            </div>
            """
            st.markdown("\n".join(line.strip() for line in banner_raw.splitlines() if line.strip()), unsafe_allow_html=True)
        else:
            banner_raw = f"""
            <div style="background: #ffffff; border: 1px solid #e2e8f0; border-left: 4px solid #0284c7; border-radius: 6px; padding: 10px 16px; display: flex; align-items: center; justify-content: space-between; gap: 10px; min-height: 44px;">
                <div style="font-size: 12.5px; color: #0369a1; line-height: 1.5;">
                    <b>Status Akses Pegawai:</b> Akses penuh ke seluruh <b>{len(records)} kejadian bencana</b> ({siap_baru} Baru, {siap_update} Update).
                </div>
                <div style="font-size: 11px; background: #e0f2fe; color: #0284c7; padding: 3px 10px; border-radius: 4px; font-weight: 700; white-space: nowrap;">
                    AKSES PENUH
                </div>
            </div>
            """
            st.markdown("\n".join(line.strip() for line in banner_raw.splitlines() if line.strip()), unsafe_allow_html=True)

    with bar_col2:
        if st.button("Validasi ke Database", use_container_width=True, help=f"Jalankan verifikasi Acuan Kedua: hubungkan ke tabel target '{db_table}' dan periksa riwayat kejadian berstatus Update."):
            with st.spinner("Menghubungkan ke PostgreSQL dan memvalidasi riwayat database..."):
                rechecked = check_and_match_database(
                    records,
                    host=db_host,
                    port=int(db_port),
                    dbname=db_name,
                    user=db_user,
                    password=db_password,
                    schema=db_schema,
                    table=db_table,
                    current_operator=current_operator
                )
                for r in rechecked:
                    r['wewenang_magang'] = get_magang_permission_tag(r, is_admin_mode=is_admin_mode)
                    r['pilih'] = is_default_dibi_disaster(r, is_admin_mode=is_admin_mode)
                st.session_state['parsed_records'] = rechecked
                st.session_state['editor_key_idx'] = st.session_state.get('editor_key_idx', 0) + 1
                st.success("Verifikasi Acuan Database selesai! Status tabel telah diperbarui.")
                st.rerun()

    # Baris Filter Dataframe
    if is_admin_mode:
        filter_options = [
            f"Semua ({len(records)})",
            f"Sudah Ada di DB ({total_duplikat_db})",
            f"Memenuhi Ambang Batas ({total_bencana})",
            f"Di Bawah Ambang Batas ({total_non_bencana})",
            f"Baru ({siap_baru})",
            f"Update ({siap_update})"
        ]
    else:
        filter_options = [
            f"Semua ({len(records)})",
            f"Wewenang Magang ({total_siap})",
            f"Perlu Konfirmasi ({total_kuning})",
            f"Dilewati Non-Wewenang ({total_dilewati})",
            f"Sudah Ada di DB ({total_duplikat_db})",
            f"Memenuhi Ambang Batas ({total_bencana})",
            f"Di Bawah Ambang Batas ({total_non_bencana})",
            f"Baru ({siap_baru})",
            f"Update ({siap_update})"
        ]

    filter_status = st.radio(
        "Filter Tampilan Dataframe:",
        options=filter_options,
        horizontal=True
    )

    # Filtered Records
    if filter_status.startswith("Wewenang Magang"):
        filtered_records = [r for r in records if "Boleh" in r.get('wewenang_magang', '')]
    elif filter_status.startswith("Perlu Konfirmasi"):
        filtered_records = [r for r in records if "Konfirmasi" in r.get('wewenang_magang', '')]
    elif filter_status.startswith("Sudah Ada di DB"):
        filtered_records = [r for r in records if r.get('is_duplicate_in_db') or "Sudah Ada di DB" in r.get('wewenang_magang', '')]
    elif filter_status.startswith("Dilewati"):
        filtered_records = [r for r in records if "Dilewati" in r.get('wewenang_magang', '') and "Sudah Ada di DB" not in r.get('wewenang_magang', '')]
    elif filter_status.startswith("Memenuhi Ambang Batas"):
        filtered_records = [r for r in records if r.get('is_bencana', False)]
    elif filter_status.startswith("Di Bawah Ambang Batas"):
        filtered_records = [r for r in records if not r.get('is_bencana', False)]
    elif filter_status.startswith("Baru"):
        filtered_records = [r for r in records if "Boleh Input" in r.get('wewenang_magang', '') or (is_admin_mode and r.get('status_tipe') == 'BARU')]
    elif filter_status.startswith("Update"):
        filtered_records = [r for r in records if "Boleh Update" in r.get('wewenang_magang', '') or (is_admin_mode and r.get('status_tipe') == 'UPDATE')]
    else:
        filtered_records = records

    role_badge_class = "role-admin" if is_admin_mode else "role-magang"
    role_badge_text = "Pegawai Pusdatin (Akses Penuh)" if is_admin_mode else "Anak Magang (Wewenang Terbatas)"
    role_title = "Wewenang Pegawai Pusdatin" if is_admin_mode else "Wewenang Anak Magang"

    target_badge_class = "target-badge" if db_table == "dibi2024" else "target-test-badge"
    target_badge_text = "Target: dibi2024" if db_table == "dibi2024" else f"Uji Coba: {db_table}"

    if is_admin_mode:
        role_items_html = """
<li><b>Rentang Waktu:</b> Akses penuh ke seluruh rentang bulan (Januari s.d. Desember).</li>
<li><b>Skala Bencana:</b> Berwenang memproses Karhutla skala besar nasional & Gempa NTT.</li>
<li><b>Validasi Database:</b> Sinkronisasi riwayat kejadian dengan tabel target.</li>
"""
    else:
        role_items_html = """
<li><b>Rentang Waktu:</b> Khusus kejadian <b>mulai Mei 2026 ke atas</b> (&ge; Mei 2026).</li>
<li><b>Bencana Nasional Besar:</b> Otomatis dilewati (Karhutla ribuan Ha & Gempa NTT).</li>
<li><b>Karhutla Lokal/Kecil:</b> Tetap <b>diperbolehkan untuk diisi</b> (Luwu, Bombana, Serang, dll).</li>
"""

    policy_raw_html = f"""
<div class="bnpb-policy-panel">
    <div class="bnpb-policy-header">
        <div class="bnpb-policy-title-wrap">
            <div>
                <div class="bnpb-policy-title">Panduan Aturan Logbook & Hak Akses Operator</div>
                <div class="bnpb-policy-subtitle">Ringkasan kebijakan validasi dua acuan (UPSERT), filter wewenang kejadian, dan konversi data</div>
            </div>
        </div>
        <div class="bnpb-policy-badges">
            <span class="policy-badge {role_badge_class}">{role_badge_text}</span>
            <span class="policy-badge {target_badge_class}">{target_badge_text}</span>
        </div>
    </div>
    <div class="bnpb-policy-grid">
        <div class="bnpb-policy-card policy-card-role">
            <div class="policy-card-header">
                <span class="policy-card-title">{role_title}</span>
            </div>
            <ul class="policy-card-list">
                {role_items_html}
            </ul>
        </div>
        <div class="bnpb-policy-card policy-card-upsert">
            <div class="policy-card-header">
                <span class="policy-card-title">Aturan Dua Acuan (UPSERT)</span>
            </div>
            <ul class="policy-card-list">
                <li><b>Acuan 1 (Logbook):</b> Kata <i>'Update'</i> atau warna &rarr; <span class="tag-update">UPDATE</span>. Selain itu &rarr; <span class="tag-baru">BARU (INSERT)</span>.</li>
                <li><b>Acuan 2 (Database):</b> Ada di DB &rarr; <b>UPDATE</b> baris asli. Belum ada &rarr; <b>Dilewati</b> &amp; <span style="color:#dc2626; font-weight:700;">Dilarang Tambah Baru</span>.</li>
                <li><b>Revisi Hari ke-1:</b> Tanggal dekat (0–2 hari) &amp; belum ada di DB &rarr; Dialihkan ke <b>BARU (INSERT)</b>.</li>
            </ul>
        </div>
        <div class="bnpb-policy-card policy-card-data">
            <div class="policy-card-header">
                <span class="policy-card-title">Standar Data &amp; Dokumentasi</span>
            </div>
            <ul class="policy-card-list">
                <li><b>Target Database:</b> Operasional mutlak ke <b>dibi2024</b> (tabel <i>dibimagang</i> hanya untuk uji coba).</li>
                <li><b>Rumus Korban:</b> Jika hanya tertulis KK &rarr; <b>1 KK = 5 Jiwa</b> (jika ada data jiwa eksplisit, gunakan angka jiwa).</li>
                <li><b>Link Dokumentasi:</b> Diambil dari seksi <i>Kondisi Mutakhir</i> tanpa mendobel link saat update.</li>
            </ul>
        </div>
    </div>
</div>
"""
    clean_policy_html = "\n".join(line.strip() for line in policy_raw_html.splitlines() if line.strip())
    st.markdown(clean_policy_html, unsafe_allow_html=True)

    st.markdown(textwrap.dedent("""
        <div style="background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 6px; padding: 12px 18px; margin-bottom: 12px; display: flex; align-items: center; justify-content: space-between;">
            <div>
                <b style="color: #0f172a; font-size: 13.5px;">Struktur Skema Basis Data DIBI PostGIS (174 Kolom):</b>
                <div style="font-size: 12px; color: #475569; margin-top: 2px;">
                    Database <code>pdsi_staging.dibi2024</code> memiliki <b>174 kolom</b> mencakup identitas, korban demografis, fasilitas umum, lahan/pertanian, infrastruktur, taksiran kerugian, narasi, dan audit trail.
                </div>
            </div>
            <div style="font-size: 11px; font-weight: 700; background: #e0f2fe; color: #0369a1; padding: 4px 10px; border-radius: 4px; white-space: nowrap;">
                174 KOLOM TERPETAKAN
            </div>
        </div>
    """).strip(), unsafe_allow_html=True)

    # Column View Mode Selector
    st.markdown("##### Pilihan Tampilan Kolom Tabel:")
    col_view_opt = st.radio(
        "Pilih Kategori Tampilan Kolom Tabel:",
        options=[
            "Ringkasan Logbook & Pemetaan (~38 Kolom)",
            "Semua 174 Kolom Basis Data DIBI",
            "Kluster Korban Jiwa (~32 Kolom)",
            "Kerusakan & Fasum (~35 Kolom)",
            "Lahan & Pertanian (~28 Kolom)",
            "Kustomisasi Kolom"
        ],
        horizontal=True,
        index=0  # Default: Ringkasan logbook & pemetaan yang bersih dan informatif
    )

    if col_view_opt.startswith("Semua 174"):
        pinned = ['pilih', 'is_bencana', 'alasan_ambang_batas', 'wewenang_magang', 'status_tipe', 'detection_reason', 'diff_summary']
        display_cols = pinned + [c for c in DIBI_ALL_COLUMNS if c not in pinned and c != 'no']
    elif "Ringkasan" in col_view_opt or "Terisi" in col_view_opt or "Logbook" in col_view_opt:
        display_cols = [
            'pilih', 'is_bencana', 'alasan_ambang_batas', 'wewenang_magang', 'status_tipe', 'detection_reason', 'diff_summary', 'id', 'nama_kejadian', 'kode_bencana', 'jenis_bencana', 'dt', 'jam',
            'provinsi', 'nama_kabupaten', 'kab_kota', 'id_sdi', 'kecamatan', 'desa',
            'meninggal', 'hilang_', 'luka_sakit_', 'luka_berat', 'luka_ringan', 'mengungsi_', 'menderita_',
            'rumah_rusak_berat', 'rumah_rusak_sedang', 'rumah_rusak_ringan', 'rumah_trdm',
            'kantor_rusak_berat', 'kantor_rusak_ringan', 'jembatan_rusak_berat', 'lahan_hektar', 'sawah_hektar',
            'kronologis', 'deskripsi', 'upaya_', 'status_', 'kondisi_mutakhir',
            'sumber_daya_manusia', 'logistik', 'sumber', 'link_dokumentasi',
            'created_by', 'modified_by'
        ]
    elif "Kluster Korban" in col_view_opt:
        display_cols = [
            'pilih', 'is_bencana', 'alasan_ambang_batas', 'wewenang_magang', 'nama_kejadian', 'nama_kabupaten', 'dt',
            'meninggal', 'anak_meninggal_laki', 'anak_meninggal_perempuan', 'anak_meninggal',
            'dewasa_meninggal_laki', 'dewasa_meninggal_perempuan', 'dewasa_meninggal',
            'lansia_meninggal_laki', 'lansia_meninggal_perempuan', 'lansia_meninggal',
            'hilang_', 'anak_hilang_laki', 'anak_hilang_perempuan', 'anak_hilang_',
            'dewasa_hilang_laki', 'dewasa_hilang_perempuan', 'dewasa_hilang_',
            'lansia_hilang_laki', 'lansia_hilang_perempuan', 'lansia_hilang_',
            'luka_sakit_', 'anak_terluka_sakit_', 'dewasa_terluka_sakit_', 'lansia_terluka_sakit_',
            'mengungsi_', 'anak_mengungsi_', 'dewasa_mengungsi_', 'lansia_mengungsi_',
            'menderita_', 'anak_menderita_', 'dewasa_menderita_', 'lansia_menderita_'
        ]
    elif "Kerusakan" in col_view_opt:
        display_cols = [
            'pilih', 'is_bencana', 'alasan_ambang_batas', 'wewenang_magang', 'nama_kejadian', 'nama_kabupaten', 'dt',
            'rumah_rusak_berat', 'rumah_rusak_sedang', 'rumah_rusak_ringan', 'rumah_trdm', 'taksiran_kerugian_rumah',
            'pendidikan_rusak_berat', 'pendidikan_rusak_sedang', 'pendidikan_rusak_ringan', 'pendidikan_terendam', 'taksiran_kerugian_pendidikan',
            'rumah_ibadat_rusak_berat', 'rumah_ibadat_rusak_sedang', 'rumah_ibadat_rusak_ringan', 'rumah_ibadat_terendam', 'taksiran_kerugian_rumah_ibadat',
            'fasyankes_rusak_berat', 'fasyankes_rusak_sedang', 'fasyankes_rusak_ringan', 'fasyankes_terendam', 'taksiran_kerugian_fasyankes',
            'kantor_rusak_berat', 'kantor_rusak_sedang', 'kantor_rusak_ringan', 'kantor_terendam', 'taksiran_kerugian_kantor',
            'pasar_rusak_berat', 'pasar_rusak_sedang', 'pasar_rusak_ringan', 'pasar_terendam', 'taksiran_kerugian_pasar',
            'kios_ruko_rusak_berat', 'kios_ruko_rusak_sedang', 'kios_ruko_rusak_ringan', 'kios_ruko_terendam', 'taksiran_kerugian_kios_ruko',
            'pabrik_rusak_berat', 'pabrik_rusak_sedang', 'pabrik_rusak_ringan', 'fasum_rusak_berat', 'fasum_rusak_sedang', 'fasum_rusak_ringan'
        ]
    elif "Lahan" in col_view_opt:
        display_cols = [
            'pilih', 'is_bencana', 'alasan_ambang_batas', 'wewenang_magang', 'nama_kejadian', 'nama_kabupaten', 'dt',
            'sawah_hektar', 'taksiran_kerugian_swh',
            'lahan_hektar', 'taksiran_kerugian_lahan',
            'kebun_hektar', 'taksiran_kerugian_kebun',
            'hutan_hektar', 'taksiran_kerugian_htn',
            'kolam_hektar', 'taksiran_kerugian_klm',
            'jalan_m', 'taksiran_kerugian_jln',
            'jembatan_rusak_berat', 'jembatan_rusak_sedang', 'jembatan_rusak_ringan', 'jembatan_terendam', 'taksiran_kerugian_jembatan',
            'jaringan_air_bersih_minum', 'jaringan_listrik_dan_lampu_penerangan', 'jaringan_telekomunikasi', 'jaringan_irigasi', 'jaringan_transportasi', 'jaringan_pengisian_bahan_bakar_umum'
        ]
    else:
        all_avail = ['pilih', 'is_bencana', 'alasan_ambang_batas', 'wewenang_magang', 'status_tipe', 'detection_reason', 'diff_summary', 'id', 'nama_kejadian', 'dt', 'jam', 'nama_kabupaten', 'provinsi'] + [c for c in DIBI_ALL_COLUMNS if c not in ['pilih', 'is_bencana', 'alasan_ambang_batas', 'wewenang_magang', 'status_tipe', 'detection_reason', 'diff_summary', 'id', 'nama_kejadian', 'dt', 'jam', 'nama_kabupaten', 'provinsi'] and c != 'no']
        custom_picks = st.multiselect(
            "Pilih kolom yang ingin ditampilkan:",
            options=all_avail,
            default=['pilih', 'is_bencana', 'alasan_ambang_batas', 'wewenang_magang', 'status_tipe', 'detection_reason', 'id', 'nama_kejadian', 'kode_bencana', 'dt', 'jam', 'nama_kabupaten', 'kecamatan', 'desa', 'meninggal', 'hilang_', 'luka_sakit_', 'mengungsi_', 'menderita_', 'rumah_rusak_berat', 'rumah_rusak_ringan', 'rumah_trdm', 'kronologis', 'deskripsi', 'upaya_', 'sumber_daya_manusia', 'logistik']
        )
        display_cols = custom_picks if custom_picks else ['pilih', 'is_bencana', 'alasan_ambang_batas', 'wewenang_magang', 'status_tipe', 'detection_reason', 'nama_kejadian']

    st.subheader(f"Review & Edit Dataframe ({len(filtered_records)} Baris | {len(display_cols)} Kolom Ditampilkan)")
    st.caption(f"Operator sesi: **{current_operator or 'Tidak disetel'}** | Kolom nomor di sisi kiri merupakan indeks utama yang sejajar selurus dengan setiap baris data.")

    for r in filtered_records:
        r['wewenang_magang'] = get_magang_permission_tag(r, is_admin_mode=is_admin_mode)
        if 'pilih' not in r or r.get('pilih') is None:
            r['pilih'] = is_default_dibi_disaster(r, is_admin_mode=is_admin_mode)

    df_data = pd.DataFrame(filtered_records)
    # Set index bernomor mulai dari 1 (atau sesuai nomor urut logbook)
    # Glide Data Grid otomatis mengunci kolom indeks ini di sisi kiri tabel sehingga tetap sejajar dan terlihat saat digeser ke kanan.
    df_data.index = [int(r.get('no')) if (r.get('no') and str(r.get('no')).strip().isdigit()) else (i + 1) for i, r in enumerate(filtered_records)]
    df_data.index.name = "No."

    for c in display_cols:
        if c not in df_data.columns:
            if c == 'pilih':
                df_data[c] = [r.get('pilih', True) for r in filtered_records]
            elif c == 'wewenang_magang':
                df_data[c] = [r.get('wewenang_magang', '') for r in filtered_records]
            else:
                df_data[c] = None

    if 'pilih' in df_data.columns:
        df_data['pilih'] = df_data['pilih'].astype(bool)
    if 'is_bencana' in df_data.columns:
        df_data['is_bencana'] = df_data['is_bencana'].astype(bool)

    column_config_dict = {
        "_index": st.column_config.NumberColumn(
            "No.",
            help="Nomor urut kejadian dari logbook (Sejajar dan terkunci di sisi kiri tabel)",
            width="small",
            disabled=True,
            format="%d"
        ),
        "pilih": st.column_config.CheckboxColumn("Pilih / Masukkan?", help="Centang kejadian yang ingin dimasukkan ke database / file SQL.", default=True, width="small"),
        "wewenang_magang": st.column_config.TextColumn(
            "Wewenang Akses",
            help="Status hak wewenang operator:\n"
                 "• Boleh Input (Baru) = Kejadian baru wewenang magang (>= Mei 2026)\n"
                 "• Boleh Update = Kejadian pembaruan wewenang magang\n"
                 "• Dilewati (< Mei 2026) = Kejadian sebelum Mei 2026\n"
                 "• Dilewati (Karhutla Besar) = Bencana Karhutla skala besar nasional\n"
                 "• Dilewati (Gempa NTT) = Gempa bumi NTT",
            width="medium",
            disabled=True
        ),
        "status_tipe": st.column_config.SelectboxColumn("Status UPSERT", options=["BARU", "UPDATE"], width="small", help="BARU = INSERT baris baru. UPDATE = perbarui baris yang sudah ada."),
        "detection_reason": st.column_config.TextColumn(
            "Alasan Deteksi (Acuan 1 & 2)",
            help="Dasar keputusan penentuan BARU/UPDATE: String Dokumen (Acuan 1) & Validasi Database / Selisih Tanggal (Acuan 2).",
            width="large"
        ),
        "is_bencana": st.column_config.CheckboxColumn(
            "Is Bencana?",
            help="Ambang Batas Kejadian Bencana (Peraturan BNPB No. 7/2023):\n"
                 "• >= 1 orang meninggal dunia (atau hilang)\n"
                 "• >= 50 orang terkena dampak, luka-luka, atau mengungsi\n"
                 "• >= 5 unit rumah / fasilitas publik rusak\n"
                 "• >= 1 hektar lahan terdampak\n"
                 "• Permintaan Pemda untuk bantuan nasional\n"
                 "• Penetapan status keadaan darurat bencana",
            width="small"
        ),
        "alasan_ambang_batas": st.column_config.TextColumn(
            "Kriteria Ambang Batas (Perka 7/2023)",
            help="Kriteria yang mendasari apakah kejadian memenuhi ambang batas atau tidak.",
            width="large"
        ),
        "diff_summary": st.column_config.TextColumn("Ringkasan Perubahan", width="medium"),
        "id": st.column_config.TextColumn("ID Kejadian (UUID)", width="medium"),
        "nama_kejadian": st.column_config.TextColumn("Jenis Bencana", width="medium"),
        "kode_bencana": st.column_config.NumberColumn("Kode", width="small"),
        "dt": st.column_config.TextColumn("Tanggal & Jam", width="medium"),
        "jam": st.column_config.TextColumn("Waktu", width="small"),
        "nama_kabupaten": st.column_config.TextColumn("Kabupaten/Kota", width="medium"),
        "id_sdi": st.column_config.TextColumn("id_sdi", width="small"),
        "kab_kota": st.column_config.TextColumn("kab_kota", width="small"),
        "provinsi": st.column_config.TextColumn("Provinsi", width="medium"),
        "kecamatan": st.column_config.TextColumn("Kecamatan", width="medium"),
        "desa": st.column_config.TextColumn("Desa/Kelurahan", width="medium"),
        "kronologis": st.column_config.TextColumn("Kronologis", width="large"),
        "deskripsi": st.column_config.TextColumn(
            "Deskripsi Tambahan (Pohon Tumbang/Alat Berat/Akses)",
            help="Catatan lapangan atau elemen dampak yang tidak memiliki kolom khusus di database DIBI (misal: pohon tumbang, alat berat, akses jalan tertutup, pemadaman listrik).",
            width="large"
        ),
        "upaya_": st.column_config.TextColumn("Upaya Penanganan", width="large"),
        "status_": st.column_config.TextColumn("Status", width="medium"),
        "sumber_daya_manusia": st.column_config.TextColumn(
            "Sumber Daya Manusia (Pihak/Unsur Terlibat)",
            help="Instansi, personel, dan pihak yang terlibat dalam penanganan bencana (BPBD, TNI, POLRI, Basarnas, Relawan, Dinas, dll.).",
            width="large"
        ),
        "logistik": st.column_config.TextColumn(
            "Logistik (Kebutuhan & Bantuan)",
            help="Bantuan logistik dan kebutuhan mendesak yang disalurkan (sembako, tenda, matras, selimut, air bersih, dll.).",
            width="large"
        ),
        "kondisi_mutakhir": st.column_config.TextColumn("Kondisi Mutakhir", width="large"),
        "sumber": st.column_config.TextColumn("Sumber Data", width="medium"),
        "link_dokumentasi": st.column_config.TextColumn("Link Dokumentasi", width="medium"),
        "created_by": st.column_config.TextColumn("Created By", width="medium"),
        "modified_by": st.column_config.TextColumn("Modified By", width="medium"),
        "luka_berat": st.column_config.NumberColumn("Luka Berat", width="small", format="%d"),
        "luka_ringan": st.column_config.NumberColumn("Luka Ringan", width="small", format="%d"),
        "meninggal": st.column_config.NumberColumn("Meninggal", width="small", format="%d"),
        "hilang_": st.column_config.NumberColumn("Hilang", width="small", format="%d"),
        "luka_sakit_": st.column_config.NumberColumn("Luka/Sakit", width="small", format="%d"),
        "mengungsi_": st.column_config.NumberColumn("Mengungsi", width="small", format="%d"),
        "menderita_": st.column_config.NumberColumn("Menderita", width="small", format="%d"),
        "rumah_rusak_berat": st.column_config.NumberColumn("RB", width="small", format="%d"),
        "rumah_rusak_sedang": st.column_config.NumberColumn("RS", width="small", format="%d"),
        "rumah_rusak_ringan": st.column_config.NumberColumn("RR", width="small", format="%d"),
        "rumah_trdm": st.column_config.NumberColumn("Terendam", width="small", format="%d"),
        "kantor_rusak_berat": st.column_config.NumberColumn("Kantor RB", width="small", format="%d"),
        "kantor_rusak_ringan": st.column_config.NumberColumn("Kantor RR", width="small", format="%d"),
        "jembatan_rusak_berat": st.column_config.NumberColumn("Jembatan RB", width="small", format="%d"),
        "lahan_hektar": st.column_config.NumberColumn("Lahan (Ha)", width="small", format="%.2f"),
        "sawah_hektar": st.column_config.NumberColumn("Sawah (Ha)", width="small", format="%.2f"),
    }

    meta_type_map = {c['name']: c['type'] for c in DIBI_COLUMNS_META}
    for c in display_cols:
        ctype = meta_type_map.get(c, '')
        is_num = pd.api.types.is_numeric_dtype(df_data[c]) or ctype in ['integer', 'smallint', 'bigint', 'double precision', 'real']
        is_bool = pd.api.types.is_bool_dtype(df_data[c]) or ctype == 'boolean'

        # Pastikan data type series di DataFrame dan konfigurasi kolom 100% kompatibel untuk editing
        if c in column_config_dict:
            cfg = column_config_dict[c]
            cfg_type = cfg.get('type_config', {}).get('type') if isinstance(cfg, dict) else ''
            if cfg_type == 'number':
                df_data[c] = pd.to_numeric(df_data[c], errors='coerce').fillna(0)
            elif cfg_type == 'checkbox':
                df_data[c] = df_data[c].fillna(False).astype(bool)
            elif cfg_type in ['text', 'selectbox']:
                df_data[c] = df_data[c].apply(lambda v: '' if (pd.isna(v) or v is None) else str(v))
        else:
            if is_bool:
                df_data[c] = df_data[c].fillna(False).astype(bool)
                column_config_dict[c] = st.column_config.CheckboxColumn(c)
            elif is_num:
                df_data[c] = pd.to_numeric(df_data[c], errors='coerce').fillna(0)
                column_config_dict[c] = st.column_config.NumberColumn(c)
            else:
                df_data[c] = df_data[c].apply(lambda v: '' if (pd.isna(v) or v is None) else str(v))
                column_config_dict[c] = st.column_config.TextColumn(c)

    tab_cocok, tab_edit = st.tabs([
        "Tampilan Visual Pencocokan (Blok Warna)",
        "Mode Grid Editor (Interaktif / Centang Kejadian)"
    ])

    with tab_cocok:
        st.markdown(textwrap.dedent("""
            <div style="background: #ffffff; border: 1px solid #d5dce4; border-radius: 6px; padding: 10px 16px; margin-bottom: 12px; display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px;">
                <div style="font-size: 13px; font-weight: 700; color: #111827;">
                    Panduan Warna Pencocokan (Acuan 1 &amp; 2):
                </div>
                <div style="display: flex; gap: 8px; font-size: 12px; flex-wrap: wrap;">
                    <span style="background: #ffcdd2; color: #b71c1c; font-weight: 600; padding: 3px 10px; border-radius: 4px; border: 1px solid #ef9a9a; display: inline-flex; align-items: center; gap: 6px;">
                        <span style="width: 8px; height: 8px; border-radius: 2px; background: #b71c1c; display: inline-block;"></span>Blok MERAH: DILEWATI NON-WEWENANG (&lt; Mei 2026 / Karhutla Besar / Gempa NTT)
                    </span>
                    <span style="background: #ede9fe; color: #5b21b6; font-weight: 600; padding: 3px 10px; border-radius: 4px; border: 1px solid #c4b5fd; display: inline-flex; align-items: center; gap: 6px;">
                        <span style="width: 8px; height: 8px; border-radius: 2px; background: #7c3aed; display: inline-block;"></span>Blok UNGU: SUDAH ADA DI DB (DUPLIKAT)
                    </span>
                    <span style="background: #fff9c4; color: #854d0e; font-weight: 600; padding: 3px 10px; border-radius: 4px; border: 1px solid #fde047; display: inline-flex; align-items: center; gap: 6px;">
                        <span style="width: 8px; height: 8px; border-radius: 2px; background: #a16207; display: inline-block;"></span>Blok KUNING: KONFIRMASI STAF (Way Kambas)
                    </span>
                    <span style="background: #dbeafe; color: #1e3a8a; font-weight: 600; padding: 3px 10px; border-radius: 4px; border: 1px solid #93c5fd; display: inline-flex; align-items: center; gap: 6px;">
                        <span style="width: 8px; height: 8px; border-radius: 2px; background: #1e40af; display: inline-block;"></span>Blok BIRU: BARIS UPDATE
                    </span>
                    <span style="background: #fed7aa; color: #7c2d12; font-weight: 600; padding: 3px 10px; border-radius: 4px; border: 1.5px solid #f97316; display: inline-flex; align-items: center; gap: 6px;">
                        <span style="width: 8px; height: 8px; border-radius: 2px; background: #c2410c; display: inline-block;"></span>Blok ORANYE: BAGIAN / KOLOM YANG DI-UPDATE
                    </span>
                    <span style="background: #e8f5e9; color: #166534; font-weight: 600; padding: 3px 10px; border-radius: 4px; border: 1px solid #a5d6a7; display: inline-flex; align-items: center; gap: 6px;">
                        <span style="width: 8px; height: 8px; border-radius: 2px; background: #15803d; display: inline-block;"></span>Blok HIJAU: BARU (INSERT)
                    </span>
                </div>
            </div>
        """).strip(), unsafe_allow_html=True)

        upd_fields_by_pos = [set(r.get('updated_fields') or []) for r in filtered_records]
        status_by_pos = [str(r.get('status_tipe', '')).upper() for r in filtered_records]
        dup_by_pos = [bool(r.get('is_duplicate_in_db', False)) for r in filtered_records]

        def style_dataframe_all(df):
            styles = pd.DataFrame('', index=df.index, columns=df.columns)
            cols = list(df.columns)
            for i in range(len(df)):
                w = str(df.iloc[i]['wewenang_magang']) if 'wewenang_magang' in cols else ''
                st_val = status_by_pos[i] if i < len(status_by_pos) else (str(df.iloc[i]['status_tipe']).upper() if 'status_tipe' in cols else '')
                upd_cols = upd_fields_by_pos[i] if i < len(upd_fields_by_pos) else set()

                is_duplikat = (dup_by_pos[i] if i < len(dup_by_pos) else False) or ('Sudah Ada di DB' in w)
                is_dilewati = (not is_duplikat) and ('Dilewati' in w or '🔴' in w)
                is_kuning = ('Konfirmasi' in w or '🟡' in w)

                if is_duplikat:
                    base_style = 'background-color: #ede9fe; color: #5b21b6; font-weight: 600;'
                elif is_dilewati:
                    base_style = 'background-color: #ffcdd2; color: #b71c1c; font-weight: bold;'
                elif is_kuning:
                    base_style = 'background-color: #fff9c4; color: #854d0e; font-weight: bold;'
                elif st_val == 'UPDATE' or 'Update' in w:
                    base_style = 'background-color: #dbeafe; color: #1e3a8a;'
                else:
                    base_style = 'background-color: #e8f5e9; color: #1b5e20;'

                styles.iloc[i, :] = base_style

                # Khusus baris UPDATE yang masih aktif perlu di-update: blok sel spesifik dengan ORANYE TEBAL
                if st_val == 'UPDATE' and not is_duplikat:
                    upd_cell_style = (
                        'background-color: #fed7aa; color: #7c2d12; font-weight: 700; border-bottom: 2px solid #f97316;'
                        if not (is_dilewati or is_kuning)
                        else 'background-color: #ffedd5; color: #9a3412; font-weight: 700; border-bottom: 2px solid #ea580c;'
                    )
                    for col_idx, col_name in enumerate(cols):
                        if col_name in upd_cols or col_name in ('status_tipe', 'diff_summary', 'detection_reason'):
                            styles.iloc[i, col_idx] = upd_cell_style
            return styles

        # Pastikan index unik agar Pandas Styler selalu aman dirender
        df_styled_src = df_data[display_cols].copy()
        if df_styled_src.index.has_duplicates:
            df_styled_src = df_styled_src.reset_index()
        styled_df = df_styled_src.style.apply(style_dataframe_all, axis=None)
        st.dataframe(styled_df, use_container_width=True, height=560)

    with tab_edit:
        st.caption("Gunakan tabel di bawah ini untuk mengubah data atau memilih (mencentang) kejadian secara interaktif sebelum disimpan ke database.")
        editor_key = f"editor_grid_{st.session_state.get('editor_key_idx', 0)}_{col_view_opt[:6]}"
        edited_df = st.data_editor(
            df_data[display_cols],
            use_container_width=True,
            hide_index=False,
            key=editor_key,
            column_config=column_config_dict
        )

    # Sync edits back safely
    for row_idx, (_, row) in enumerate(edited_df.iterrows()):
        if row_idx < len(filtered_records):
            was_update = bool(filtered_records[row_idx].get('is_update', False))
            for col in display_cols:
                if col in row:
                    filtered_records[row_idx][col] = row[col]
                    if col == 'id_sdi':
                        filtered_records[row_idx]['kab_kota'] = row[col]
            now_update = (str(filtered_records[row_idx].get('status_tipe', '')).upper() == 'UPDATE')
            if was_update and not now_update:
                # User mengubah status dari UPDATE menjadi BARU (INSERT)
                # Buatkan UUID baru agar eksekusi INSERT tidak bentrok dengan ID record lama di database
                import uuid
                filtered_records[row_idx]['id'] = str(uuid.uuid4())
                filtered_records[row_idx]['db_exists'] = False
            filtered_records[row_idx]['is_update'] = now_update
            filtered_records[row_idx]['wewenang_magang'] = get_magang_permission_tag(filtered_records[row_idx], is_admin_mode=is_admin_mode)

    # Inspection Expander for Update Details & Highlighted Colors
    with st.expander("Rincian Perubahan Data Update (Bagian yang Di-Update & Teks Berwarna)", expanded=("Update" in filter_status)):
        update_rows = [r for r in filtered_records if r.get('status_tipe') == 'UPDATE']
        if not update_rows:
            st.info("Tidak ada kejadian berstatus Update pada filter saat ini.")
        else:
            for rec in update_rows:
                st.markdown(f"#### Kejadian #{rec.get('no')} - {rec.get('nama_kejadian')} ({rec.get('nama_kabupaten', '')})")
                st.caption(f"Diinputkan oleh: **{rec.get('created_by', '-')}** | Diproses oleh: **{rec.get('modified_by', '-')}**")
                if rec.get('update_note'):
                    st.markdown(f"**Waktu Update:** `{rec.get('update_note')}`")

                upd_cols = rec.get('updated_fields') or []
                if upd_cols:
                    badges_html = " ".join(
                        f'<span style="background:#fed7aa; color:#7c2d12; font-weight:600; padding:2px 8px; border-radius:4px; border:1px solid #f97316; font-size:12px; margin-right:4px;">{col}</span>'
                        for col in upd_cols
                    )
                    st.markdown(f"**Bagian / Kolom yang Di-Update:**<br>{badges_html}", unsafe_allow_html=True)

                db_diffs = rec.get('db_diffs') or []
                if db_diffs:
                    st.markdown("**Perbandingan dengan Data DB:**")
                    for d_txt in db_diffs:
                        st.markdown(f'<div style="background:#fff7ed; border-left:4px solid #f97316; padding:6px 10px; border-radius:4px; margin-bottom:4px; font-size:12.5px; color:#9a3412;"><b>{d_txt}</b></div>', unsafe_allow_html=True)
                
                colored = rec.get('colored_updates', {})
                if colored:
                    st.markdown("**Perubahan / Teks Berwarna Khusus di Dokumen:**")
                    for sec, texts in colored.items():
                        st.markdown(f"- **Bagian {sec}:**")
                        for t in texts:
                            st.markdown(f"""<div class="update-box">{t}</div>""", unsafe_allow_html=True)
                else:
                    st.caption("Tidak ada teks berwarna khusus, tetapi terdapat kata kunci 'Update' pada catatan waktu atau kronologis.")
                st.divider()

    # ---------------------------------------------------------
    # Step 5: Dua Pilihan Eksekusi (Direct UPSERT vs SQL Script)
    # ---------------------------------------------------------
    selected_records = [r for r in records if r.get('pilih', True)]
    selected_total = len(selected_records)
    selected_baru_cnt = sum(1 for r in selected_records if r.get('status_tipe') == 'BARU')
    selected_update_cnt = sum(1 for r in selected_records if r.get('status_tipe') == 'UPDATE')

    skipped_note = f'<span style="color:#b45309; font-weight:600;">({total_records - selected_total} kejadian dilewati)</span>' if total_records > selected_total else ''

    st.markdown(textwrap.dedent(f"""
        <div class="db-save-card">
            <div class="pipeline-step-badge">PILIHAN PENYIMPANAN</div>
            <h3 style="margin: 6px 0 4px 0; color: #0f172a; font-size: 15px;">Pilihan Penyimpanan Data Bencana</h3>
            <p style="font-size: 12.5px; color: #475569; margin: 0;">
                Terdeteksi <b>{selected_total} kejadian terpilih untuk disimpan</b> (dari total {total_records} baris): <b>{selected_baru_cnt} data BARU (INSERT)</b> dan <b>{selected_update_cnt} data UPDATE</b>. {skipped_note}
            </p>
        </div>
    """).strip(), unsafe_allow_html=True)

    branch_db, branch_sql = st.tabs([
        "Simpan Langsung ke Basis Data (Direct UPSERT)",
        "Ekspor Berkas Script SQL (QGIS / pgAdmin)"
    ])

    with branch_db:
        st.markdown(textwrap.dedent("""
            <div style="background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 6px; padding: 12px 16px; margin-bottom: 12px;">
                <b style="color: #0f172a; font-size: 13.5px;">Penyimpanan Langsung ke PostgreSQL PostGIS</b>
                <div style="font-size: 12px; color: #475569; margin-top: 3px;">
                    Sistem langsung terhubung ke basis data. Data <b>UPDATE</b> diperbarui menggunakan <b>ID UUID asli di database</b>, sedangkan data <b>BARU</b> disimpan melalui <b>INSERT</b> dengan UUID baru. Hanya data yang dicentang yang akan diproses.
                </div>
            </div>
        """).strip(), unsafe_allow_html=True)

        db_exec_mode = st.radio(
            "Jenis Transaksi yang Akan Dikirim:",
            options=[
                "Semua Terpilih (INSERT + UPDATE)",
                "Hanya INSERT (Baru saja)",
                "Hanya UPDATE (Pembaruan saja)"
            ],
            horizontal=True,
            key="db_exec_mode_radio"
        )

        if db_exec_mode.startswith("Hanya INSERT"):
            mode_indexed = [(idx, r) for idx, r in enumerate(records) if r.get('status_tipe') != 'UPDATE']
        elif db_exec_mode.startswith("Hanya UPDATE"):
            mode_indexed = [(idx, r) for idx, r in enumerate(records) if r.get('status_tipe') == 'UPDATE']
        else:
            mode_indexed = list(enumerate(records))

        mode_selected = [r for _, r in mode_indexed if r.get('pilih', True)]
        mode_selected_total = len(mode_selected)
        mode_total = len(mode_indexed)

        db_col_info1, db_col_info2 = st.columns([7, 3])
        with db_col_info1:
            st.info(f"**Target Koneksi:** `postgresql://{db_user}@{db_host}:{db_port}/{db_name}` &bull; Tabel: `\"{db_schema}\".\"{db_table}\"` &bull; Mode: **{db_exec_mode}** &bull; Dipilih: **{mode_selected_total} baris** (dari {mode_total})")
        with db_col_info2:
            st.metric("Total Akan Diproses", f"{mode_selected_total} baris", delta=f"-{mode_total - mode_selected_total} dilewati" if mode_total > mode_selected_total else None)

        def apply_db_pick(indexed_items, value_fn):
            """Terapkan fungsi penentu centang ke daftar item dan sinkronkan session state."""
            for idx, rec in indexed_items:
                val = value_fn(rec)
                if val is not None:
                    rec['pilih'] = val
                    st.session_state[f"db_pick_{idx}"] = val
            st.session_state['editor_key_idx'] = st.session_state.get('editor_key_idx', 0) + 1
            st.rerun()

        if not st.session_state.get('show_db_confirm_panel', False):
            if st.button("Pilih Kejadian & Simpan ke Database", type="primary", use_container_width=True, key="btn_open_db_select", disabled=(mode_total == 0)):
                st.session_state['show_db_confirm_panel'] = True
                st.session_state.pop('db_upsert_result', None)
                for idx, rec in enumerate(records):
                    st.session_state[f"db_pick_{idx}"] = bool(rec.get('pilih', True))
                st.rerun()
        else:
            st.markdown(textwrap.dedent("""
                <div style="background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 6px; padding: 12px 16px; margin: 10px 0;">
                    <b style="color: #0f172a; font-size: 13.5px;">Daftar Kejadian Bencana yang Akan Disimpan</b>
                    <div style="font-size: 12px; color: #475569; margin-top: 3px;">
                        Tinjau dan pastikan centang pada kejadian bencana yang akan disimpan ke basis data.
                    </div>
                </div>
            """).strip(), unsafe_allow_html=True)

            qcol1, qcol2, qcol3, qcol4 = st.columns([1.5, 2, 2.2, 1.5])
            with qcol1:
                if st.button("Pilih Semua", use_container_width=True, key="btn_db_pick_all"):
                    apply_db_pick(mode_indexed, lambda r: True)
            with qcol2:
                btn_wewenang_label = "Pilih Sesuai Wewenang" if not is_admin_mode else "Pilih Semua Valid"
                btn_wewenang_help = "Hanya centang kejadian wewenang anak magang (mulai Mei 2026 ke atas, tanpa Karhutla besar ribuan Ha & Gempa NTT)." if not is_admin_mode else "Centang semua kejadian bencana valid."
                if st.button(btn_wewenang_label, use_container_width=True, key="btn_db_pick_bencana", help=btn_wewenang_help):
                    apply_db_pick(mode_indexed, lambda r: is_default_dibi_disaster(r, is_admin_mode=is_admin_mode))
            with qcol3:
                btn_skip_label = "Kosongkan yang Dilewati"
                btn_skip_help = "Hilangkan centang untuk kejadian Karhutla besar ribuan Ha, Gempa NTT, dan kejadian sebelum Mei 2026."
                if st.button(btn_skip_label, use_container_width=True, key="btn_db_skip_karhutla", help=btn_skip_help):
                    apply_db_pick(mode_indexed, lambda r: False if not is_default_dibi_disaster(r, is_admin_mode=is_admin_mode) else None)
            with qcol4:
                if st.button("Batal Pilih Semua", use_container_width=True, key="btn_db_pick_none"):
                    apply_db_pick(mode_indexed, lambda r: False)

            if not mode_indexed:
                st.info(f"Tidak ada kejadian yang cocok dengan mode `{db_exec_mode}`.")
            else:
                for idx, rec in mode_indexed:
                    w_tag = rec.get('wewenang_magang') or get_magang_permission_tag(rec, is_admin_mode=is_admin_mode)
                    status_badge = "[BARU]" if rec.get('status_tipe') != 'UPDATE' else "[UPDATE]"
                    dt_clean = str(rec.get('dt', '-'))[:10]
                    label = f"#{rec.get('no', idx + 1)} | {status_badge} | {rec.get('nama_kejadian', '-')} — {rec.get('nama_kabupaten', '-')} ({dt_clean}) | {w_tag}"
                    pick_key = f"db_pick_{idx}"
                    if pick_key not in st.session_state:
                        st.session_state[pick_key] = bool(rec.get('pilih', True))
                    checked = st.checkbox(label, key=pick_key)
                    rec['pilih'] = checked

            chosen_records = [r for _, r in mode_indexed if r.get('pilih', True)]
            chosen_total = len(chosen_records)
            chosen_baru = sum(1 for r in chosen_records if r.get('status_tipe') != 'UPDATE')
            chosen_update = sum(1 for r in chosen_records if r.get('status_tipe') == 'UPDATE')

            st.info(f"**Ringkasan Pilihan ({db_exec_mode}):** **{chosen_total} dari {mode_total} kejadian** akan diproses ({chosen_baru} Baru, {chosen_update} Update).")

            st.markdown("#### Persetujuan Operator")
            st.caption("Data tidak akan masuk ke database tanpa persetujuan eksplisit dari operator.")
            human_approval = st.checkbox(
                f"Saya ({current_operator or 'Operator'}) telah meninjau data di atas dan menyetujui penyimpanan {chosen_total} kejadian terpilih ({chosen_baru} Baru, {chosen_update} Update) ke database PostGIS '{db_schema}.{db_table}'.",
                value=False,
                key="chk_human_approval_direct",
                disabled=(chosen_total == 0)
            )

            act_col1, act_col2 = st.columns([3, 1])
            with act_col1:
                if st.button("Konfirmasi & Simpan ke Database", type="primary", use_container_width=True, key="btn_confirm_db_upsert", disabled=(not human_approval or chosen_total == 0)):
                    if not db_password and db_host != "localhost":
                        st.warning("Password database masih kosong. Jika server memerlukan password, silakan lengkapi di sidebar kiri.")

                    with st.spinner("Menghubungkan ke PostgreSQL dan mengeksekusi transaksi UPSERT..."):
                        ok, upd_cnt, ins_cnt, msg, exec_details = execute_direct_upsert(
                            records=chosen_records,
                            host=db_host,
                            port=int(db_port),
                            dbname=db_name,
                            user=db_user,
                            password=db_password,
                            schema=db_schema,
                            table=db_table,
                            return_details=True
                        )
                        st.session_state['db_upsert_result'] = (ok, upd_cnt, ins_cnt, msg, exec_details)
                        st.session_state['show_db_confirm_panel'] = False
                        st.session_state['editor_key_idx'] = st.session_state.get('editor_key_idx', 0) + 1
                        st.rerun()
            with act_col2:
                if st.button("Batal", use_container_width=True, key="btn_cancel_db_select"):
                    st.session_state['show_db_confirm_panel'] = False
                    st.rerun()

        if st.session_state.get('db_upsert_result'):
            res_tuple = st.session_state['db_upsert_result']
            if len(res_tuple) == 5:
                ok, upd_cnt, ins_cnt, msg, exec_details = res_tuple
            else:
                ok, upd_cnt, ins_cnt, msg = res_tuple
                exec_details = {'inserted': [], 'updated': [], 'skipped_update': [], 'skipped_duplicate': []}

            if ok:
                ins_list = exec_details.get('inserted', [])
                upd_list = exec_details.get('updated', [])
                skip_list = exec_details.get('skipped_update', [])
                dup_list = exec_details.get('skipped_duplicate', [])

                dup_summary_line = f"\n- **Data Dilewati karena Duplikat di DB:** {len(dup_list)} baris (sudah tercatat sebelumnya)" if dup_list else ""
                st.success(f"**Penyimpanan Database Berhasil!**\n\n- **Data Baru Dimasukkan (INSERT):** {ins_cnt} baris (ID baru dibuat)\n- **Data Diperbarui (UPDATE):** {upd_cnt} baris (ID database asli dipertahankan){dup_summary_line}\n- **Tabel Target:** `{db_schema}.{db_table}`\n\nData telah tersimpan di PostgreSQL dan dapat langsung disegarkan (refresh F5) pada QGIS layer `dibi2024`.")

                res_col_ins, res_col_upd = st.columns(2)
                with res_col_ins:
                    st.markdown(
                        f'<div style="background:#f0fdf4; border:1px solid #bbf7d0; border-left:4px solid #16a34a; border-radius:6px; padding:10px 14px; margin-bottom:8px; display:flex; justify-content:space-between; align-items:center;">'
                        f'<span style="font-size:13px; font-weight:700; color:#166534;">Data Berhasil Di-INSERT (Input Baru)</span>'
                        f'<span style="font-size:11.5px; font-weight:700; background:#dcfce7; color:#166534; padding:2px 8px; border-radius:4px;">{len(ins_list)} baris</span>'
                        f'</div>',
                        unsafe_allow_html=True
                    )
                    if ins_list:
                        df_ins_res = pd.DataFrame(ins_list)[['No', 'Kejadian', 'Kabupaten/Kota', 'Tanggal', 'ID']]
                        st.dataframe(df_ins_res, use_container_width=True, hide_index=True)
                    else:
                        st.caption("Tidak ada data baru yang di-INSERT pada eksekusi ini.")

                with res_col_upd:
                    st.markdown(
                        f'<div style="background:#eff6ff; border:1px solid #bfdbfe; border-left:4px solid #2563eb; border-radius:6px; padding:10px 14px; margin-bottom:8px; display:flex; justify-content:space-between; align-items:center;">'
                        f'<span style="font-size:13px; font-weight:700; color:#1e3a8a;">Data Berhasil Di-UPDATE (Pembaruan)</span>'
                        f'<span style="font-size:11.5px; font-weight:700; background:#dbeafe; color:#1e3a8a; padding:2px 8px; border-radius:4px;">{len(upd_list)} baris</span>'
                        f'</div>',
                        unsafe_allow_html=True
                    )
                    if upd_list:
                        df_upd_res = pd.DataFrame(upd_list)[['No', 'Kejadian', 'Kabupaten/Kota', 'Tanggal', 'Keterangan', 'ID']]
                        st.dataframe(df_upd_res, use_container_width=True, hide_index=True)
                    else:
                        st.caption("Tidak ada data yang di-UPDATE pada eksekusi ini.")

                if dup_list:
                    with st.expander(f"Data BARU (INSERT) yang Dilewati — Sudah Ada di {db_table} ({len(dup_list)} baris)", expanded=True):
                        st.caption(f"Kejadian berikut tidak dimasukkan ulang karena data serupa (tanggal, wilayah, jenis bencana, dan detail kejadian) sudah tercatat di `{db_schema}.{db_table}`.")
                        df_dup_res = pd.DataFrame(dup_list)[['No', 'Kejadian', 'Kabupaten/Kota', 'Tanggal', 'Keterangan', 'ID']]
                        st.dataframe(df_dup_res, use_container_width=True, hide_index=True)

                if skip_list:
                    with st.expander(f"Data UPDATE yang Dilewati ({len(skip_list)} baris — belum ada di tabel {db_table})", expanded=False):
                        st.caption(f"Baris berstatus UPDATE di bawah ini tidak ditemukan riwayat awalnya di `{db_schema}.{db_table}`, sehingga dilewati sesuai aturan (tidak di-INSERT baru).")
                        df_skip_res = pd.DataFrame(skip_list)[['No', 'Kejadian', 'Kabupaten/Kota', 'Tanggal', 'Keterangan']]
                        st.dataframe(df_skip_res, use_container_width=True, hide_index=True)
            else:
                st.error(msg)
                st.info("Jika database sedang tidak terjangkau (misal di luar jaringan kantor), silakan gunakan **Ekspor Berkas Script SQL** pada tab sebelah.")

    with branch_sql:
        st.markdown(textwrap.dedent("""
            <div style="background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 6px; padding: 12px 16px; margin-bottom: 12px;">
                <b style="color: #0f172a; font-size: 13.5px;">Ekspor Berkas Script SQL untuk Impor Manual</b>
                <div style="font-size: 12px; color: #475569; margin-top: 3px;">
                    Gunakan opsi ini jika operator mengimpor file secara manual lewat <b>QGIS DB Manager (F2)</b> atau <b>pgAdmin 4</b>. Script SQL yang dihasilkan mencakup kejadian bencana yang dicentang di tabel.
                </div>
            </div>
        """).strip(), unsafe_allow_html=True)

        date_stamp = datetime.now().strftime("%Y%m%d_%H%M")
        col_sql1, col_sql2, col_sql3 = st.columns(3)

        # 1. INSERT ONLY (Khusus Baru Terpilih)
        with col_sql1:
            st.markdown(textwrap.dedent(f"""
                <div style="background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 6px; padding: 12px 14px; margin-bottom: 10px;">
                    <b style="color: #166534; font-size: 14px;">Khusus Input Baru</b>
                    <div style="font-size: 12px; color: #475569; margin-top: 2px;">Perintah INSERT INTO untuk {selected_baru_cnt} bencana baru terpilih.</div>
                </div>
            """).strip(), unsafe_allow_html=True)
            sql_insert_only = generate_sql_statements(selected_records, target_table=f"{db_schema}.{db_table}", mode="insert_only")
            st.download_button(
                label=f"Unduh SQL INSERT ({selected_baru_cnt} Baru)",
                data=sql_insert_only,
                file_name=f"insert_baru_{source_filename}_{date_stamp}.sql",
                mime="application/sql",
                use_container_width=True,
                disabled=(selected_baru_cnt == 0)
            )

        # 2. UPDATE ONLY (Khusus Update Terpilih)
        with col_sql2:
            st.markdown(textwrap.dedent(f"""
                <div style="background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 6px; padding: 12px 14px; margin-bottom: 10px;">
                    <b style="color: #c2410c; font-size: 14px;">Khusus Pembaruan Data</b>
                    <div style="font-size: 12px; color: #475569; margin-top: 2px;">Perintah UPDATE data untuk {selected_update_cnt} update terpilih dengan ID asli database.</div>
                </div>
            """).strip(), unsafe_allow_html=True)
            sql_update_only = generate_sql_statements(selected_records, target_table=f"{db_schema}.{db_table}", mode="update_only")
            st.download_button(
                label=f"Unduh SQL UPDATE ({selected_update_cnt} Update)",
                data=sql_update_only,
                file_name=f"update_data_{source_filename}_{date_stamp}.sql",
                mime="application/sql",
                use_container_width=True,
                disabled=(selected_update_cnt == 0)
            )

        # 3. ALL (Gabungan Terpilih)
        with col_sql3:
            st.markdown(textwrap.dedent(f"""
                <div style="background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 6px; padding: 12px 14px; margin-bottom: 10px;">
                    <b style="color: #0369a1; font-size: 14px;">Gabungan ({selected_total} Terpilih)</b>
                    <div style="font-size: 12px; color: #475569; margin-top: 2px;">Kompilasi lengkap INSERT dan UPDATE ({selected_total} kejadian terpilih).</div>
                </div>
            """).strip(), unsafe_allow_html=True)
            sql_all = generate_sql_statements(selected_records, target_table=f"{db_schema}.{db_table}", mode="all")
            st.download_button(
                label=f"Unduh SQL Lengkap ({selected_total} Data)",
                data=sql_all,
                file_name=f"all_dibi_{source_filename}_{date_stamp}.sql",
                mime="application/sql",
                use_container_width=True,
                disabled=(selected_total == 0)
            )

        # SQL Code Preview Expander
        with st.expander("Pratinjau Script SQL (Preview)", expanded=False):
            preview_tab1, preview_tab2, preview_tab3 = st.tabs(["SQL INSERT (Baru)", "SQL UPDATE (Lanjutan)", "Semua Transaksi"])
            with preview_tab1:
                st.code(sql_insert_only[:3000] + ("\n\n-- ... [terpotong untuk preview, unduh file untuk melihat semua query] ..." if len(sql_insert_only) > 3000 else ""), language="sql")
            with preview_tab2:
                st.code(sql_update_only[:3000] + ("\n\n-- ... [terpotong untuk preview, unduh file untuk melihat semua query] ..." if len(sql_update_only) > 3000 else ""), language="sql")
            with preview_tab3:
                st.code(sql_all[:3000] + ("\n\n-- ... [terpotong untuk preview, unduh file untuk melihat semua query] ..." if len(sql_all) > 3000 else ""), language="sql")

    # Quick Import Tutorial Guide
    with st.expander("Panduan Langkah Impor SQL ke QGIS / PostgreSQL", expanded=False):
        st.markdown("""
        **Langkah Impor ke QGIS (`input_dibi_magang`):**
        1. Buka **QGIS** dan buka project `input_dibi_magang`.
        2. Di menu atas QGIS: klik **Database** > **DB Manager...**
        3. Pada panel sebelah kiri: klik **PostGIS** > klik koneksi **`tanggap_darurat`** (`10.224.18.134:5432`).
        4. Klik tombol **SQL Window (F2)** (ikon kertas kunci pas).
        5. Klik ikon **Open File** (buka file `.sql` yang baru saja Anda unduh) atau salin isinya ke editor query.
        6. Klik tombol **Execute (F5)** hingga muncul keterangan *Query returned successfully*.
        7. Tutup DB Manager > buka **Attribute Table** layer `dibi2024` > klik tombol **Refresh (F5)**. Data langsung terisi lengkap.
        """)

else:
    # ---------------------------------------------------------
    # Empty State Dashboard (Alur Kerja Resmi BNPB)
    # ---------------------------------------------------------
    st.markdown(textwrap.dedent("""
        <div class="bnpb-feature-grid">
            <div class="bnpb-feature-card">
                <div class="bnpb-feature-num">Tahap 1</div>
                <div class="bnpb-feature-title">Ekstraksi Dokumen Logbook</div>
                <p class="bnpb-feature-text">
                    Membaca dan memetakan narasi logbook harian, memisahkan kejadian baru dan pembaruan data, serta mendeteksi rincian teks berwarna.
                </p>
            </div>
            <div class="bnpb-feature-card">
                <div class="bnpb-feature-num">Tahap 2</div>
                <div class="bnpb-feature-title">Pencocokan Basis Data (UPSERT)</div>
                <p class="bnpb-feature-text">
                    Memverifikasi data terhadap riwayat kejadian di tabel <code>dibi2024</code> guna memastikan integritas ID dan mencegah duplikasi data.
                </p>
            </div>
            <div class="bnpb-feature-card">
                <div class="bnpb-feature-num">Tahap 3</div>
                <div class="bnpb-feature-title">Pembagian Wewenang Operator</div>
                <p class="bnpb-feature-text">
                    Penyaringan wewenang penugasan berdasarkan rentang waktu dan skala kejadian bencana (Anak Magang vs Pegawai Pusdatin).
                </p>
            </div>
            <div class="bnpb-feature-card">
                <div class="bnpb-feature-num">Tahap 4</div>
                <div class="bnpb-feature-title">Sinkronisasi Database & SQL</div>
                <p class="bnpb-feature-text">
                    Penyimpanan langsung ke PostgreSQL PostGIS atau ekspor berkas script SQL standar untuk impor melalui QGIS DB Manager.
                </p>
            </div>
        </div>
        <div class="bnpb-hero-callout">
            <div>
                <b style="color: #0f172a; font-size: 14px;">Petunjuk Mulai:</b>
                <div style="color: #475569; font-size: 12.5px; margin-top: 2px;">
                    Pilih file pada tab <b>"Pilih Dokumen Lokal"</b> atau unggah dokumen Word logbook pada tab <b>"Unggah Dokumen Logbook (.docx)"</b> di atas untuk memulai pemrosesan data.
                </div>
            </div>
        </div>
    """).strip(), unsafe_allow_html=True)
