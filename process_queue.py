"""Fila global: um PDF processado de cada vez (OCR + renome), com registo pendente na base."""

from __future__ import annotations

import logging
import queue
import threading
from pathlib import Path
from typing import Any

from database import (
    inserir_documento,
    listar_ids_pendentes_fifo,
    obter_documento,
    obter_documento_por_caminho_input,
    repor_processando_interrompidos,
)
from renamer import processar_documento_por_id

LOGGER = logging.getLogger(__name__)

_task_queue: queue.Queue[int] = queue.Queue()
_worker_thread: threading.Thread | None = None
_stop = threading.Event()


def _caminho_normalizado(pdf_path: Path) -> str:
    return str(Path(pdf_path).resolve())


def _esvaziar_fila_memoria() -> None:
    try:
        while True:
            _task_queue.get_nowait()
    except queue.Empty:
        pass


def reidratar_fila_a_partir_da_base() -> None:
    """
    Sincroniza a fila em memória com o SQLite após reinício do processo.
    Sem isto, um --reload do Uvicorn esvazia a Queue e os PDFs ficam eternamente pendentes.
    """
    _esvaziar_fila_memoria()
    n_reset = repor_processando_interrompidos()
    ids = listar_ids_pendentes_fifo()
    for doc_id in ids:
        _task_queue.put(doc_id)
    if n_reset or ids:
        LOGGER.info(
            "Fila sincronizada com a base: %s pendente(s) na fila, %s reposto(s) de 'processando'.",
            len(ids),
            n_reset,
        )


def schedule_pdf_processing(pdf_path: Path) -> dict[str, Any]:
    """
    Garante um registo pendente e enfileira o doc_id.
    Ignora duplicados (mesmo ficheiro já tratado noutro estado).

    Retorno: doc_id (None se não houve novo agendamento), novo (True se criou registo),
    aviso (mensagem para o utilizador quando não há novo processamento ou é duplicado).
    """
    pdf_path = Path(pdf_path)
    if not pdf_path.exists() or pdf_path.suffix.lower() != ".pdf":
        return {
            "doc_id": None,
            "novo": False,
            "aviso": "Ficheiro PDF inválido ou não encontrado após gravar.",
        }
    caminho = _caminho_normalizado(pdf_path)
    existente = obter_documento_por_caminho_input(Path(caminho))
    if existente:
        st = str(existente.get("status") or "").strip()
        eid = int(existente["id"])
        if st in ("pendente", "processando"):
            msg = (
                "Este ficheiro já está na fila (pendente ou em processamento). "
                "Não foi criada uma nova entrada."
                if st == "pendente"
                else "Este ficheiro já está a ser processado. Não foi criada uma nova entrada."
            )
            return {"doc_id": eid, "novo": False, "aviso": msg}
        if st == "revisao":
            return {
                "doc_id": None,
                "novo": False,
                "aviso": "Já existe um registo em revisão para o mesmo ficheiro. "
                "Apague o item na fila de processamento ou envie com outro nome.",
            }
        if st == "renomeado":
            return {
                "doc_id": None,
                "novo": False,
                "aviso": "Este ficheiro já foi tratado no sistema (renomeado) para o mesmo caminho. "
                "Não será processado outra vez automaticamente.",
            }
        if st == "erro":
            return {
                "doc_id": None,
                "novo": False,
                "aviso": "Já existe um registo com erro para este ficheiro. "
                "Remova o item na fila ou corrija antes de voltar a enviar.",
            }
        return {
            "doc_id": None,
            "novo": False,
            "aviso": f"Já existe um registo para este ficheiro (estado: {st}). Não foi agendado novo processamento.",
        }
    doc_id = inserir_documento(
        {
            "arquivo_original": pdf_path.name,
            "caminho_input": caminho,
            "status": "pendente",
        }
    )
    _task_queue.put(doc_id)
    LOGGER.info("Enfileirado para processamento (doc_id=%s): %s", doc_id, pdf_path.name)
    return {"doc_id": doc_id, "novo": True, "aviso": None}


def _worker_loop() -> None:
    while not _stop.is_set():
        try:
            doc_id = _task_queue.get(timeout=0.5)
        except queue.Empty:
            continue
        try:
            doc = obter_documento(doc_id)
            if not doc:
                continue
            if doc.get("status") != "pendente":
                continue
            processar_documento_por_id(doc_id)
        except Exception:
            LOGGER.exception("Falha ao processar doc_id=%s na fila", doc_id)
        finally:
            try:
                _task_queue.task_done()
            except ValueError:
                pass


def start_queue_worker() -> None:
    global _worker_thread
    if _worker_thread is not None and _worker_thread.is_alive():
        return
    reidratar_fila_a_partir_da_base()
    _stop.clear()
    _worker_thread = threading.Thread(
        target=_worker_loop,
        name="RenomeadorPdfQueue",
        daemon=True,
    )
    _worker_thread.start()
    LOGGER.info("Worker da fila de PDFs iniciado (processamento sequencial).")


def stop_queue_worker() -> None:
    _stop.set()
    if _worker_thread is not None:
        _worker_thread.join(timeout=12)
    LOGGER.info("Worker da fila de PDFs parado.")
