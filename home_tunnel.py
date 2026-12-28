#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Backend residencial: conecta tu PC con Railway para resolver el contenido con login.

Corre en TU PC (IP residencial). Flujo:
  1. Le pregunta a Railway si hay algún link para resolver y espera la respuesta. La
     conexión la abre siempre la PC, así que no necesita una dirección pública.
  2. Cuando llega un link, lo resuelve con la app local y manda el resultado.
  3. Si se corta (o Railway reinicia), vuelve a conectarse solo.

Requisitos: la app local escuchando en el puerto, y estas variables (por entorno o en
el archivo .env de esta carpeta, que no se versiona):
  ADMIN_SECRET  -> la misma clave del panel admin de Railway
  RAILWAY_URL   -> https://redes-download.up.railway.app
"""

import os
import socket
import threading
import time

import requests
from dotenv import load_dotenv

# Mismo .env que usa src/server.py; no pisa variables ya definidas en el entorno.
load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), '.env'))

LOCAL_PORT = int(os.environ.get('PORT', '8000'))
RAILWAY_URL = os.environ.get('RAILWAY_URL', 'https://redes-download.up.railway.app').rstrip('/')
ADMIN_SECRET = os.environ.get('ADMIN_SECRET', '')

WAIT_SECONDS = 10    # cuánto se le pide a Railway que espere cuando no hay links
RETRY_SECONDS = 3
SOLVE_SECONDS = 85   # Railway deja de esperar la respuesta a los 90

_HERE = os.path.dirname(os.path.abspath(__file__))
# Con contenido mientras hay conexión, y se vuelve a escribir en cada pregunta a Railway:
# lo leen el ícono de la barra y tunnel-status.bat.
_URL_FILE = os.path.join(_HERE, '.tunnel_url')
_PID_FILE = os.path.join(_HERE, '.tunnel_pid')
_working = set()  # id de los links en curso: Railway vuelve a entregar los que falten acá


class NotConnected(Exception):
    """El motivo, para mostrarlo."""


def _write_url_file(url):
    try:
        with open(_URL_FILE, 'w', encoding='utf-8') as f:
            f.write(url)
    except OSError:
        pass


def _post_to_railway(path, data, timeout):
    return requests.post(RAILWAY_URL + path, json={'secret': ADMIN_SECRET, **data}, timeout=timeout)


def _check_local_app():
    try:
        socket.create_connection(('127.0.0.1', LOCAL_PORT), timeout=3).close()
    except OSError:
        raise NotConnected(f'La app local no responde en el puerto {LOCAL_PORT}')


def _ask_for_job(wait):
    """Pregunta por un link. Devuelve {'id', 'url'}, o None si no hubo ninguno."""
    try:
        r = _post_to_railway('/api/home/next', {'wait': wait, 'working': list(_working)},
                             timeout=wait + 20)
        if r.status_code == 200:
            job = r.json()['job']
            return job and {'id': str(job['id']), 'url': str(job['url'])}
    except (requests.RequestException, ValueError, KeyError, TypeError):
        raise NotConnected('No se pudo conectar con Railway')
    if r.status_code == 403:
        raise NotConnected('Railway rechazó la clave: revisa ADMIN_SECRET en el archivo .env')
    raise NotConnected(f'Railway respondió con un error ({r.status_code})')


def _work_on(job):
    try:
        if not _send_result(job, _solve(job['url'])):
            print('[X] Railway no recibió la respuesta')
            _send_result(job, None)  # si no, volvería a entregar el mismo link
    finally:
        _working.discard(job['id'])


def _solve(url):
    print(f'Resolviendo {url!r}')  # con !r: lo escribió un visitante y va a esta ventana
    try:
        # X-No-Forward: que la app local no se lo devuelva a Railway.
        return requests.post(
            f'http://127.0.0.1:{LOCAL_PORT}/api/extract', json={'url': url},
            headers={'X-No-Forward': '1'}, timeout=SOLVE_SECONDS,
        ).json()
    except (requests.RequestException, ValueError) as e:
        print(f'[X] La app local no pudo resolverlo ({type(e).__name__})')
        return None  # Railway avisa que el servidor está apagado


def _send_result(job, result):
    """Devuelve si Railway la recibió."""
    for pause in (1, 2, 0):
        try:
            r = _post_to_railway('/api/home/result', {'id': job['id'], 'result': result}, timeout=20)
            if r.status_code < 500:
                return r.status_code == 200
        except requests.RequestException:
            pass
        time.sleep(pause)
    return False


def _stay_connected():
    connected = False
    problem = None
    while True:
        try:
            _check_local_app()
            # Al conectar no se espera: así se sabe enseguida que Railway responde.
            job = _ask_for_job(WAIT_SECONDS if connected else 0)
        except NotConnected as e:
            if str(e) != problem:
                problem = str(e)
                print(f'[!] {problem}. Sigo intentando...')
            connected = False
            _write_url_file('')
            time.sleep(RETRY_SECONDS)
            continue
        if not connected:
            connected, problem = True, None
            print(f'[OK] Conectado con {RAILWAY_URL}. Deja esta ventana abierta. (Ctrl+C para cortar)')
        _write_url_file(RAILWAY_URL)
        if job:
            _working.add(job['id'])
            threading.Thread(target=_work_on, args=(job,), daemon=True).start()


def main():
    # Guardar el PID para que tunnel-off.bat y el ícono de la barra puedan detenerlo con
    # seguridad. Va antes de pedir la clave: esperándola también se debe poder apagar.
    try:
        with open(_PID_FILE, 'w', encoding='utf-8') as f:
            f.write(str(os.getpid()))
    except OSError:
        pass

    global ADMIN_SECRET
    ADMIN_SECRET = ADMIN_SECRET or input("Clave admin (ADMIN_SECRET): ").strip()

    try:
        _stay_connected()
    except KeyboardInterrupt:
        print("\nCortando la conexión...")
    finally:
        _write_url_file('')
        try:
            os.remove(_PID_FILE)
        except OSError:
            pass


if __name__ == '__main__':
    main()
