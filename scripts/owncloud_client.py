#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
=============================================================================
CONECTOR WEBDAV INSTITUCIONAL OWNCLOUD (oCIS) — SIG-INAB
=============================================================================
Gestiona la subida organizada de productos climáticos hacia la carpeta en la
nube del INAB (Spaces > SIG > CLIMA > GITHUB), respetando estrictamente la
taxonomía oficial de 4 carpetas:

  - 01_MONITOREO_DIARIO        (Capas crudas y calibradas del visor Monitoreo Diario)
  - 02_CLIMATOLOGIA            (Balance hídrico P-ET0, SPI, SPEI-3/6/12, CDD, OMM)
  - 03_ESCENARIOS              (Fenómeno El Niño / ENSO y proyecciones climáticas)
  - 04_ANACAFE                 (Backups CSV individuales por cada mes completado)
  - 04_ANACAFE/01_HISTORICO    (CSV histórico maestro sobrescrito diariamente + capas)

Seguridad:
  - CERO credenciales hardcodeadas en código.
  - Lee configuración exclusivamente de variables de entorno (OWNCLOUD_CONFIG o
    OWNCLOUD_WEBDAV_URL + OWNCLOUD_TOKEN + OWNCLOUD_PASSWORD).
=============================================================================
"""

import json
import os
import time
import urllib.parse

try:
    import requests as _requests
except ImportError:
    _requests = None

# Taxonomía oficial en ownCloud (CLIMA > GITHUB)
OC_FOLDERS = {
    "monitoreo_diario": "01_MONITOREO_DIARIO",
    "climatologia": "02_CLIMATOLOGIA",
    "escenarios": "03_ESCENARIOS",
    "anacafe_root": "04_ANACAFE",
    "anacafe_historico": "04_ANACAFE/01_HISTORICO",
    "anacafe_mensuales": "04_ANACAFE",
}


def resolve_owncloud_connection():
    """
    Resuelve endpoint WebDAV base y tupla de autenticación desde variables de entorno.
    Compatible tanto con enlaces públicos de ownCloud Infinite Scale (oCIS):
      https://<host>/remote.php/dav/public-files/<token>
    como con endpoints WebDAV explícitos (webdav_url).
    Retorna (base_url, auth_tuple) o (None, None) si no está configurado.
    """
    raw_cfg = os.environ.get("OWNCLOUD_CONFIG", "").strip()
    host = os.environ.get("OWNCLOUD_HOST", "https://inab.ocis.nube4.cloud").strip().rstrip("/")
    webdav_url = os.environ.get("OWNCLOUD_WEBDAV_URL", "").strip()
    token = os.environ.get("OWNCLOUD_TOKEN", "").strip()
    user = os.environ.get("OWNCLOUD_USER", "").strip()
    password = os.environ.get("OWNCLOUD_PASSWORD", "")

    if raw_cfg:
        try:
            cfg = json.loads(raw_cfg)
            host = str(cfg.get("host") or host).strip().rstrip("/")
            webdav_url = str(cfg.get("webdav_url") or cfg.get("url") or webdav_url).strip()
            token = str(cfg.get("token") or token).strip()
            user = str(cfg.get("user") or cfg.get("username") or user).strip()
            password = str(cfg.get("password", password))
        except Exception:
            pass

    auth_user = token or user
    if not auth_user:
        return None, None

    # Si no se especificó webdav_url explícita o apunta al endpoint legado public.php/webdav,
    # construir endpoint nativo oCIS cuando se usa token de carpeta compartida
    if not webdav_url or ("/public.php/webdav" in webdav_url and token):
        if token:
            parsed = urllib.parse.urlparse(webdav_url) if webdav_url else None
            eff_host = f"{parsed.scheme}://{parsed.netloc}" if (parsed and parsed.netloc) else host
            base_url = f"{eff_host.rstrip('/')}/remote.php/dav/public-files/{urllib.parse.quote(token)}"
        else:
            base_url = webdav_url.rstrip("/")
    else:
        base_url = webdav_url.rstrip("/")

    return base_url, (auth_user, password)


def ensure_remote_dirs(base_url: str, remote_subpath: str, auth: tuple, created_cache: set):
    """Crea recursivamente subcarpetas remotas vía WebDAV MKCOL si aún no existen."""
    if _requests is None or not remote_subpath:
        return
    parts = [p for p in remote_subpath.strip("/").split("/") if p]
    accum = ""
    for part in parts:
        accum = f"{accum}/{urllib.parse.quote(part)}" if accum else urllib.parse.quote(part)
        if accum in created_cache:
            continue
        col_url = f"{base_url}/{accum}"
        try:
            resp = _requests.request("MKCOL", col_url, auth=auth, timeout=20)
            # 201 Created = creada; 405 Method Not Allowed = ya existe en WebDAV
            if resp.status_code in (200, 201, 204, 405):
                created_cache.add(accum)
        except Exception:
            pass


def upload_files_to_owncloud(uploads: list, max_total_seconds: int = 120) -> int:
    """
    Sube una lista de diccionarios:
      [{"local_path": "...", "remote_dir": "04_ANACAFE/HISTORICO", "remote_name": "opcional.csv"}, ...]
    Retorna la cantidad de archivos subidos exitosamente, respetando un presupuesto
    estricto de tiempo total para nunca bloquear flujos de GitHub Actions.
    """
    if _requests is None:
        return 0

    base_url, auth = resolve_owncloud_connection()
    if not base_url or not auth:
        return 0

    created_cache = set()
    ok_count = 0
    t0 = time.monotonic()

    for item in uploads:
        if (time.monotonic() - t0) > max_total_seconds:
            print(f"  Aviso ownCloud: presupuesto de {max_total_seconds}s alcanzado tras {ok_count} archivos.", flush=True)
            break
        local_path = item.get("local_path")
        if not local_path or not os.path.exists(local_path):
            continue
        remote_dir = str(item.get("remote_dir") or "").strip("/")
        remote_name = item.get("remote_name") or os.path.basename(local_path)

        if remote_dir:
            ensure_remote_dirs(base_url, remote_dir, auth, created_cache)
            encoded_dir = "/".join(urllib.parse.quote(p) for p in remote_dir.split("/") if p)
            target_url = f"{base_url}/{encoded_dir}/{urllib.parse.quote(remote_name)}"
        else:
            target_url = f"{base_url}/{urllib.parse.quote(remote_name)}"

        for attempt in range(2):
            try:
                with open(local_path, "rb") as fh:
                    resp = _requests.put(target_url, data=fh, auth=auth, timeout=30)
                if resp.status_code in (200, 201, 204):
                    ok_count += 1
                    print(f"  ✓ ownCloud [{remote_dir or 'raíz'}/{remote_name}] sincronizado.", flush=True)
                    break
                if attempt == 1:
                    print(f"  Aviso ownCloud ({remote_dir}/{remote_name}): HTTP {resp.status_code}", flush=True)
            except Exception as exc:
                if attempt < 1:
                    time.sleep(1.0)
                else:
                    print(f"  Aviso ownCloud ({remote_name}): {type(exc).__name__}", flush=True)

    return ok_count
