#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Actualiza únicamente los archivos README_{capa}.txt dentro de los paquetes .zip
ya publicados en GitHub Releases (latest-diario y latest-climatologia),
preservando byte a byte cada GeoTIFF y su fecha de corte UTC original.
"""
import glob
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO_ROOT, "scripts"))
from package_layer_zip import build_layer_readme_text, load_layer_docs, package_layer_zip


def _resolve_expected_pdf(layer_key: str) -> str:
    base_key = layer_key.split("_")[0] if "_" in layer_key else layer_key
    fichas_dir = os.path.join(REPO_ROOT, "data", "metadata", "fichas_pdf")
    for cand in (
        os.path.join(fichas_dir, f"Ficha_Metadatos_{layer_key}_INAB.pdf"),
        os.path.join(fichas_dir, f"Ficha_Metadatos_{base_key}_INAB.pdf"),
    ):
        if os.path.exists(cand) and os.path.getsize(cand) > 1024:
            return cand
    return ""


def refresh_release(tag: str, docs: dict, repo_slug: str) -> int:
    import hashlib

    work = tempfile.mkdtemp(prefix=f"refresh_{tag}_")
    in_dir = os.path.join(work, "in")
    out_dir = os.path.join(work, "out")
    os.makedirs(in_dir, exist_ok=True)
    os.makedirs(out_dir, exist_ok=True)
    updated_count = 0

    try:
        print(f"\n=== Descargando ZIPs de {tag} ===", flush=True)
        subprocess.run(
            ["gh", "release", "download", tag, "-p", "*.zip", "-D", in_dir, "--clobber", "--repo", repo_slug],
            check=True,
        )
        changed = []
        for zp in sorted(glob.glob(os.path.join(in_dir, "*.zip"))):
            fname = os.path.basename(zp)
            layer_key = fname.replace("_250m.zip", "")
            m_hz = re.search(r"_(24h|48h|72h)$", layer_key)
            hz_tag = f"+{m_hz.group(1)}" if m_hz else None
            expected_pdf = _resolve_expected_pdf(layer_key)

            with zipfile.ZipFile(zp, "r") as zf:
                names = zf.namelist()
                tif_name = next((n for n in names if n.endswith(".tif")), None)
                if not tif_name:
                    print(f"  [OMITIDO]     {fname} (sin GeoTIFF)", flush=True)
                    continue
                old_txt_name = next((n for n in names if n.endswith(".txt")), None)
                old_pdf_name = next((n for n in names if n.endswith(".pdf")), None)
                old_readme = zf.read(old_txt_name).decode("utf-8", errors="replace") if old_txt_name else ""
                m_dt = re.search(r"Fecha de corte \(UTC\):\s*(\S+)", old_readme)
                updated_iso = m_dt.group(1) if m_dt else "2026-12-23T00:00:00Z"

                if expected_pdf:
                    exp_hash = hashlib.sha256(open(expected_pdf, "rb").read()).hexdigest()
                    cur_hash = hashlib.sha256(zf.read(old_pdf_name)).hexdigest() if old_pdf_name else ""
                    if cur_hash == exp_hash and not old_txt_name:
                        print(f"  [AL DIA]      {fname} (PDF ISO 19115 vigente)", flush=True)
                        continue
                    reason = f"PDF ISO 19115 ({os.path.getsize(expected_pdf)//1024} KB)"
                else:
                    new_readme = build_layer_readme_text(layer_key, docs, updated_iso, horizon_tag=hz_tag)
                    if new_readme.strip() == old_readme.strip():
                        print(f"  [AL DIA]      {fname}", flush=True)
                        continue
                    reason = f"README {len(old_readme)}B -> {len(new_readme)}B"

                tif_tmp = os.path.join(in_dir, tif_name)
                with open(tif_tmp, "wb") as tf:
                    tf.write(zf.read(tif_name))
                out_zip = os.path.join(out_dir, fname)
                package_layer_zip(tif_tmp, layer_key, out_zip, REPO_ROOT, updated_iso, horizon_tag=hz_tag)
                os.remove(tif_tmp)
                changed.append(out_zip)
                print(f"  [ACTUALIZADO] {fname} ({reason})", flush=True)

        if changed:
            print(f"Subiendo {len(changed)} paquetes actualizados a {tag}...", flush=True)
            subprocess.run(
                ["gh", "release", "upload", tag, *changed, "--clobber", "--repo", repo_slug],
                check=True,
            )
            updated_count = len(changed)
            print(f"✓ {tag}: {updated_count} paquetes actualizados.", flush=True)
        else:
            print(f"✓ {tag}: todos los paquetes ZIP ya tenían su ficha PDF ISO 19115 al día.", flush=True)
    finally:
        shutil.rmtree(work, ignore_errors=True)

    return updated_count


def main():
    repo_slug = os.environ.get("GITHUB_REPOSITORY", "sig-inab/Monitoreo_climatico_Forestal")
    docs = load_layer_docs(REPO_ROOT)
    total = 0
    for tag in ("latest-diario", "latest-climatologia"):
        total += refresh_release(tag, docs, repo_slug)
    print(f"\nResumen: {total} paquetes ZIP actualizados con fichas técnicas PDF ISO 19115.", flush=True)


if __name__ == "__main__":
    main()
