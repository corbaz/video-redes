#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import json
import os
import re
import sys
import traceback
import logging
from urllib.parse import parse_qs, urlparse, unquote
from socketserver import ThreadingMixIn
from http.server import HTTPServer, BaseHTTPRequestHandler
import requests
import subprocess
import uuid
import imageio_ffmpeg
from yt_dlp import YoutubeDL
import threading
import mimetypes
import zipfile
import base64
import tempfile
import time
import hmac
from dotenv import load_dotenv

# Secretos locales de la PC (LINKEDIN_LI_AT, ADMIN_SECRET...). No pisa variables
# ya definidas en el entorno, y sin .env (Railway) no hace nada.
load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), '.env'))

# En despliegues sin filesystem persistente (Railway, Heroku), el archivo de
# cookies de Instagram se pasa como variable de entorno en Base64
# (INSTAGRAM_COOKIES_B64). Lo decodificamos a un archivo temporal y apuntamos
# INSTAGRAM_COOKIES_FILE ahi, para que insta_extractor.py lo use sin cambios.
_cookies_b64 = os.environ.get('INSTAGRAM_COOKIES_B64')
if _cookies_b64 and not os.environ.get('INSTAGRAM_COOKIES_FILE'):
    try:
        _cookies_path = os.path.join(tempfile.gettempdir(), 'instagram_cookies.txt')
        with open(_cookies_path, 'wb') as _f:
            _f.write(base64.b64decode(_cookies_b64))
        os.environ['INSTAGRAM_COOKIES_FILE'] = _cookies_path
    except Exception as _e:
        print(f"⚠️ No se pudo decodificar INSTAGRAM_COOKIES_B64: {_e}")


# Importar utilidades y extractores
from common.cookies_util import combined_cookies_file, save_cookie_file
from common import share_video
from instagram.insta_extractor import InstagramExtractor
from linkedin.linkedin_extractor import LinkedInExtractor
from x.x_extractor import XExtractor
from tiktok.tiktok_extractor import TikTokExtractor
from facebook.facebook_extractor import FacebookExtractor
from youtube.youtube_extractor import YouTubeExtractor
from twitch.twitch_extractor import TwitchExtractor
from pinterest.pinterest_extractor import PinterestExtractor
from threads.threads_extractor import ThreadsExtractor

# Fix Windows Unicode Output
if sys.platform == 'win32':
    sys.stdout.reconfigure(encoding='utf-8')

# Configurar logging (sin emojis para Windows)
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('server.log', encoding='utf-8'),
        logging.StreamHandler(sys.stdout)
    ]
)
logger = logging.getLogger(__name__)


class ThreadedHTTPServer(ThreadingMixIn, HTTPServer):
    """HTTP Server que maneja requests en threads separados"""
    daemon_threads = True
    allow_reuse_address = True
    timeout = 60


# Global dictionary to store download tasks
download_tasks = {}

# Backend residencial (tu PC vía túnel): cuando un video exige login y esta
# instancia no puede (ej. Railway con IP de datacenter), reenvía el pedido a
# esta URL, que la máquina de casa registra y refresca sola. En memoria: se
# pierde si el proceso reinicia, y la máquina de casa la vuelve a mandar.
_remote_fallback = {'url': None, 'updated_at': 0.0}
# Vigencia de la URL registrada (segundos). Si la casa dejó de latir hace más
# que esto, dejamos de reenviar (la PC probablemente está apagada).
REMOTE_FALLBACK_TTL = 600

# Optional Netscape-format cookies file for Instagram authenticated downloads.
# Works even when the browser is open and locking its cookie database.
INSTAGRAM_COOKIES_FILE = os.environ.get(
    'INSTAGRAM_COOKIES_FILE',
    os.path.join(os.path.dirname(__file__), '..', 'cookies', 'www.instagram.com_cookies.txt')
)


def download_with_source_auth(ydl_opts, url, error):
    """Retry a source download with shared authentication when appropriate.

    Instagram retries authentication-related failures with the shared cookie
    file and browser stores. Facebook retries with the combined shared cookie
    file because extraction and download can require the same session.
    """
    err = str(error).lower()
    is_instagram = 'instagram.com' in url
    is_facebook = 'facebook.com' in url or 'fb.watch' in url
    needs_instagram_auth = is_instagram and (
        'stories' in url or 'private' in err or 'user info' in err or
        'empty media response' in err or 'login required' in err or
        'use --cookies' in err or 'rate-limit' in err
    )
    if not needs_instagram_auth and not is_facebook:
        raise error

    attempts = []
    _cookies_path = combined_cookies_file()
    if _cookies_path:
        attempts.append(('cookiefile', _cookies_path))
    if is_instagram:
        attempts += [
            ('cookiesfrombrowser', ('chrome',)),
            ('cookiesfrombrowser', ('edge',)),
            ('cookiesfrombrowser', ('firefox',)),
        ]

    if not attempts:
        raise error

    last_error = error
    for key, value in attempts:
        opts = dict(ydl_opts)
        opts.pop('cookiefile', None)
        opts.pop('cookiesfrombrowser', None)
        opts[key] = value
        logger.info(f"⚠️ Source download failed. Retrying with {key}={value}...")
        try:
            with YoutubeDL(opts) as ydl:
                ydl.download([url])
            return
        except Exception as e:
            last_error = e

    err_str = str(last_error).lower()
    if 'could not copy' in err_str or 'permission denied' in err_str:
        raise Exception(
            "BROWSER_LOCK_ERROR: Cierra Chrome/Edge para permitir el acceso a las cookies, "
            "o exporta tus cookies de Instagram a 'cookies/www.instagram.com_cookies.txt'."
        )
    raise last_error


def download_with_instagram_auth(ydl_opts, url, error):
    """Backward-compatible alias for older callers."""
    return download_with_source_auth(ydl_opts, url, error)


DOWNLOAD_MODES = {'source', 'direct', 'gallery'}

# Acortadores que se expanden antes de validar/rutear: host -> sufijo de host
# aceptado como destino (no seguimos redirecciones hacia otros dominios).
SHORT_LINK_HOSTS = {'lnkd.in': 'linkedin.com'}


