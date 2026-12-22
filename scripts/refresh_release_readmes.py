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


def refresh_release(tag: str, docs: dict, repo_slug: str) -> int:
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

            with zipfile.ZipFile(zp, "r") as zf:
                names = zf.namelist()
                tif_name = next((n for n in names if n.endswith(".tif")), None)
                if not tif_name:
                    print(f"  [OMITIDO]     {fname} (sin GeoTIFF)", flush=True)
                    continue
                old_txt_name = next((n for n in names if n.endswith(".txt")), None)
                old_readme = zf.read(old_txt_name).decode("utf-8", errors="replace") if old_txt_name else ""
                m_dt = re.search(r"Fecha de corte \(UTC\):\s*(\S+)", old_readme)
                updated_iso = m_dt.group(1) if m_dt else "2026-12-22T00:00:00Z"

                new_readme = build_layer_readme_text(layer_key, docs, updated_iso, horizon_tag=hz_tag)
                if new_readme.strip() == old_readme.strip():
                    print(f"  [AL DIA]      {fname}", flush=True)
                    continue

                tif_tmp = os.path.join(in_dir, tif_name)
                with open(tif_tmp, "wb") as tf:
                    tf.write(zf.read(tif_name))
                out_zip = os.path.join(out_dir, fname)
                package_layer_zip(tif_tmp, layer_key, out_zip, REPO_ROOT, updated_iso, horizon_tag=hz_tag)
                os.remove(tif_tmp)
                changed.append(out_zip)
                print(f"  [ACTUALIZADO] {fname} (README {len(old_readme)}B -> {len(new_readme)}B)", flush=True)

        if changed:
            print(f"Subiendo {len(changed)} paquetes actualizados a {tag}...", flush=True)
            subprocess.run(
                ["gh", "release", "upload", tag, *changed, "--clobber", "--repo", repo_slug],
                check=True,
            )
            updated_count = len(changed)
            print(f"✓ {tag}: {updated_count} paquetes actualizados.", flush=True)
        else:
            print(f"✓ {tag}: todos los README.txt ya estaban actualizados.", flush=True)
    finally:
        shutil.rmtree(work, ignore_errors=True)

    return updated_count


def main():
    repo_slug = os.environ.get("GITHUB_REPOSITORY", "sig-inab/Monitoreo_climatico_Forestal")
    docs = load_layer_docs(REPO_ROOT)
    total = 0
    for tag in ("latest-diario", "latest-climatologia"):
        total += refresh_release(tag, docs, repo_slug)
    print(f"\nResumen: {total} paquetes ZIP actualizados con las últimas fichas README.txt.", flush=True)


if __name__ == "__main__":
    main()
