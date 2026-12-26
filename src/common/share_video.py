"""Versión liviana de un video para compartir en redes.

Chrome rechaza navigator.share() con más de 50 MB, y varias apps no reproducen
AV1 o VP9. Para compartir se entrega un H.264 de hasta 720p con el bitrate
limitado; la descarga normal conserva la mejor calidad.
"""

import logging
import os
import re
import subprocess
import threading
from typing import Any, Callable, Dict, List, Optional

import imageio_ffmpeg

logger = logging.getLogger(__name__)

SHORT_SIDE = 720
VIDEO_KBPS = 1000
AUDIO_KBPS = 96
# Con menos bitrate un 720p se ve mal: se entrega el original sin convertir.
MIN_VIDEO_KBPS = 400
# El límite de Chrome es 50 MB; el margen cubre el contenedor y los picos.
MAX_BYTES = 46 * 1024 * 1024

# Orden de yt-dlp: "res" es el lado menor, así que también sirve para verticales.
FORMAT_SORT = [f'res:{SHORT_SIDE}', 'vcodec:h264']

# Convertir usa toda la CPU: más de dos a la vez frenaría el servidor.
_SLOTS = threading.Semaphore(2)


def probe(path: str) -> Dict[str, Any]:
    """Duración, tamaño y códecs de un video ({} si no se puede leer)."""
    out = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), '-hide_banner', '-i', path], check=False,
                         capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60).stderr
    duration = re.search(r'Duration: (\d+):(\d+):([\d.]+)', out)
    video = re.search(r'Stream #.*?Video: (\w+).*?[ ,](\d{2,5})x(\d{2,5})', out)
    audio = re.search(r'Stream #.*?Audio: (\w+)', out)
    if not duration or not video:
        return {}
    hours, minutes, seconds = duration.groups()
    return {
        'duration': int(hours) * 3600 + int(minutes) * 60 + float(seconds),
        'vcodec': video.group(1),
        'width': int(video.group(2)),
        'height': int(video.group(3)),
        'acodec': audio.group(1) if audio else None,
    }


def target_kbps(duration: float) -> Optional[int]:
    """Bitrate de video para no pasar de MAX_BYTES; None si quedaría muy bajo."""
    fits = MAX_BYTES * 8 / 1000 / max(duration, 1) - AUDIO_KBPS
    return int(min(VIDEO_KBPS, fits)) if fits >= MIN_VIDEO_KBPS else None


def _is_light(info: Dict[str, Any], size: int, kbps: int) -> bool:
    return (info['vcodec'] == 'h264' and info['acodec'] in ('aac', None)
            and min(info['width'], info['height']) <= SHORT_SIDE
            and size <= MAX_BYTES
            and size * 8 / 1000 <= (kbps + AUDIO_KBPS) * 1.2 * max(info['duration'], 1))


def _video_args(info: Dict[str, Any], kbps: int) -> List[str]:
    # Lado menor a 720 sin agrandar; -2 y /2*2 dan medidas pares (las exige H.264).
    short = f"trunc(min({SHORT_SIDE},{{}})/2)*2"
    scale = (f"scale=-2:'{short.format('ih')}'" if info['width'] > info['height']
             else f"scale='{short.format('iw')}':-2")
    return ['-vf', scale, '-fpsmax', '30', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '27',
            '-maxrate', f'{kbps}k', '-bufsize', f'{kbps * 2}k', '-pix_fmt', 'yuv420p']


def _remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def make_share_version(path: str, on_progress: Callable[[float], None] = lambda _p: None,
                       is_cancelled: Callable[[], bool] = lambda: False) -> str:
    """Convierte ``path`` a la versión liviana y devuelve la ruta a entregar.

    Si ya es liviana, es demasiado larga o la conversión falla, devuelve el
    archivo original sin tocar. Al convertir (o cancelar) borra el original.
    """
    info = probe(path)
    kbps = target_kbps(info['duration']) if info else None
    if not kbps or _is_light(info, os.path.getsize(path), kbps):
        return path

    out = os.path.splitext(path)[0] + '_share.mp4'
    cmd = [imageio_ffmpeg.get_ffmpeg_exe(), '-y', '-v', 'error', '-nostats', '-progress', 'pipe:1', '-i', path,
           '-map', '0:v:0', '-map', '0:a:0?', *_video_args(info, kbps),
           '-c:a', 'aac', '-b:a', f'{AUDIO_KBPS}k', '-ac', '2', '-movflags', '+faststart', out]
    errors: List[str] = []
    with _SLOTS, subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  text=True, encoding='utf-8', errors='replace') as proc:
        for line in proc.stdout:
            if is_cancelled():
                proc.kill()
                break
            key, _, value = line.strip().partition('=')
            if key == 'out_time_us' and value.isdigit():
                on_progress(min(100.0, int(value) / 10_000 / max(info['duration'], 0.1)))
            elif not re.fullmatch(r'[a-z0-9_]+', key):
                errors.append(line.strip())
    if is_cancelled():
        _remove(out)
        _remove(path)
        raise Exception('DownloadCancelled')  # la tarea lo reconoce por este texto
    if proc.returncode != 0 or not os.path.exists(out):
        logger.error("No se pudo aligerar el video: %s", ' | '.join(errors[-3:]))
        _remove(out)
        return path
    _remove(path)
    return out
