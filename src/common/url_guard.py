"""Validación de los links que se abren con el navegador de la PC de casa.

El enrutado por plataforma busca el dominio como texto dentro de la URL, así que
"http://otro-sitio/?threads.com" también llega a un extractor. Antes de abrir un
link con Playwright hay que confirmar a qué host va de verdad.
"""

from typing import Tuple
from urllib.parse import urlparse


def host_and_path(url: str) -> Tuple[str, str]:
    """(host, path) de una URL http(s) que Chromium lee igual que urlparse.

    Devuelve ('', '') si no es confiable. Se rechazan "\\" y "@" porque Chromium
    y urlparse no leen igual el host, y los segmentos "." y ".." (también como
    %2e) porque Chromium los colapsa y abriría otra ruta.
    """
    try:
        parsed = urlparse(url or '')
        host = parsed.hostname or ''
    except ValueError:
        return '', ''
    if parsed.scheme not in ('http', 'https') or '\\' in url or '@' in parsed.netloc:
        return '', ''
    if {'.', '..'} & set(parsed.path.lower().replace('%2e', '.').split('/')):
        return '', ''
    return host, parsed.path
