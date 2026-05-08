import logging
import os
import time
from pathlib import Path

from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

from process_queue import schedule_pdf_processing


LOGGER = logging.getLogger(__name__)
BASE_DIR = Path(__file__).resolve().parent


def _input_dir() -> Path:
    return Path(os.getenv("RENOMEADOR_INPUT_DIR", str(BASE_DIR / "input")))


def _tempo_espera_gravacao() -> float:
    """Segundos antes de enfileirar (evita PDF ainda a ser escrito). 0,3–5 s."""
    raw = (os.getenv("RENOMEADOR_WATCHER_SETTLE_SEC") or "1.0").strip().replace(",", ".")
    try:
        return max(0.3, min(5.0, float(raw)))
    except ValueError:
        return 1.0


class PDFHandler(FileSystemEventHandler):
    def on_created(self, event):  # noqa: N802
        if event.is_directory:
            return
        caminho = Path(event.src_path)
        if caminho.suffix.lower() != ".pdf":
            return

        time.sleep(_tempo_espera_gravacao())
        LOGGER.info("Novo PDF detectado: %s", caminho.name)
        try:
            res = schedule_pdf_processing(caminho)
            if res.get("aviso"):
                LOGGER.info("%s — %s", caminho.name, res["aviso"])
        except Exception:
            LOGGER.exception("Falha ao enfileirar PDF no watcher: %s", caminho.name)


class WatcherService:
    def __init__(self) -> None:
        self._observer: Observer | None = None
        self._running = False

    def start(self) -> None:
        if self._running:
            return
        input_dir = _input_dir()
        input_dir.mkdir(parents=True, exist_ok=True)
        handler = PDFHandler()
        self._observer = Observer()
        self._observer.schedule(handler, str(input_dir), recursive=False)
        self._observer.start()
        self._running = True
        LOGGER.info("Watcher iniciado na pasta: %s", input_dir)

    def stop(self) -> None:
        if not self._running:
            return
        if self._observer is not None:
            self._observer.stop()
            self._observer.join(timeout=5)
            self._observer = None
        self._running = False
        LOGGER.info("Watcher finalizado.")


watcher_service = WatcherService()