def expand_short_link(url):
    """Expand a known short link (e.g. https://lnkd.in/p/<code>) to its target.

    Only one redirect hop is read, and only a target on the expected domain is
    accepted; anything else (other URLs, errors, foreign targets) returns
    ``url`` unchanged.
    """
    host = (urlparse(url).hostname or '').lower()
    expected = SHORT_LINK_HOSTS.get(host)
    if not expected:
        return url
    try:
        response = requests.get(
            url, allow_redirects=False, timeout=10,
            headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'})
    except requests.RequestException as e:
        logger.warning(f"No se pudo expandir {url}: {e}")
        return url
    target = response.headers.get('Location', '')
    target_host = (urlparse(target).hostname or '').lower()
    if response.status_code in (301, 302, 303, 307, 308) and (
            target_host == expected or target_host.endswith('.' + expected)):
        logger.info(f"🔗 Enlace corto expandido: {url} -> {target}")
        return target
    return url


def normalize_download_mode(mode):
    """Return a supported explicit download mode or ``None``."""
    normalized = (mode or '').strip().lower()
    return normalized if normalized in DOWNLOAD_MODES else None


def select_download_route(download_mode, filename):
    """Select the server path exclusively from the explicit target mode."""
    mode = normalize_download_mode(download_mode)
    if not mode:
        raise ValueError(f"Unsupported download mode: {download_mode}")
    is_direct_file = any(
        filename.lower().endswith(ext)
        for ext in ('.jpg', '.jpeg', '.png', '.webp', '.gif', '.pdf')
    )
    if mode == 'source' and is_direct_file:
        return 'direct'
    return mode


def normalize_extraction_result(result, source_url, platform):
    """Add separate preview and download routing fields to extractor output."""
    if not result.get('success'):
        return result

    payload = result.get('data') if isinstance(result.get('data'), dict) else result
    video_formats = payload.get('video_formats') or []
    preview_url = payload.get('preview_url') or payload.get('video_url') or payload.get('videoUrl')
    if not preview_url and video_formats:
        preview_url = video_formats[0].get('url')

    content_type = payload.get('type', 'video')
    explicit_mode = payload.pop('_download_mode', None)
    if content_type == 'gallery':
        download_mode = 'gallery'
        download_url = payload.get('images') or payload.get('videoUrl') or []
        if isinstance(download_url, list) and download_url:
            preview_url = preview_url if isinstance(preview_url, str) else download_url[0]
    else:
        source_platforms = {'youtube', 'tiktok', 'twitch'}
        download_mode = explicit_mode or ('source' if platform in source_platforms else 'direct')
        if download_mode == 'source':
            download_url = payload.get('original_url') or source_url
        else:
            download_url = preview_url

    payload['preview_url'] = preview_url
    payload['download_target'] = {'url': download_url, 'mode': download_mode}
    return result


# Contraseña del panel de administración para actualizar la cookie compartida
# de Instagram sin acceder a Railway/terminal. Si no está configurada, el
# panel queda deshabilitado (no se acepta ninguna clave).
ADMIN_SECRET = os.environ.get('ADMIN_SECRET', '')
# Tope del body del panel admin: un export de Instagram ronda los 300 KB.
ADMIN_COOKIES_MAX_BYTES = 5 * 1024 * 1024

# Intervalo de refresco de la sesión de Instagram (segundos). Usar la cookie
# periódicamente extiende su vigencia; no la hace eterna, pero reduce cuánto
# hay que estar pendiente de renovarla a mano.
INSTAGRAM_SESSION_REFRESH_INTERVAL = 6 * 60 * 60  # 6 horas


def refresh_instagram_session():
    """Realiza una petición autenticada liviana a Instagram para mantener
    la sesión de la cookie compartida activa el mayor tiempo posible."""
    if not os.path.isfile(INSTAGRAM_COOKIES_FILE):
        return
    try:
        from http.cookiejar import MozillaCookieJar
        jar = MozillaCookieJar(INSTAGRAM_COOKIES_FILE)
        jar.load(ignore_discard=True, ignore_expires=True)
        resp = requests.get(
            'https://www.instagram.com/',
            cookies=jar,
            headers={
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                              '(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'
            },
            timeout=15,
        )
        logger.info(f"🔄 Refresco de sesión de Instagram: HTTP {resp.status_code}")
    except Exception as e:
        logger.warning(f"⚠️ No se pudo refrescar la sesión de Instagram: {e}")


def _instagram_session_refresh_loop():
    while True:
        time.sleep(INSTAGRAM_SESSION_REFRESH_INTERVAL)
        refresh_instagram_session()


def start_instagram_session_refresh():
    thread = threading.Thread(target=_instagram_session_refresh_loop, daemon=True)
    thread.start()


class VideoDownloaderHandler(BaseHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        self.timeout = 60
        super().__init__(*args, **kwargs)

    def log_message(self, format, *args):
        """Override para usar nuestro logger"""
        logger.info(f"{self.address_string()} - {format % args}")

    def do_GET(self):
        try:
            # Filtrar requests de DevTools que no necesitamos
            if '/.well-known/' in self.path:
                self.send_error(404)
                return

            # Limpiar la ruta de parámetros de versión (?v=...)
            clean_path = self.path.split('?')[0]
            
            # Parsear query params
            query = urlparse(self.path).query
            params = parse_qs(query)

            # Servir index.html para la raíz
            if clean_path == '/' or clean_path == '/index.html':
                self.serve_file('index.html')
            elif clean_path.endswith(('.js', '.css', '.ico', '.svg')):
                filename = clean_path.lstrip('/')
                self.serve_file(filename)
            
            # API Endpoints
            elif clean_path == '/api/download_start':
                # Generate Task ID and start thread
                url = params.get('url', [''])[0]
                filename = params.get('filename', ['video.mp4'])[0]
                download_mode = normalize_download_mode(params.get('download_mode', [''])[0])
                
                if not url or not download_mode:
                    self.send_json_response({'error': 'URL and valid download_mode required'}, 400)
                    return
                
                task_id = str(uuid.uuid4())
                download_tasks[task_id] = {
                    'status': 'starting',
                    'progress': 0,
                    'file_path': None,
                    'filename': filename,
                    'error': None
                }
                
                # Start background thread
                thread = threading.Thread(
                    target=self.process_download_task,
                    args=(task_id, url, filename, download_mode),
                    kwargs={'for_share': params.get('share', [''])[0] == '1'},
                )
                thread.daemon = True
                thread.start()
                
                self.send_json_response({'task_id': task_id})

            elif clean_path == '/api/download_cancel':
                task_id = params.get('id', [''])[0]
                if task_id in download_tasks:
                    download_tasks[task_id]['status'] = 'cancelled'
                    download_tasks[task_id]['error'] = 'Descarga cancelada por el usuario'
                    self.send_json_response({'status': 'cancelled'})
                else:
                    self.send_json_response({'error': 'Task not found'}, 404)

            elif clean_path == '/api/download_status':
                task_id = params.get('id', [''])[0]
                if task_id in download_tasks:
                    self.send_json_response(download_tasks[task_id])
                else:
                    self.send_json_response({'error': 'Task not found'}, 404)
            
            elif clean_path == '/api/download_file':
                task_id = params.get('id', [''])[0]
                if task_id in download_tasks and download_tasks[task_id]['status'] == 'completed':
                    file_path = download_tasks[task_id]['file_path']
                    filename = download_tasks[task_id]['filename']

                    if os.path.exists(file_path):
                        # inline=1 → reproducir en el visor de la tarjeta;
                        # sin el flag se comporta como siempre (descarga).
                        inline = params.get('inline', ['0'])[0] == '1'
                        self.serve_downloaded_file(file_path, filename, inline=inline)
                    else:
                        self.send_error(404, "File not found on server")
                else:
                    self.send_error(404, "Download not ready")

            # Borra el archivo temporal tras compartir (el navegador ya lo tomó
            # como blob). Así el temporal no se acumula cuando solo se comparte.
            elif clean_path == '/api/download_delete':
                task_id = params.get('id', [''])[0]
                task = download_tasks.get(task_id)
                if task:
                    fp = task.get('file_path')
                    try:
                        if fp and os.path.exists(fp):
                            os.remove(fp)
                    except Exception as e:
                        logger.warning(f"No se pudo borrar temporal {task_id}: {e}")
                    download_tasks.pop(task_id, None)
                self.send_json_response({'success': True})

            # Legacy/Direct download (keep for fallback)
            elif clean_path == '/api/download':
                self.handle_download()

            # Panel admin: actualizar la cookie compartida de Instagram sin
            # tocar Railway/terminal. Deshabilitado si no hay ADMIN_SECRET.
            elif clean_path == '/admin/cookies':
                self.serve_admin_cookies_page()
            else:
                self.send_error(404)

        except Exception as e:
            logger.error(f"Error en do_GET: {str(e)}")
            self.send_error(500)

    def process_download_task(self, task_id, url, filename, download_mode, for_share=False):
        temp_dir = "temp_downloads"
        if not os.path.exists(temp_dir):
            os.makedirs(temp_dir)
            
        try:
            download_tasks[task_id]['status'] = 'downloading'
            download_route = select_download_route(download_mode, filename)
            
            # Progress Hook for yt-dlp
            def progress_hook(d):
                # Check for cancellation
                if download_tasks.get(task_id, {}).get('status') == 'cancelled':
                    raise Exception('DownloadCancelled')

                if d['status'] == 'downloading':
                    try:
                        # Improved percentage calculation
                        if d.get('total_bytes') and d.get('downloaded_bytes'):
                           p = (d['downloaded_bytes'] / d['total_bytes']) * 100
                        elif d.get('total_bytes_estimate') and d.get('downloaded_bytes'):
                           p = (d['downloaded_bytes'] / d['total_bytes_estimate']) * 100
                        else:
                           # Fallback to string parsing, removing ANSI codes if present
                           p_str = d.get('_percent_str', '0%').replace('%','')
                           # Remove potential ANSI color codes like \x1b[0;94m
                           import re
                           ansi_escape = re.compile(r'\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])')
                           p = ansi_escape.sub('', p_str)

                        download_tasks[task_id]['progress'] = float(p)
                    except Exception as e: 
                        pass
                elif d['status'] == 'finished':
                     download_tasks[task_id]['status'] = 'download_complete'
                     download_tasks[task_id]['progress'] = 100

            # Post-processor Hook
            def pp_hook(d):
                if d['status'] == 'started':
                    download_tasks[task_id]['status'] = 'processing'
                    download_tasks[task_id]['progress'] = 0

            def is_cancelled():
                return download_tasks.get(task_id, {}).get('status') == 'cancelled'

            def lighten(path):
                """Para compartir se entrega una versión liviana (ver share_video)."""
                if not for_share:
                    return path
                if is_cancelled():
                    raise Exception('DownloadCancelled')
                download_tasks[task_id].update(status='compressing', progress=0)
                return share_video.make_share_version(
                    path, lambda p: download_tasks[task_id].update(progress=p), is_cancelled)

            # ------------------------------------------------------------------
            # Gallery Download Logic (JSON List of URLs)
            # ------------------------------------------------------------------
            is_gallery = download_route == 'gallery'
            gallery_urls = []
            try:
                if is_gallery:
                    gallery_urls = json.loads(url)
                    is_gallery = isinstance(gallery_urls, list) and bool(gallery_urls)
            except:
                is_gallery = False

            if download_route == 'gallery' and not is_gallery:
                raise ValueError("Gallery target must contain a non-empty URL list")
                
            if is_gallery:
                logger.info(f"📦 Processing Gallery Download: {len(gallery_urls)} items")
                # Ensure base filename doesn't have extension
                base_name = os.path.splitext(filename)[0]
                zip_filename = f"{base_name}.zip"
                zip_path = os.path.join(temp_dir, zip_filename)
                
                downloaded_files = []
                total_items = len(gallery_urls)
                
                try:
                    for idx, img_url in enumerate(gallery_urls):
                        if download_tasks.get(task_id, {}).get('status') == 'cancelled':
                             raise Exception('DownloadCancelled')
                             
                        # Determine extension
                        parsed_url = urlparse(img_url)
                        ext = os.path.splitext(parsed_url.path)[1]
                        if not ext: ext = ".jpg"
                        
                        # Naming: base-1.jpg, base-2.jpg ...
                        item_filename = f"{base_name}-{idx+1}{ext}"
                        item_path = os.path.join(temp_dir, item_filename)
                        
                        # Download item
                        # Use generic headers or platform specific if needed
                        headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'}
                        
                        # Special handling for X/Twitter/LinkedIn if needed
                        if 'twimg.com' in img_url:
                             pass 
                        
                        r = requests.get(img_url, stream=True, headers=headers, timeout=30)
                        
                        if r.status_code == 200:
                            with open(item_path, 'wb') as f:
                                for chunk in r.iter_content(chunk_size=8192):
                                    if chunk: f.write(chunk)
                            downloaded_files.append((item_path, item_filename))
                        else:
                            logger.warning(f"Failed to download gallery item {idx}: {img_url} ({r.status_code})")
                        
                        # Update progress
                        progress = int(((idx + 1) / total_items) * 90) # Leave 10% for zipping
                        download_tasks[task_id]['progress'] = progress
                    
                    # Create Zip
                    if downloaded_files:
                        with zipfile.ZipFile(zip_path, 'w') as zipf:
                            for file_p, file_n in downloaded_files:
                                zipf.write(file_p, file_n)
                        
                        # Cleanup individual files
                        for file_p, _ in downloaded_files:
                            try:
                                os.remove(file_p)
                            except:
                                pass
                                
                        download_tasks[task_id]['file_path'] = zip_path
                        download_tasks[task_id]['filename'] = zip_filename
                        download_tasks[task_id]['status'] = 'completed'
                        download_tasks[task_id]['progress'] = 100
                        return
                    else:
                        raise Exception("No images could be downloaded from gallery")
                        
                except Exception as e:
                     logger.error(f"Gallery download error: {str(e)}")
                     raise e

            # Validar e iniciar descarga similar a handle_download pero actualizando task
            # Detectar si es una imagen o documento (PDF) por la extensión solicitada
            is_direct_download = download_route == 'direct' and any(filename.lower().endswith(ext) for ext in ['.jpg', '.jpeg', '.png', '.webp', '.gif', '.pdf'])
            
            if download_route == 'source':
                unique_id = str(uuid.uuid4())
                filename_base = f"yt_{unique_id}"
                
                ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
                
                ydl_opts = {
                    'format': 'bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best',
                    'merge_output_format': 'mp4',
                    'ffmpeg_location': ffmpeg_exe,
                    'outtmpl': os.path.join(temp_dir, f"{filename_base}.%(ext)s"),
                    'quiet': True,
                    'no_warnings': True,
                    'nocheckcertificate': True,
                    'progress_hooks': [progress_hook],
                    'postprocessor_hooks': [pp_hook],
                    # Smart audio handling - convert only if needed by container, otherwise copy
                    # Removed forced AAC encoding to speed up transcoding
                    'postprocessors': [{
                        'key': 'FFmpegVideoConvertor',
                        'preferedformat': 'mp4',
                    }],
                    # 'postprocessor_args': {'ffmpeg': ['-c:v', 'copy', '-c:a', 'aac', '-b:a', '192k']} # REMOVED FOR SPEED
                }
                if for_share:
                    ydl_opts['format_sort'] = share_video.FORMAT_SORT
                
                try:
                    with YoutubeDL(ydl_opts) as ydl:
                        ydl.download([url])
                except Exception as e:
                    # Instagram requires authentication for most content
                    download_with_source_auth(ydl_opts, url, e)
                
                # Encontrar archivo
                final_path = os.path.join(temp_dir, f"{filename_base}.mp4")
                if not os.path.exists(final_path):
                     files = [f for f in os.listdir(temp_dir) if f.startswith(filename_base)]
                     if files: final_path = os.path.join(temp_dir, files[0])
                
                if os.path.exists(final_path):
                     download_tasks[task_id]['file_path'] = lighten(final_path)
                     download_tasks[task_id]['status'] = 'completed'
                     download_tasks[task_id]['progress'] = 100
                else:
                     raise Exception("File not found after download")

            elif download_route == 'direct':
                # Manejo de imágenes, PDFs o fallbacks
                if is_direct_download:
                    headers = {'User-Agent': 'Mozilla/5.0'}
                    r = requests.get(url, stream=True, headers=headers, timeout=60)
                    if r.status_code == 200:
                        file_path = os.path.join(temp_dir, filename)
                        total_length = r.headers.get('content-length')
                        dl = 0
                        with open(file_path, 'wb') as f:
                            for chunk in r.iter_content(chunk_size=8192):
                                if download_tasks.get(task_id, {}).get('status') == 'cancelled':
                                    r.close()
                                    raise Exception('DownloadCancelled')
                                f.write(chunk)
                                dl += len(chunk)
                                if total_length:
                                    download_tasks[task_id]['progress'] = int(dl * 100 / int(total_length))
                        
                        download_tasks[task_id]['file_path'] = file_path
                        download_tasks[task_id]['status'] = 'completed'
                        download_tasks[task_id]['progress'] = 100
                    else:
                        raise Exception(f"Error descargando imagen: {r.status_code}")

                else:
                    # Direct CDN/external/manual fallback download.
                    headers = {
                        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
                        'Referer': 'https://www.linkedin.com/' 
                    }
                    
                    logger.info(f"Fallback download via requests: {url}")
                    r = requests.get(url, stream=True, headers=headers, timeout=60)
                    
                    if r.status_code != 200:
                        logger.error(f"Failed to download: {r.status_code}")
                        raise Exception(f"Error descarga HTTP: {r.status_code}")
                    # Determinar extensión basada en el nombre de archivo solicitado
                    ext = os.path.splitext(filename)[1]
                    if not ext: ext = ".mp4"
                    final_path = os.path.join(temp_dir, f"direct_{task_id}{ext}")
                    
                    total_length = r.headers.get('content-length')
                    dl = 0
                    with open(final_path, 'wb') as f:
                        for chunk in r.iter_content(chunk_size=8192):
                            if download_tasks.get(task_id, {}).get('status') == 'cancelled':
                                r.close()
                                raise Exception('DownloadCancelled')
                            if chunk:
                                dl += len(chunk)
                                f.write(chunk)
                                if total_length:
                                    download_tasks[task_id]['progress'] = int(dl * 100 / int(total_length))
                    
                    download_tasks[task_id]['file_path'] = lighten(final_path)
                    download_tasks[task_id]['status'] = 'completed'
            else:
                raise ValueError(f"Unsupported download mode: {download_mode}")
        
        except Exception as e:
            if str(e) == 'DownloadCancelled':
                logger.info(f"Tarea {task_id} cancelada.")
            else:
                logger.error(f"Task error {task_id}: {e}")
                download_tasks[task_id]['status'] = 'error'
                download_tasks[task_id]['error'] = str(e)

    @staticmethod
    def _parse_range_header(range_header, file_size):
        """Traduce un header Range a (start, end) inclusivo, o None si no aplica.

        Devuelve 'invalid' cuando el rango es sintácticamente válido pero cae
        fuera del archivo, para poder responder 416 como manda el RFC 7233.
        Solo se soporta un rango simple: alcanza para <video> y evita tener que
        armar respuestas multipart.
        """
        if not range_header:
            return None

        units, _, spec = range_header.partition('=')
        if units.strip().lower() != 'bytes' or ',' in spec:
            return None

        start_raw, sep, end_raw = spec.strip().partition('-')
        if not sep:
            return None

        try:
            if not start_raw:
                # bytes=-N → los últimos N bytes
                suffix = int(end_raw)
                if suffix <= 0:
                    return 'invalid'
                start = max(0, file_size - suffix)
                end = file_size - 1
            else:
                start = int(start_raw)
                end = int(end_raw) if end_raw else file_size - 1
        except ValueError:
            return None

        if start >= file_size or start > end:
            return 'invalid'

        return start, min(end, file_size - 1)

    def serve_downloaded_file(self, path, filename, inline=False):
        """Sirve el archivo ya descargado.

        `inline=True` lo entrega para reproducir en un <video> en vez de bajarlo.
        Se soportan Range requests (206) porque sin eso el navegador no puede
        adelantar el video, y Safari/iOS directamente se niega a reproducir.
        """
        try:
            # Snyk Path Validation
            safe_base = os.path.realpath(os.getcwd())
            requested_path = os.path.realpath(path)

            if os.path.commonpath([safe_base, requested_path]) != safe_base:
                logger.warning(f"⛔ Attempt to serve file outside base: {path}")
                self.send_error(403)
                return

            file_size = os.path.getsize(requested_path)
            content_type, _ = mimetypes.guess_type(filename)
            if not content_type:
                content_type = 'application/octet-stream'

            disposition = 'inline' if inline else 'attachment'
            rng = self._parse_range_header(self.headers.get('Range'), file_size)

            if rng == 'invalid':
                self.send_response(416)
                self.send_header('Content-Range', f'bytes */{file_size}')
                self.end_headers()
                return

            if rng:
                start, end = rng
                length = end - start + 1
                self.send_response(206)
                self.send_header('Content-Range', f'bytes {start}-{end}/{file_size}')
            else:
                start, length = 0, file_size
                self.send_response(200)

            self.send_header('Content-Type', content_type)
            self.send_header('Content-Disposition', f'{disposition}; filename="{filename}"')
            self.send_header('Content-Length', str(length))
            self.send_header('Accept-Ranges', 'bytes')
            self.end_headers()

            with open(requested_path, 'rb') as f:
                f.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = f.read(min(8192, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            # El <video> corta la conexión al saltar de posición: es normal.
            logger.debug("Cliente cerró la conexión mientras se servía el archivo")
        except Exception as e:
            logger.error(f"Error serving file: {e}")

    def handle_download(self):
        """Descarga video usando pytubefix para YouTube (720p+) o proxy para otros"""
        temp_dir = "temp_downloads"
        if not os.path.exists(temp_dir):
            os.makedirs(temp_dir)
            
        try:
            # Parsear query params
            query = urlparse(self.path).query
            params = parse_qs(query)
            
            url = params.get('url', [''])[0]
            filename = params.get('filename', ['video.mp4'])[0]

            # SSRF Protection: Validate protocol and host
            parsed_download = urlparse(url)
            if parsed_download.scheme not in ('http', 'https'):
                self.send_error(400, "Protocolo no soportado (SSRF Protection)")
                return
            
            # Simple hostname blocklist for local dev env
            blocked_hosts = ['localhost', '127.0.0.1', '0.0.0.0', '::1']
            if parsed_download.hostname in blocked_hosts or (parsed_download.hostname and parsed_download.hostname.startswith('192.168.')):
                 self.send_error(403, "Acceso a red local no permitido (SSRF Protection)")
                 return
            
            logger.info(f"📥 Solicitud de descarga recibida:")
            logger.info(f"   🔗 URL: {url[:100]}...")
            logger.info(f"   📄 Filename: {filename}")
            
            if not url:
                self.send_error(400, "URL requerida")
                return

            # Detectar si es YouTube para usar yt-dlp CLI
            # IMPORTANTE: Los links de googlevideo.com NO son links de YouTube válidos para yt-dlp HQ.
            # Necesitamos la URL original de YouTube.
            # Detectar si es YouTube o TikTok (ambos soportados por yt-dlp para mejor calidad)
            # Detectar si es YouTube o TikTok (ambos soportados por yt-dlp para mejor calidad)
            # IMPORTANTE: Los links de googlevideo.com NO son links de YouTube válidos para yt-dlp HQ.
            is_supported_hq = any(d in url for d in ['youtube.com', 'youtu.be', 'tiktok.com', 'vm.tiktok.com', 'twitch.tv', 'pinterest.com', 'pin.it', 'pinimg.com', 'instagram.com', 'cdninstagram.com'])
            
            # Detectar si es una imagen
            is_image = any(filename.lower().endswith(ext) for ext in ['.jpg', '.jpeg', '.png', '.webp', '.gif'])
            
            if is_supported_hq and not is_image:
                logger.info(f"🚀 Iniciando descarga HQ con librerías para: {url[:100]}...")
                
                # Configuración de salida
                unique_id = str(uuid.uuid4())
                filename_base = f"yt_{unique_id}"
                final_path = os.path.join(temp_dir, f"{filename_base}.mp4")
                
                ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()

                # Opciones para la librería YoutubeDL
                # Opciones para la librería YoutubeDL
                ydl_opts = {
                    'format': 'bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best',
                    'merge_output_format': 'mp4',
                    'ffmpeg_location': ffmpeg_exe,
                    'outtmpl': os.path.join(temp_dir, f"{filename_base}.%(ext)s"),
                    'quiet': True,
                    'no_warnings': True,
                    'nocheckcertificate': True,
                    # Smart audio handling - convert only if needed by container, otherwise copy
                    'postprocessors': [{
                        'key': 'FFmpegVideoConvertor',
                        'preferedformat': 'mp4',
                    }],
                    # Removed forced AAC encoding to speed up transcoding
                    # 'postprocessor_args': {'ffmpeg': ['-c:v', 'copy', '-c:a', 'aac', '-b:a', '192k']}
                }

                try:
                    try:
                        with YoutubeDL(ydl_opts) as ydl:
                            ydl.download([url])
                    except Exception as e:
                        # Instagram requires authentication for most content
                        download_with_instagram_auth(ydl_opts, url, e)
                    
                    # Verificación del archivo final
                    if not os.path.exists(final_path):
                        # Buscar archivos alternativos (ej. si no se pudo unir y quedó .mkv o algo así)
                        files = [f for f in os.listdir(temp_dir) if f.startswith(filename_base)]
                        if files:
                            # Preferir el más grande que no sea .part
                            files = [f for f in files if not f.endswith('.part')]
                            if files:
                                final_path = os.path.join(temp_dir, sorted(files, key=lambda x: os.path.getsize(os.path.join(temp_dir, x)), reverse=True)[0])
                            else:
                                raise Exception("Descarga incompleta")
                        else:
                            raise Exception("Archivo no encontrado tras la descarga.")
                    
                    # Verificación robusta del archivo resultante
                    if not os.path.exists(final_path):
                        # Buscar cualquier archivo que empiece con el prefijo (por si cambió la extensión)
                        possible_files = [f for f in os.listdir(temp_dir) if f.startswith(filename_base)]
                        if possible_files:
                            final_path = os.path.join(temp_dir, possible_files[0])
                        else:
                            raise Exception("Descarga completada pero no se encontró el archivo final.")


                    # Enviar el archivo
                    with open(final_path, 'rb') as f:
                        self.send_response(200)
                        self.send_header('Content-Type', 'video/mp4')
                        self.send_header('Content-Disposition', f'attachment; filename="{filename}"')
                        self.send_header('Content-Length', str(os.path.getsize(final_path)))
                        self.end_headers()
                        
                        # Streaming para evitar cargar archivos gigantes en RAM
                        while True:
                            chunk = f.read(8192)
                            if not chunk: break
                            self.wfile.write(chunk)
                        
                        logger.info(f"📤 Video enviado (HQ): {filename}")
                    return

                except Exception as e:
                    logger.error(f"❌ Error en descarga CLI: {str(e)}")
                    self.send_error(500, f"Error en descarga: {str(e)}")
                finally:
                    # Limpieza
                    files = [f for f in os.listdir(temp_dir) if f.startswith(filename_base)]
                    for f in files:
                        try: os.remove(os.path.join(temp_dir, f))
                        except: pass


            else:
                # Lógica legacy para otros sitios (proxy directo usando requests)
                logger.info(f"Descarga proxy estándar para: {url}")
                headers = {
                    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
                }
                r = requests.get(url, stream=True, headers=headers, timeout=30)
                
                self.send_response(200)
                self.send_header('Content-Type', r.headers.get('Content-Type', 'video/mp4'))
                self.send_header('Content-Disposition', f'attachment; filename="{filename}"')
                if 'Content-Length' in r.headers:
                    self.send_header('Content-Length', r.headers['Content-Length'])
                self.end_headers()
                
                for chunk in r.iter_content(chunk_size=8192):
                    if chunk:
                        self.wfile.write(chunk)

        except Exception as e:
            logger.error(f"Error general en descarga: {str(e)}")
            if not self.wfile.closed:
                self.send_error(500, f"Error: {str(e)}")

    def do_POST(self):
        try:
            # Obtener el path sin el / inicial
            path = self.path.lstrip('/')

            # Manejar endpoints de API
            if path == 'api/validate':
                self.handle_validate()
            elif path == 'api/extract':
                self.handle_extract()
            elif path == 'api/admin/cookies':
                self.handle_admin_cookies_save()
            elif path == 'api/admin/set-fallback':
                self.handle_set_fallback()
            else:
                logger.warning(f"Endpoint no encontrado: {path}")
                self.send_error(404)

        except Exception as e:
            logger.error(f"Error en do_POST: {str(e)}")
            logger.error(traceback.format_exc())
            self.send_json_response(
                {'success': False, 'error': 'Error del servidor'}, 500)

    def serve_file(self, filename):
        """Sirve archivos estáticos con headers apropiados y protección de Path Traversal"""
        try:
            # Decodificar URL (ej. %20 -> espacio)
            filename = unquote(filename)

            # Protección estricta: No permitir navegación hacia arriba
            if '..' in filename:
                logger.warning(f"⛔ Intento de Path Traversal bloqueado (..): {filename}")
                self.send_error(403)
                return

            # Protección contra Path Traversal (Resolución)
            safe_base = os.path.realpath(os.getcwd())
            
            # Evitar rutas absolutas que ignoren safe_base en os.path.join
            if os.path.isabs(filename):
                 logger.warning(f"⛔ Intento de Path Traversal bloqueado (ruta absoluta): {filename}")
                 self.send_error(403)
                 return

            requested_path = os.path.realpath(os.path.join(safe_base, filename))
            
            # Verificación robusta usando commonpath para evitar errores de prefijo
            try:
                common = os.path.commonpath([safe_base, requested_path])
            except ValueError:
                logger.warning(f"⛔ Intento de Path Traversal bloqueado (drive mismatch): {filename}")
                self.send_error(403)
                return

            if common != safe_base:
                logger.warning(f"⛔ Intento de Path Traversal bloqueado (scope/commonpath): {filename}")
                self.send_error(403, "Forbidden")
                return

            if not os.path.exists(requested_path):
                logger.warning(f"Archivo no encontrado: {filename}")
                self.send_error(404)
                return
            
            if not os.path.isfile(requested_path):
                 self.send_error(403)
                 return

            with open(requested_path, 'rb') as f:
                content = f.read()

            # Determinar content-type
            if filename.endswith('.html'):
                content_type = 'text/html; charset=utf-8'
            elif filename.endswith('.js'):
                content_type = 'application/javascript; charset=utf-8'
            elif filename.endswith('.css'):
                content_type = 'text/css; charset=utf-8'
            elif filename.endswith('.ico'):
                content_type = 'image/x-icon'
            elif filename.endswith('.svg'):
                content_type = 'image/svg+xml'
            else:
                content_type = 'application/octet-stream'

            self.send_response(200)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(content)))
            self.send_header('Cache-Control', 'no-cache')
            self.end_headers()
            self.wfile.write(content)

            logger.debug(f"Archivo servido: {filename}")

        except Exception as e:
            logger.error(f"Error sirviendo archivo {filename}: {str(e)}")
            self.send_error(500)

    def handle_validate(self):
        """Valida URLs para compatibilidad con el frontend actual"""
        try:
            content_length = int(self.headers['Content-Length'])
            post_data = self.rfile.read(content_length).decode('utf-8')
            data = json.loads(post_data)

            url = data.get('url', '').strip()
            if not url:
                self.send_json_response(
                    {'success': False, 'error': 'URL requerida'}, 400)
                return

            # Validación básica de protocolo
            parsed = urlparse(url)
            if parsed.scheme not in ('http', 'https'):
                self.send_json_response(
                    {'success': False, 'error': 'Protocolo no válido'}, 400)
                return

            # lnkd.in/p/... -> URL real de linkedin.com (el front extrae con la que devolvemos)
            url = expand_short_link(url)

            # Validar URL según plataforma
            if any(domain in url for domain in ['threads.com', 'threads.net', 'instagram.com', 'cdninstagram.com', 'linkedin.com', 'x.com', 'twitter.com', 'tiktok.com', 'facebook.com', 'fb.watch', 'youtube.com', 'youtu.be', 'm.youtube.com', 'twitch.tv', 'twitch.com', 'pinterest.com', 'pin.it']):
                self.send_json_response({
                    'success': True,
                    'url': url,
                    'message': 'URL válida'
                })
            else:
                self.send_json_response({
                    'success': False,
                    'error': 'Enlace no reconocido. Verifica que sea de una plataforma soportada (Instagram, TikTok, YouTube, Pinterest, etc.).'
                }, 400)

        except Exception as e:
            logger.error(f"Error en validate: {str(e)}")
            self.send_json_response({'success': False, 'error': str(e)}, 500)

    def handle_extract(self):
        """Maneja requests de extracción de video"""
        try:
            content_length = int(self.headers['Content-Length'])
            post_data = self.rfile.read(content_length).decode('utf-8')
            data = json.loads(post_data)

            url = data.get('url', '').strip()
            if not url:
                self.send_json_response(
                    {'success': False, 'error': 'URL requerida'}, 400)
                return

            # Validación básica de protocolo SSFR
            parsed = urlparse(url)
            if parsed.scheme not in ('http', 'https'):
                 self.send_json_response({'success': False, 'error': 'URL inválida (protocolo)'}, 400)
                 return

            url = expand_short_link(url)
            logger.info(f"Extrayendo video de: {url}")

            # Determinar plataforma y extraer
            result = self.extract_video_info(url)

            # Si falló por exigir login (o es Threads, que necesita el navegador
            # de casa) y hay un backend residencial vigente, reenviamos el pedido
            # allá. El header X-No-Forward evita que la casa reenvíe de vuelta.
            if (not result.get('success')
                    and self.headers.get('X-No-Forward') != '1'
                    and (result.get('needs_remote')
                         or self._looks_login_gated(result.get('error', '')))):
                forwarded = self._forward_to_remote(url)
                if forwarded is not None:
                    result = forwarded
                else:
                    # Se necesitaba el backend residencial (PC de casa) y no está
                    # disponible: marcarlo explícito para que el front muestre
                    # "Servidor OFF" en vez de un error genérico.
                    result['server_off'] = True

            if result['success']:
                # Log detallado con información de video
                platform = result.get('platform', 'Desconocida')
                title = result.get('title', 'Sin título')[:50]
                quality = result.get(
                    'quality_label', result.get('video_quality', 'N/A'))
                filesize = result.get('filesize', 'N/A')
                duration = result.get('duration', 0)

                logger.info(f"✅ Extracción exitosa para: {url}")
                logger.info(f"   📺 Plataforma: {platform}")
                logger.info(f"   🎬 Título: {title}...")
                logger.info(f"   🎯 Resolución: {quality}")
                logger.info(f"   📁 Tamaño: {filesize}")
                logger.info(f"   ⏱️ Duración: {duration}s")

                self.send_json_response(result)
            else:
                logger.warning(f"Error extrayendo {url}: {result['error']}")
                self.send_json_response(result, 400)

        except json.JSONDecodeError:
            logger.error("Error decodificando JSON del request")
            self.send_json_response(
                {'success': False, 'error': 'JSON inválido'}, 400)
        except Exception as e:
            logger.error(f"Error en handle_extract: {str(e)}")
            logger.error(traceback.format_exc())
            self.send_json_response(
                {'success': False, 'error': f'Error del servidor: {str(e)}'}, 500)

    @staticmethod
    def _looks_login_gated(error_msg):
        """True si el error indica que el contenido exige iniciar sesión."""
        e = (error_msg or '').lower()
        return any(s in e for s in (
            'iniciar sesi', 'requiere login', 'login required',
            'no se pudieron obtener cookies', 'empty media response',
            'registered users', 'requiere sesión', 'requiere sesion',
        ))

    def _forward_to_remote(self, url):
        """Reenvía la extracción al backend residencial (PC de casa) si hay una
        URL vigente registrada. Devuelve el JSON de resultado o None."""
        fb_url = _remote_fallback.get('url')
        fresh = (time.time() - _remote_fallback.get('updated_at', 0)) < REMOTE_FALLBACK_TTL
        if not fb_url or not fresh:
            return None
        try:
            logger.info(f"↪️ Reenviando a backend residencial: {fb_url}")
            r = requests.post(
                fb_url.rstrip('/') + '/api/extract',
                json={'url': url},
                headers={'X-No-Forward': '1'},
                timeout=90,
            )
            return r.json()
        except Exception as e:
            logger.warning(f"⚠️ Falló el reenvío al backend residencial: {e}")
            return None

    def handle_set_fallback(self):
        """La PC de casa registra/renueva su URL de túnel acá (protegido por
        ADMIN_SECRET). Railway la usa para reenviar el contenido con login."""
        try:
            content_length = int(self.headers['Content-Length'])
            data = json.loads(self.rfile.read(content_length).decode('utf-8'))
        except (json.JSONDecodeError, KeyError, ValueError):
            self.send_json_response({'success': False, 'error': 'JSON inválido'}, 400)
            return

        secret = data.get('secret', '')
        if not ADMIN_SECRET or not hmac.compare_digest(secret, ADMIN_SECRET):
            self.send_json_response({'success': False, 'error': 'Clave incorrecta'}, 403)
            return

        fb_url = (data.get('url') or '').strip()
        _is_local = fb_url.startswith(('http://localhost', 'http://127.0.0.1'))
        if not (fb_url.startswith('https://') or _is_local):
            self.send_json_response({'success': False, 'error': 'URL inválida'}, 400)
            return

        _remote_fallback['url'] = fb_url
        _remote_fallback['updated_at'] = time.time()
        logger.info(f"🏠 Backend residencial registrado: {fb_url}")
        self.send_json_response({'success': True})

    def serve_admin_cookies_page(self):
        """Sirve un formulario simple para actualizar la cookie compartida
        de Instagram sin necesitar acceso a Railway/terminal."""
        if not ADMIN_SECRET:
            self.send_error(403, "Panel admin deshabilitado (falta ADMIN_SECRET)")
            return

        html = """<!DOCTYPE html>
<html lang="es"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Admin - Cookies</title>
<style>
body{font-family:sans-serif;max-width:640px;margin:40px auto;padding:0 16px;background:#111;color:#eee}
h1{font-size:1.3rem} textarea{width:100%;height:220px;font-family:monospace;font-size:0.85rem}
input,button{padding:10px;margin:6px 0;width:100%;box-sizing:border-box}
button{cursor:pointer;background:#0077B5;color:#fff;border:none;border-radius:4px;font-weight:600}
#msg{margin-top:10px;font-weight:bold}
code{background:#222;padding:1px 5px;border-radius:3px}
</style></head><body>
<h1>Actualizar cookies</h1>
<p>Exportá tus cookies con la extensión "Get cookies.txt LOCALLY" (desde tu
navegador logueado en cada red) y adjuntá los <code>.txt</code> tal como los
guarda, sin renombrar (ej. <code>www.linkedin.com_cookies.txt</code>).</p>
<input type="password" id="secret" placeholder="Clave de administrador">
<input type="file" id="files" accept=".txt" multiple>
<p>O pegá el contenido de la cookie de Instagram:</p>
<textarea id="cookies" placeholder="# Netscape HTTP Cookie File..."></textarea>
<button onclick="save()">Guardar</button>
<div id="msg"></div>

<script>
async function save() {
  const secret = document.getElementById('secret').value;
  const cookies = document.getElementById('cookies').value;
  const msg = document.getElementById('msg');
  msg.textContent = 'Guardando...';
  try {
    const files = await Promise.all([...document.getElementById('files').files]
      .map(async f => ({name: f.name, content: await f.text()})));
    const res = await fetch('/api/admin/cookies', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({secret, cookies, files})
    });
    const data = await res.json();
    msg.textContent = data.success ? '✅ Cookies actualizadas' : ('❌ ' + (data.error || 'Error'));
  } catch (e) {
    msg.textContent = '❌ Error de red: ' + e.message;
  }
}
</script></body></html>"""
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(html.encode('utf-8'))))
        # Nunca cachear: esta página refleja estado del servidor en vivo
        # (login en curso, etc.) y su JS cambia con cada deploy.
        self.send_header('Cache-Control', 'no-store, no-cache, must-revalidate')
        self.end_headers()
        self.wfile.write(html.encode('utf-8'))

    @staticmethod
    def _normalize_netscape_cookies(text):
        """Repara cookies pegadas donde los TABS se convirtieron en espacios.

        El formato Netscape es estricto: separa sus 7 campos con tabs. Al
        copiar/pegar (editor, textarea, portapapeles) los tabs suelen volverse
        espacios, y entonces yt-dlp no parsea la cookie y devuelve "empty media
        response" -- indistinguible de un rechazo real. Acá reconstruimos los
        tabs para que la cookie sea válida sin importar cómo se pegó.
        """
        out = []
        for raw in text.splitlines():
            line = raw.rstrip('\r')
            if not line.strip() or line.lstrip().startswith('#'):
                out.append(line)
                continue
            # Si ya tiene los 7 campos tabulados, no la tocamos.
            if line.count('\t') >= 6:
                out.append(line)
                continue
            parts = re.split(r'\s+', line.strip())
            if len(parts) >= 7:
                # Los primeros 6 campos no llevan espacios; el valor (7º) sí puede.
                out.append('\t'.join(parts[:6] + [' '.join(parts[6:])]))
            else:
                out.append(line)  # no reparable: yt-dlp la ignora sola
        return '\n'.join(out) + '\n'

    def handle_admin_cookies_save(self):
        """Guarda las cookies del panel admin (archivos adjuntos y/o el texto
        pegado de Instagram), protegido por ADMIN_SECRET (comparación en tiempo
        constante)."""
        try:
            content_length = int(self.headers['Content-Length'])
            if content_length > ADMIN_COOKIES_MAX_BYTES:
                self.send_json_response({'success': False, 'error': 'Archivos demasiado grandes'}, 413)
                return
            post_data = self.rfile.read(content_length).decode('utf-8')
            data = json.loads(post_data)

            secret = data.get('secret', '')
            cookies_content = data.get('cookies', '')
            files = data.get('files') or []

            if not ADMIN_SECRET or not hmac.compare_digest(secret, ADMIN_SECRET):
                logger.warning("⛔ Intento de acceso al panel admin con clave incorrecta")
                self.send_json_response({'success': False, 'error': 'Clave incorrecta'}, 403)
                return

            if not isinstance(files, list):
                self.send_json_response({'success': False, 'error': 'JSON inválido'}, 400)
                return
            for item in files:
                try:
                    path = save_cookie_file(item.get('name'), item.get('content'))
                except (ValueError, AttributeError) as e:
                    self.send_json_response({'success': False, 'error': str(e)}, 400)
                    return
                logger.info(f"✅ Cookies guardadas vía panel admin: {os.path.basename(path)}")
            if files and not cookies_content.strip():
                self.send_json_response({'success': True})
                return

            if not cookies_content.strip():
                self.send_json_response({'success': False, 'error': 'Contenido de cookies vacío'}, 400)
                return

            # Reparar tabs perdidos en el copiar/pegar (ver _normalize...).
            cookies_content = self._normalize_netscape_cookies(cookies_content)

            os.makedirs(os.path.dirname(INSTAGRAM_COOKIES_FILE), exist_ok=True)
            with open(INSTAGRAM_COOKIES_FILE, 'w', encoding='utf-8') as f:
                f.write(cookies_content)

            logger.info("✅ Cookies de Instagram actualizadas vía panel admin")
            self.send_json_response({'success': True})
        except json.JSONDecodeError:
            self.send_json_response({'success': False, 'error': 'JSON inválido'}, 400)
        except Exception as e:
            logger.error(f"Error en handle_admin_cookies_save: {str(e)}")
            self.send_json_response({'success': False, 'error': 'Error del servidor'}, 500)

    def extract_video_info(self, url):
        """Extrae información del video según la plataforma"""
        try:
            # Detectar plataforma e inicializar extractor
            if 'threads.com' in url or 'threads.net' in url:
                extractor = ThreadsExtractor()
                platform = 'threads'
            elif 'instagram.com' in url or 'cdninstagram.com' in url:
                extractor = InstagramExtractor()
                platform = 'instagram'
            elif 'twitch.tv' in url or 'twitch.com' in url:
                extractor = TwitchExtractor()
                platform = 'twitch'
            elif 'linkedin.com' in url:
                extractor = LinkedInExtractor()
                platform = 'linkedin'
            elif 'x.com' in url or 'twitter.com' in url:
                extractor = XExtractor()
                platform = 'x'
            elif 'tiktok.com' in url:
                extractor = TikTokExtractor()
                platform = 'tiktok'
            elif 'facebook.com' in url or 'fb.watch' in url:
                extractor = FacebookExtractor()
                platform = 'facebook'
            elif 'youtube.com' in url or 'youtu.be' in url or 'm.youtube.com' in url:
                extractor = YouTubeExtractor()
                platform = 'youtube'
            elif 'pinterest.com' in url or 'pin.it' in url:
                extractor = PinterestExtractor()
                platform = 'pinterest'
            else:
                return {
                    'success': False,
                    'error': 'Plataforma no soportada. Verifica que el enlace sea correcto.'
                }

            # Extraer video usando el método extract_info del extractor
            result = extractor.extract_info(url)

            if result.get('success'):
                result['platform'] = platform
                return normalize_extraction_result(result, url, platform)
            else:
                # Se preservan needs_login/login_platform/suggestion si el
                # extractor los puso -- el frontend los usa para mostrar un
                # mensaje claro cuando el contenido exige sesión.
                result['success'] = False
                result.setdefault('error', f'Error extrayendo video de {platform}')
                return result

        except Exception as e:
            logger.error(f"Error extrayendo video de {url}: {str(e)}")
            return {
                'success': False,
                'error': f'Error procesando URL: {str(e)}'
            }

    def send_json_response(self, data, status=200):
        """Envía respuesta JSON con headers apropiados"""
        try:
            response = json.dumps(data, ensure_ascii=False).encode('utf-8')

            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(response)))
            
            # CORS policy reflection
            origin = self.headers.get('Origin', '*')
            self.send_header('Access-Control-Allow-Origin', origin)
            
            self.send_header('Access-Control-Allow-Methods',
                             'GET, POST, OPTIONS')
            self.send_header('Access-Control-Allow-Headers', 'Content-Type')
            self.send_header('Cache-Control', 'no-cache')
            self.end_headers()

            self.wfile.write(response)
        except Exception as e:
            logger.error(f"Error enviando respuesta JSON: {str(e)}")

    def do_OPTIONS(self):
        """Maneja requests CORS preflight"""
        self.send_response(200)
        
        # CORS policy reflection
        origin = self.headers.get('Origin', '*')
        self.send_header('Access-Control-Allow-Origin', origin)
        
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')
        self.end_headers()


