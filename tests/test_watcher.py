from pathlib import Path
from types import SimpleNamespace

from watcher import PDFHandler


def test_watcher_ignora_arquivo_nao_pdf(monkeypatch) -> None:
    handler = PDFHandler()
    called = {"ok": False}

    def fake_schedule(_: Path) -> None:
        called["ok"] = True

    monkeypatch.setattr("watcher.schedule_pdf_processing", fake_schedule)
    monkeypatch.setattr("watcher.time.sleep", lambda _: None)
    event = SimpleNamespace(is_directory=False, src_path="c:/tmp/teste.txt")
    handler.on_created(event)
    assert called["ok"] is False


def test_watcher_processa_pdf_sem_quebrar_em_erro(monkeypatch) -> None:
    handler = PDFHandler()
    called = {"ok": False}

    def fake_schedule(_: Path) -> None:
        called["ok"] = True
        raise RuntimeError("falha simulada")

    monkeypatch.setattr("watcher.schedule_pdf_processing", fake_schedule)
    monkeypatch.setattr("watcher.time.sleep", lambda _: None)
    event = SimpleNamespace(is_directory=False, src_path="c:/tmp/teste.pdf")
    handler.on_created(event)
    assert called["ok"] is True
