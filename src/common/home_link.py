"""Enlace con la PC de casa, que resuelve los links que este servidor no puede.

La conexión siempre la abre la PC: pregunta si hay un link pendiente y, cuando lo resuelve,
manda la respuesta. Así no necesita una dirección pública. Todo vive en memoria: si el
servidor reinicia, la PC vuelve a conectarse sola.
"""

import logging
import threading
import time
import uuid
from collections import deque

logger = logging.getLogger(__name__)

POLL_SECONDS = 10   # cuánto se deja esperando a la PC cuando no hay links
GRACE_SECONDS = 10  # la PC pregunta sin parar: pasado este silencio, está apagada
SOLVE_SECONDS = 90  # cuánto se espera la respuesta de un link


class HomeLink:
    def __init__(self):
        self._changed = threading.Condition()
        self._pending = deque()  # links para entregarle a la PC
        self._jobs = {}          # todos los que alguien está esperando, por id
        self._polls = 0
        self._last_seen = None

    def _is_connected(self):
        if self._polls:
            return True
        return self._last_seen is not None and time.monotonic() - self._last_seen < GRACE_SECONDS

    def next_job(self, wait, working=()):
        """La PC pregunta por un link, y dice cuáles está resolviendo (sus id).

        Devuelve {'id', 'url'}, o None si no hubo ninguno.
        """
        with self._changed:
            # Uno entregado que la PC no tiene se perdió en el camino: por ejemplo, se fue por
            # la conexión de antes de apagar y encender. Se entrega otra vez.
            for job in self._jobs.values():
                if not job['done'] and job['id'] not in working and job not in self._pending:
                    self._pending.append(job)
            self._polls += 1
            try:
                self._changed.wait_for(lambda: self._pending, max(0, min(wait, POLL_SECONDS)))
                if not self._pending:
                    return None
                job = self._pending.popleft()
                return {'id': job['id'], 'url': job['url']}
            finally:
                self._polls -= 1
                self._last_seen = time.monotonic()

    def finish(self, job_id, result):
        """La PC manda una respuesta. False si ya nadie la espera."""
        with self._changed:
            job = self._jobs.get(job_id)
            if job is None:
                return False
            job.update(result=result, done=True)
            self._changed.notify_all()
            return True

    def resolve(self, url):
        """Espera a que la PC resuelva un link. None si está apagada, no pudo o tardó demasiado."""
        started = time.monotonic()
        job = {'id': uuid.uuid4().hex, 'url': url, 'result': None, 'done': False}
        with self._changed:
            if not self._is_connected():
                logger.warning("PC de casa: no está conectada")
                return None
            self._jobs[job['id']] = job
            self._pending.append(job)
            self._changed.notify_all()
            try:
                while not job['done']:
                    remaining = started + SOLVE_SECONDS - time.monotonic()
                    if remaining <= 0:
                        logger.warning("PC de casa: tardó más de %s s", SOLVE_SECONDS)
                        return None
                    if not self._is_connected():
                        logger.warning("PC de casa: se desconectó antes de responder")
                        return None
                    # De a un segundo: si la PC se apaga, nadie avisa.
                    self._changed.wait(min(remaining, 1))
                if job['result'] is None:
                    logger.warning("PC de casa: no pudo resolver el link")
                else:
                    logger.info("PC de casa: link resuelto en %.1f s", time.monotonic() - started)
                return job['result']
            finally:
                del self._jobs[job['id']]
                if job in self._pending:
                    self._pending.remove(job)