def run_server():
    """Inicia el servidor con configuración optimizada"""
    try:
        # Configuración del servidor
        host = '0.0.0.0'  # Escucha en todas las interfaces
        port = int(os.environ.get('PORT', 8000))  # Puerto dinámico para Railway/Heroku

        server = ThreadedHTTPServer((host, port), VideoDownloaderHandler)
        server.timeout = 60

        start_instagram_session_refresh()

        logger.info("=" * 60)
        logger.info("Video Downloader Server - High Quality Fix")
        logger.info("=" * 60)
        logger.info(f"Servidor iniciado en http://{host}:{port}")
        logger.info(f"Acceso local: http://localhost:{port}")
        logger.info(f"Acceso red: http://192.168.1.50:{port}")
        logger.info("Endpoints disponibles:")
        logger.info("  POST /api/validate - Validar URLs")
        logger.info("  POST /api/extract - Extraer videos")
        logger.info("Presiona Ctrl+C para detener")
        logger.info("=" * 60)

        server.serve_forever()

    except KeyboardInterrupt:
        logger.info("Servidor detenido por usuario")
    except OSError as e:
        if e.errno == 98 or "Address already in use" in str(e):
            logger.error(f"Puerto {port} ya está en uso")
            logger.info("Ejecuta: taskkill /f /im python.exe")
        else:
            logger.error(f"Error del sistema: {e}")
    except Exception as e:
        logger.error(f"Error inesperado: {e}")
        logger.error(traceback.format_exc())
    finally:
        try:
            server.server_close()
            logger.info("Servidor cerrado correctamente")
        except:
            pass


