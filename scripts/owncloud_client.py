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
import xml.etree.ElementTree as ET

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
    "icc_root": "05_ICC",
    "icc_historico": "05_ICC/01_HISTORICO",
    "icc_integrado": "05_ICC/02_INTEGRADO_ANACAFE_ICC",
    "fichas_metadatos": "06_FICHAS_METADATOS",
}

# Taxonomía raíz CLIMA (Spaces > SIG > CLIMA)
CLIMA_ROOT_FOLDERS = {
    "github": "GITHUB",
    "insivumeh": "INSIVUMEH",
    "boletin": "PRODUCTOS_BOLETIN",
}


def _load_local_env_fallback() -> dict:
    """Lee variables desde .env local solo si el entorno no las define (ejecución local)."""
    env_map = {}
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env_path = os.path.join(repo_root, ".env")
    if not os.path.exists(env_path):
        return env_map
    try:
        with open(env_path, "r", encoding="utf-8-sig") as fh:
            for line in fh:
                s = line.strip()
                if not s or s.startswith("#") or "=" not in s:
                    continue
                k, v = s.split("=", 1)
                env_map[k.strip()] = v.strip().strip('"').strip("'")
    except Exception:
        pass
    return env_map


def _resolve_connection_by_prefix(cfg_var: str, host_var: str, url_var: str, tok_var: str, user_var: str, pwd_var: str):
    local_env = _load_local_env_fallback()

    def _get(var_name: str, default: str = "") -> str:
        val = os.environ.get(var_name, "").strip()
        if val:
            return val
        return local_env.get(var_name, default).strip()

    raw_cfg = _get(cfg_var)
    host = _get(host_var, "https://inab.ocis.nube4.cloud").rstrip("/")
    webdav_url = _get(url_var)
    token = _get(tok_var)
    user = _get(user_var)
    password = _get(pwd_var)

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


def resolve_owncloud_connection():
    """
    Resuelve endpoint WebDAV base para CLIMA/GITHUB (compatibilidad retroactiva).
    """
    return _resolve_connection_by_prefix(
        "OWNCLOUD_CONFIG",
        "OWNCLOUD_HOST",
        "OWNCLOUD_WEBDAV_URL",
        "OWNCLOUD_TOKEN",
        "OWNCLOUD_USER",
        "OWNCLOUD_PASSWORD",
    )


def resolve_clima_connection():
    """
    Resuelve endpoint WebDAV raíz para CLIMA (lectura de INSIVUMEH y escritura en PRODUCTOS_BOLETIN).
    """
    return _resolve_connection_by_prefix(
        "OWNCLOUD_CLIMA_CONFIG",
        "OWNCLOUD_CLIMA_HOST",
        "OWNCLOUD_CLIMA_WEBDAV_URL",
        "OWNCLOUD_CLIMA_TOKEN",
        "OWNCLOUD_CLIMA_USER",
        "OWNCLOUD_CLIMA_PASSWORD",
    )


def _encode_remote_path(remote_subpath: str) -> str:
    parts = [urllib.parse.quote(p) for p in str(remote_subpath or "").strip("/").split("/") if p]
    return "/".join(parts)


def list_remote_dir(base_url: str, remote_subpath: str, auth: tuple, timeout: int = 25) -> list:
    """
    Lista entradas inmediatas (Depth: 1) de una carpeta WebDAV.
    Retorna lista de dicts: [{"name": str, "is_dir": bool, "path": str}]
    """
    if _requests is None or not base_url or not auth:
        return []
    enc = _encode_remote_path(remote_subpath)
    url = f"{base_url}/{enc}/" if enc else f"{base_url}/"
    try:
        resp = _requests.request("PROPFIND", url, auth=auth, headers={"Depth": "1"}, timeout=timeout)
        if resp.status_code not in (200, 207):
            return []
        root = ET.fromstring(resp.content)
    except Exception:
        return []

    req_norm = urllib.parse.unquote(urllib.parse.urlparse(url).path).rstrip("/")
    items = []
    for rnode in root.findall(".//{DAV:}response"):
        href_el = rnode.find("{DAV:}href")
        if href_el is None or not href_el.text:
            continue
        raw_href = urllib.parse.unquote(href_el.text)
        norm_href = raw_href.rstrip("/")
        if norm_href == req_norm:
            continue
        name = norm_href.split("/")[-1]
        if not name:
            continue
        is_dir = raw_href.endswith("/") or (rnode.find(".//{DAV:}collection") is not None)
        rel_path = f"{remote_subpath.strip('/')}/{name}".strip("/")
        items.append({"name": name, "is_dir": is_dir, "path": rel_path})
    return items


