#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Backend residencial: abre el túnel Cloudflare hacia la app local y le avisa
la URL a Railway para que reenvíe el contenido con login.

Corre en TU PC (IP residencial). Flujo:
  1. Lanza `cloudflared tunnel --url http://localhost:<port>` y captura la URL
     pública (https://xxx.trycloudflare.com).
  2. Espera a que esa URL responda: Cloudflare puede tardar varios minutos en publicarla.
  3. La registra en Railway (POST /api/admin/set-fallback con ADMIN_SECRET) y la
     vuelve a registrar en cada control, por si Railway reinicia.
  4. Si cloudflared se cae o la URL deja de responder, abre otro túnel.

Requisitos: la app local ya escuchando en el puerto, y estas variables
(por entorno o en el archivo .env de esta carpeta, que no se versiona):
  ADMIN_SECRET  -> la misma clave del panel admin de Railway
  RAILWAY_URL   -> https://redes-download.up.railway.app
"""

import os
import re
import sys
import time
import shutil
import subprocess

import requests
from dotenv import load_dotenv

# Mismo .env que usa src/server.py; no pisa variables ya definidas en el entorno.
load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), '.env'))

LOCAL_PORT = int(os.environ.get('PORT', '8000'))
RAILWAY_URL = os.environ.get('RAILWAY_URL', 'https://redes-download.up.railway.app')
ADMIN_SECRET = os.environ.get('ADMIN_SECRET', '')
HEARTBEAT_SECONDS = 120
_URL_RE = re.compile(r'https://[a-z0-9-]+\.trycloudflare\.com')


def _find_cloudflared():
    exe = shutil.which('cloudflared')
    if exe:
        return exe
    for base in (r'C:\Program Files (x86)\cloudflared', r'C:\Program Files\cloudflared'):
        candidate = os.path.join(base, 'cloudflared.exe')
        if os.path.isfile(candidate):
            return candidate
    print("[X] No encuentro cloudflared. Instalalo: winget install Cloudflare.cloudflared")
    sys.exit(1)


def register(url):
    """Avisa la URL a Railway. Devuelve True si quedó registrada."""
    try:
        r = requests.post(
            RAILWAY_URL.rstrip('/') + '/api/admin/set-fallback',
            json={'secret': ADMIN_SECRET, 'url': url},
            timeout=20,
        )
        ok = r.status_code == 200 and r.json().get('success')
        print(f"{'[OK]' if ok else '[X]'} Registro en Railway: {r.status_code}")
        return ok
    except Exception as e:
        print(f"[!] No se pudo registrar en Railway: {e}")
        return False


import threading

CHECK_SECONDS = 30           # cada cuánto verificar que el túnel siga vivo
# Cloudflare publica con demora el nombre de cada túnel nuevo: en diciembre de 2026 se
# midieron unos 15 minutos (github.com/cloudflare/cloudflared/issues/1835). Pedir otro
# túnel antes no ayuda: su nombre también empieza la espera de cero.
PUBLISH_SECONDS = 60 * 60
PUBLISH_CHECK_SECONDS = 10
_HERE = os.path.dirname(os.path.abspath(__file__))
_URL_FILE = os.path.join(_HERE, '.tunnel_url')
_PID_FILE = os.path.join(_HERE, '.tunnel_pid')
_state = {'url': None}
_state_lock = threading.Lock()


def _write_url_file(url):
    try:
        with open(_URL_FILE, 'w', encoding='utf-8') as f:
            f.write(url or '')
    except Exception:
        pass


def _watch_cloudflared(proc):
    """Lee la salida de cloudflared y guarda la URL que le dieron."""
    for line in proc.stdout:
        m = _URL_RE.search(line)
        if m:
            new_url = m.group(0)
            with _state_lock:
                changed = new_url != _state['url']
                _state['url'] = new_url
            if changed:
                print(f"\nURL pública: {new_url}")


def _tunnel_alive(url):
    """Verifica que el túnel responda de verdad (no solo que cloudflared corra)."""
    if not url:
        return False
    try:
        requests.get(url, timeout=8)
        return True
    except Exception:
        return False


def _launch_cloudflared(cloudflared):
    print(f"Abriendo túnel hacia http://localhost:{LOCAL_PORT} ...")
    proc = subprocess.Popen(
        [cloudflared, 'tunnel', '--url', f'http://localhost:{LOCAL_PORT}'],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8',
    )
    threading.Thread(target=_watch_cloudflared, args=(proc,), daemon=True).start()
    return proc


def _wait_for_url(proc, seconds=40):
    for _ in range(seconds * 2):
        with _state_lock:
            if _state['url']:
                return True
        if proc.poll() is not None:
            return False
        time.sleep(0.5)
    return False


def _open_tunnel(cloudflared):
    """Lanza cloudflared. Devuelve (proceso, url); url es None si no la dio."""
    with _state_lock:
        _state['url'] = None
    _write_url_file('')  # se escribe cuando responde: con ella, el ícono muestra "abierto"
    proc = _launch_cloudflared(cloudflared)
    _wait_for_url(proc)
    with _state_lock:
        return proc, _state['url']


def _wait_until_published(proc, url):
    """Espera a que la URL responda por primera vez."""
    print("Esperando a que Cloudflare active esa dirección. Puede tardar 15 minutos o más: "
          "no cierres esta ventana. Si en una hora no responde, se pide otra.")
    deadline = time.monotonic() + PUBLISH_SECONDS
    while proc.poll() is None and time.monotonic() < deadline:
        if _tunnel_alive(url):
            return True
        time.sleep(PUBLISH_CHECK_SECONDS)
    return False


def _keep_watch(proc, url):
    """Controla un túnel que ya respondió. Vuelve cuando hay que abrir otro."""
    fails = 0
    while fails < 2:
        time.sleep(CHECK_SECONDS)
        if proc.poll() is not None:
            return
        if _tunnel_alive(url):
            fails = 0
            register(url)  # renovar en Railway (por si reinició)
        else:
            fails += 1
            print(f"[!] El túnel no responde (intento {fails}/2)")


def main():
    # Guardar el PID para que tunnel-off.bat y el ícono de la barra puedan detenerlo
    # con seguridad (si no, la auto-reparación relanza cloudflared y nunca se apaga).
    # Va antes de pedir la clave: esperando esa respuesta también se debe poder apagar.
    try:
        with open(_PID_FILE, 'w', encoding='utf-8') as f:
            f.write(str(os.getpid()))
    except Exception:
        pass

    secret = ADMIN_SECRET or input("Clave admin (ADMIN_SECRET): ").strip()
    globals()['ADMIN_SECRET'] = secret

    cloudflared = _find_cloudflared()
    proc, url = _open_tunnel(cloudflared)
    if not url:
        print("[X] No se capturó la URL del túnel. Revisá cloudflared.")
        proc.terminate()
        sys.exit(1)

    try:
        while True:
            published = bool(url) and _wait_until_published(proc, url)
            if published:
                _write_url_file(url)
                register(url)
                print("Listo, el túnel está abierto. Dejá esta ventana abierta. (Ctrl+C para cortar)\n")
                _keep_watch(proc, url)
            if proc.poll() is not None:
                print("[!] cloudflared se cerró; relanzando...")
            else:
                print("[!] La dirección no responde: abro otro túnel...")
                proc.terminate()
            # Si no llegó a abrirse, con pausa: Cloudflare rechaza a quien pide muchas seguidas.
            time.sleep(2 if published else CHECK_SECONDS)
            proc, url = _open_tunnel(cloudflared)
    except KeyboardInterrupt:
        print("\nCortando túnel...")
    finally:
        try:
            proc.terminate()
        except Exception:
            pass
        _write_url_file('')
        for f in (_PID_FILE,):
            try:
                os.remove(f)
            except Exception:
                pass


if __name__ == '__main__':
    main()
