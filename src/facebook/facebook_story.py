"""Historias (stories) de Facebook vía navegador headless.

yt-dlp no tiene extractor de historias: con /stories/ falla con "Cannot parse
data" y los fallbacks de reels no aplican. La página de la historia, abierta
con la sesión de Meta, trae en su JSON "progressive_urls" (MP4 con audio, HD y
SD). Igual que Threads, abrimos un Chromium real con las cookies compartidas y
leemos esas URLs.

Solo se usa para historias: reels, videos y watch siguen el flujo de yt-dlp.
Playwright se importa PEREZOSAMENTE: sin él (Railway) se devuelve needs_remote
y el servidor reenvía el pedido a la PC de casa.
"""

import re
from typing import Any, Dict, List, Optional
from urllib.parse import urljoin

import requests

from common.url_guard import host_and_path
from threads.threads_extractor import ThreadsExtractor, _UA, _unescape

# Sin Sec-Fetch-Mode: navigate, /share/ responde 400 en vez de redirigir.
_NAV_HEADERS = {
    'User-Agent': _UA,
    'Accept': 'text/html',
    'Sec-Fetch-Mode': 'navigate',
    'Sec-Fetch-Dest': 'document',
    'Sec-Fetch-Site': 'none',
}
_PROGRESSIVE_RE = re.compile(
    r'"progressive_url"\s*:\s*"([^"]+)"[^{}]*?"metadata"\s*:\s*\{[^{}]*?"quality"\s*:\s*"(\w+)"')


# Exige el número de historia: /stories/ a secas abriría las de la propia cuenta.
_STORY_PATH_RE = re.compile(r'/stories/\d+(/|$)', re.ASCII)

# Un /share/ puede normalizar antes el host (m. -> www.); más saltos es un bucle.
_MAX_SHARE_HOPS = 3


def _facebook_path(url: str) -> str:
    """Path de la URL si es de facebook.com o un subdominio; '' si no."""
    host, path = host_and_path(url)
    return path if host == 'facebook.com' or host.endswith('.facebook.com') else ''


def is_story_url(url: str) -> bool:
    return bool(_STORY_PATH_RE.match(_facebook_path(url)))


def resolve_story_url(url: str) -> Optional[str]:
    """URL de la historia si el link es una historia; None si no lo es.

    Un /share/ se resuelve leyendo sus redirecciones una por una (no hace falta
    sesión), sin salir nunca de Facebook. Ante cualquier error lo registra,
    devuelve None y el link sigue el flujo normal de Facebook.
    """
    if is_story_url(url):
        return url
    for _ in range(_MAX_SHARE_HOPS):
        if not _facebook_path(url).startswith('/share/'):
            return None
        try:
            resp = requests.get(url, headers=_NAV_HEADERS, timeout=10, allow_redirects=False)
            location = urljoin(url, resp.headers.get('location', '') or '')
        except Exception as e:
            print(f"⚠️ No se pudo resolver el link de Facebook {url}: {e}")
            return None
        if resp.status_code not in (301, 302, 303, 307, 308):
            print(f"⚠️ El link de Facebook {url} no redirigió (HTTP {resp.status_code})")
            return None
        if is_story_url(location):
            return location
        url = location
    if _facebook_path(url).startswith('/share/'):
        print(f"⚠️ Demasiadas redirecciones en el link de Facebook {url}")
    return None


def find_story_video(html: str) -> List[str]:
    """URLs MP4 progresivas (con audio) de la historia, HD primero."""
    found = []
    for raw, quality in _PROGRESSIVE_RE.findall(html or ''):
        url = _unescape(raw)
        if url not in [u for _, u in found]:
            found.append((0 if quality.upper() == 'HD' else 1, url))
    found.sort(key=lambda item: item[0])
    return [u for _, u in found]


def extract_story(url: str) -> Dict[str, Any]:
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        # Mismo criterio que Threads: sin frases de "login" (no dispara el
        # modal de cookies); el reenvío a la casa se activa por needs_remote.
        return {
            "success": False,
            "error": ("Las historias de Facebook no están disponibles ahora mismo. "
                      "El servidor de descargas está apagado; probá de nuevo en un rato."),
            "needs_remote": True,
        }

    print(f"🔍 Extrayendo historia de Facebook con navegador: {url}")
    bodies = []
    load_failed = False

    def on_response(resp):
        try:
            ct = resp.headers.get('content-type', '')
            if 'html' in ct or 'json' in ct or 'javascript' in ct:
                if '/stories/' in resp.url or 'graphql' in resp.url:
                    bodies.append(resp.text())
        except Exception:
            pass

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=True,
                args=['--no-sandbox', '--disable-dev-shm-usage', '--disable-gpu',
                      '--disable-blink-features=AutomationControlled'],
            )
            context = browser.new_context(user_agent=_UA, locale='es-AR',
                                          viewport={'width': 1280, 'height': 900})
            # Mismo conversor de cookies de Meta que Threads (no duplicarlo).
            cookies = ThreadsExtractor._playwright_cookies()  # pylint: disable=protected-access
            if cookies:
                context.add_cookies(cookies)
            page = context.new_page()
            page.on('response', on_response)
            try:
                page.goto(url, timeout=45000, wait_until='domcontentloaded')
            except Exception as e:
                load_failed = True
                print(f"⚠️ goto historia Facebook: {e}")
            page.wait_for_timeout(3000)
            urls = find_story_video('\n'.join(bodies))
            if not urls:
                page.wait_for_timeout(4000)
                urls = find_story_video('\n'.join(bodies) + page.content())
            logged_out = '/login' in page.url
            browser.close()
    except Exception as e:
        print(f"❌ Error historia Facebook: {e}")
        return {"success": False, "error": f"Error al extraer la historia de Facebook: {str(e)[:120]}"}

    if not urls and load_failed and not logged_out:
        return {
            "success": False,
            "error": "No se pudo cargar la historia de Facebook (la página tardó demasiado o falló la conexión). "
                     "Probá de nuevo en un rato.",
        }
    if not urls:
        return {
            "success": False,
            "error": ("La historia de Facebook requiere iniciar sesión: cargá las cookies de Facebook."
                      if logged_out else
                      "No se encontró video en la historia de Facebook (¿es una foto o ya venció?)."),
            "suggestion": "Las historias duran 24 horas y solo se ven con la sesión de Facebook cargada.",
        }

    print(f"✅ Historia de Facebook: {len(urls)} versión(es) MP4")
    return {
        "success": True,
        "data": {
            "title": "Historia de Facebook",
            "uploader": "Facebook",
            "duration": 0,
            "description": "Historia de Facebook",
            "video_formats": [{"url": u, "format_note": "HD" if i == 0 and len(urls) > 1 else "Facebook"}
                              for i, u in enumerate(urls)],
        },
    }