def download_remote_file(base_url: str, remote_path: str, local_path: str, auth: tuple, timeout: int = 45) -> bool:
    """Descarga un archivo vía WebDAV GET hacia local_path con reintentos seguros."""
    if _requests is None or not base_url or not auth:
        return False
    enc = _encode_remote_path(remote_path)
    url = f"{base_url}/{enc}"
    os.makedirs(os.path.dirname(os.path.abspath(local_path)), exist_ok=True)
    for attempt in range(2):
        try:
            with _requests.get(url, auth=auth, timeout=timeout, stream=True) as resp:
                if resp.status_code == 200:
                    tmp_path = local_path + ".part"
                    with open(tmp_path, "wb") as fh:
                        for chunk in resp.iter_content(chunk_size=65536):
                            if chunk:
                                fh.write(chunk)
                    os.replace(tmp_path, local_path)
                    return True
                if resp.status_code == 404:
                    return False
        except Exception:
            if attempt < 1:
                time.sleep(1.0)
    return False


def upload_files_to_clima(uploads: list, max_total_seconds: int = 300) -> int:
    """
    Sube entregables del boletín hacia la raíz CLIMA (estrictamente bloqueado contra
    escritura en INSIVUMEH/ para proteger los datos oficiales fuente).
    """
    if _requests is None:
        return 0
    base_url, auth = resolve_clima_connection()
    if not base_url or not auth:
        return 0

    created_cache = set()
    ok_count = 0
    t0 = time.monotonic()

    for item in uploads:
        if (time.monotonic() - t0) > max_total_seconds:
            print(f"  Aviso ownCloud CLIMA: presupuesto de {max_total_seconds}s alcanzado tras {ok_count} archivos.", flush=True)
            break
        local_path = item.get("local_path")
        if not local_path or not os.path.exists(local_path):
            continue
        remote_dir = str(item.get("remote_dir") or "").strip("/")
        remote_name = item.get("remote_name") or os.path.basename(local_path)

        # Salvaguarda estricta: JAMÁS escribir dentro de INSIVUMEH/
        if remote_dir.upper().startswith("INSIVUMEH"):
            print(f"  ✗ Bloqueo de seguridad: prohibido escribir en {remote_dir}", flush=True)
            continue

        if remote_dir:
            ensure_remote_dirs(base_url, remote_dir, auth, created_cache)
            encoded_dir = _encode_remote_path(remote_dir)
            target_url = f"{base_url}/{encoded_dir}/{urllib.parse.quote(remote_name)}"
        else:
            target_url = f"{base_url}/{urllib.parse.quote(remote_name)}"

        for attempt in range(2):
            try:
                with open(local_path, "rb") as fh:
                    resp = _requests.put(target_url, data=fh, auth=auth, timeout=60)
                if resp.status_code in (200, 201, 204):
                    ok_count += 1
                    print(f"  ✓ ownCloud CLIMA [{remote_dir}/{remote_name}] sincronizado.", flush=True)
                    break
                if attempt == 1:
                    print(f"  Aviso ownCloud CLIMA ({remote_dir}/{remote_name}): HTTP {resp.status_code}", flush=True)
            except Exception as exc:
                if attempt < 1:
                    time.sleep(1.0)
                else:
                    print(f"  Aviso ownCloud CLIMA ({remote_name}): {type(exc).__name__}", flush=True)
    return ok_count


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