if __name__ == '__main__':
    # Verificar extractores disponibles
    print("Verificando extractores...")

    try:
        from instagram.insta_extractor import InstagramExtractor
        print("Instagram extractor: OK")
    except Exception as e:
        print(f"Instagram extractor error: {e}")

    try:
        from linkedin.linkedin_extractor import LinkedInExtractor
        print("LinkedIn extractor: OK")
    except Exception as e:
        print(f"LinkedIn extractor error: {e}")

    try:
        from x.x_extractor import XExtractor
        print("X/Twitter extractor: OK")
    except Exception as e:
        print(f"X/Twitter extractor error: {e}")

    try:
        from tiktok.tiktok_extractor import TikTokExtractor
        print("TikTok extractor: OK")
    except Exception as e:
        print(f"TikTok extractor error: {e}")

    try:
        from facebook.facebook_extractor import FacebookExtractor
        print("Facebook extractor: OK")
    except Exception as e:
        print(f"Facebook extractor error: {e}")

    try:
        from twitch.twitch_extractor import TwitchExtractor
        print("Twitch extractor: OK")
    except Exception as e:
        print(f"Twitch extractor error: {e}")

    try:
        from pinterest.pinterest_extractor import PinterestExtractor
        print("Pinterest extractor: OK")
    except Exception as e:
        print(f"Pinterest extractor error: {e}")

    try:
        from youtube.youtube_extractor import YouTubeExtractor
        print("YouTube extractor: OK")
    except Exception as e:
        print(f"YouTube extractor error: {e}")

    print()
    run_server()
