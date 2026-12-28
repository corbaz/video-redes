#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Chequeo del estado del backend residencial (app local + conexión con Railway)."""

import os
import socket
import time

import requests

LOCAL_PORT = int(os.environ.get('PORT', '8000'))
RAILWAY_URL = os.environ.get('RAILWAY_URL', 'https://redes-download.up.railway.app').rstrip('/')
_URL_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), '.tunnel_url')


def _app_local_up():
    try:
        socket.create_connection(('127.0.0.1', LOCAL_PORT), timeout=3).close()
        return True
    except OSError:
        return False


def _connected():
    """home_tunnel.py reescribe ese archivo cada pocos segundos mientras tiene conexión.
    Si lleva un minuto igual, el programa se cerró sin llegar a borrarlo."""
    try:
        if time.time() - os.path.getmtime(_URL_FILE) > 60:
            return False
        with open(_URL_FILE, encoding='utf-8') as f:
            return bool(f.read().strip())
    except OSError:
        return False


def _railway_reaches_home():
    """Prueba real: un post de Threads pedido a Railway, que se lo pasa a esta PC."""
    try:
        r = requests.post(RAILWAY_URL + '/api/extract',
                          json={'url': 'https://www.threads.com/@mardelplataweb/post/DarzR2gkt7P'},
                          timeout=100)
        return bool(r.json().get('success'))
    except (requests.RequestException, ValueError):
        return False


def main():
    print('=' * 44)
    print('  Estado del backend residencial')
    print('=' * 44)

    app = _app_local_up()
    print(f'App local (localhost:{LOCAL_PORT}): {"ARRIBA" if app else "ABAJO"}')
    connected = _connected()
    print(f'Conexión con Railway: {"SI" if connected else "NO"}')
    ok = _railway_reaches_home()
    print(f'Prueba con un post de Threads: {"OK" if ok else "FALLA"}')

    print('-' * 44)
    if ok:
        print('TODO OK: el backend de casa está operativo.')
    elif not app:
        print('La app local no está corriendo. Ejecuta tunnel.bat')
    elif not connected:
        print('No hay conexión. El motivo está en la ventana "Video-Redes Tunnel";')
        print('si no está abierta, ejecuta tunnel.bat')
    else:
        print('Hay conexión, pero la prueba falla. Revisa la ventana "Video-Redes Tunnel".')


if __name__ == '__main__':
    main()
