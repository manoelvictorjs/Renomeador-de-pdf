import io
import logging
import os
import shutil
import zipfile
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from database import (
    apagar_todos_documentos,
    contar_por_status,
    excluir_documento,
    init_db,
    listar_documentos,
    listar_ids_renomeados,
    listar_revisao,
    obter_documento,
)
from process_queue import schedule_pdf_processing, start_queue_worker, stop_queue_worker
from renamer import aprovar_documento
from watcher import watcher_service


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
LOGGER = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


class RemocaoInvalida(Exception):
    """Erro de negócio ao remover documento (mapeado para HTTP no endpoint)."""

    def __init__(self, status_code: int, detail: str) -> None:
        self.status_code = status_code
        self.detail = detail
        super().__init__(detail)


def _input_dir() -> Path:
    path = Path(os.getenv("RENOMEADOR_INPUT_DIR", str(BASE_DIR / "input")))
    path.mkdir(parents=True, exist_ok=True)
    return path


def _output_dir() -> Path:
    path = Path(os.getenv("RENOMEADOR_OUTPUT_DIR", str(BASE_DIR / "output")))
    path.mkdir(parents=True, exist_ok=True)
    return path


def _minutos_manuais_por_pdf() -> float:
    """Minutos por PDF se o renome fosse manual (estimativa UI). Padrão: 10 PDFs ≈ 10 min → 1 min/PDF."""
    raw = (os.getenv("RENOMEADOR_MIN_MANUAL_POR_PDF") or "1").strip().replace(",", ".")
    try:
        v = float(raw)
        return max(0.1, min(120.0, v))
    except ValueError:
        return 1.0


def _remover_documento_revisao_ou_erro(doc_id: int) -> None:
    doc = obter_documento(doc_id)
    if not doc:
        raise RemocaoInvalida(404, "Documento não encontrado.")
    if doc.get("status") == "processando":
        raise RemocaoInvalida(409, "Aguarde o fim do processamento antes de remover este item.")
    if doc.get("status") not in ("revisao", "erro", "pendente"):
        raise RemocaoInvalida(409, "Apenas itens na fila, em revisão ou com erro podem ser removidos.")

    caminho_input = (doc.get("caminho_input") or "").strip()
    if caminho_input:
        arquivo = Path(caminho_input)
        if arquivo.exists():
            try:
                arquivo.unlink()
            except OSError as exc:
                raise RemocaoInvalida(400, f"Falha ao apagar arquivo: {exc}") from exc

    if excluir_documento(doc_id) <= 0:
        raise RemocaoInvalida(400, "Falha ao remover registro.")


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    start_queue_worker()
    watcher_service.start()
    LOGGER.info("Aplicação iniciada com sucesso.")
    try:
        yield
    finally:
        watcher_service.stop()
        stop_queue_worker()


STATIC_DIR = BASE_DIR / "static"
STATIC_DIR.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="Renomeador Odontológico", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
app.mount("/input", StaticFiles(directory=str(_input_dir())), name="input")
app.mount("/output", StaticFiles(directory=str(_output_dir())), name="output")


class AprovarPayload(BaseModel):
    doc_id: int = Field(gt=0)
    nome_ajustado: str | None = Field(default=None, max_length=220)


class AprovarLotePayload(BaseModel):
    itens: list[AprovarPayload] = Field(min_length=1, max_length=200)


class RemoverPayload(BaseModel):
    doc_id: int = Field(gt=0)


class RemoverLotePayload(BaseModel):
    itens: list[RemoverPayload] = Field(min_length=1, max_length=200)


class LimparTudoPayload(BaseModel):
    """Use apenas em ambiente local. Apaga histórico no SQLite e PDFs em input/output."""

    confirm: bool = False


class BaixarRenomeadosZipPayload(BaseModel):
    """ZIP com PDFs da pasta output. Inclua doc_ids ou defina todos_renomeados (até 5000 ficheiros)."""

    doc_ids: list[int] = Field(default_factory=list, max_length=5000)
    todos_renomeados: bool = False


def _resolver_pdf_output(doc: dict[str, Any], out_dir: Path) -> Path | None:
    saida = (doc.get("arquivo_saida") or "").strip()
    if not saida or not saida.lower().endswith(".pdf"):
        return None
    out_res = out_dir.resolve()
    caminho_out = (doc.get("caminho_output") or "").strip()
    if caminho_out:
        try:
            p = Path(caminho_out).resolve()
            if p.is_file() and p.parent == out_res:
                return p
        except OSError:
            pass
    try:
        p = (out_dir / Path(saida).name).resolve()
    except (OSError, ValueError):
        return None
    if p.is_file() and p.parent == out_res:
        return p
    return None


def _nome_entrada_zip(usados: set[str], nome_base: str, doc_id: int) -> str:
    safe = Path(nome_base).name
    if not safe.lower().endswith(".pdf"):
        safe = f"{safe}.pdf"
    if safe not in usados:
        usados.add(safe)
        return safe
    alt = f"{Path(safe).stem}_{doc_id}.pdf"
    usados.add(alt)
    return alt


def _montar_zip_renomeados(doc_ids: list[int]) -> tuple[bytes, int]:
    out_dir = _output_dir()
    usados: set[str] = set()
    entradas: list[tuple[Path, str]] = []
    vistos_ids: set[int] = set()
    for doc_id in doc_ids:
        if doc_id in vistos_ids:
            continue
        vistos_ids.add(doc_id)
        doc = obter_documento(doc_id)
        if not doc or doc.get("status") != "renomeado":
            continue
        path_pdf = _resolver_pdf_output(doc, out_dir)
        if not path_pdf:
            continue
        saida = (doc.get("arquivo_saida") or "").strip()
        arc = _nome_entrada_zip(usados, Path(saida).name if saida else path_pdf.name, doc_id)
        entradas.append((path_pdf, arc))
    if not entradas:
        raise ValueError("nenhum_pdf")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for path, arc in entradas:
            zf.write(path, arcname=arc)
    return buf.getvalue(), len(entradas)


@app.get("/", response_class=HTMLResponse)
def index(request: Request) -> Any:
    return templates.TemplateResponse(request=request, name="index.html")


@app.get("/api/documentos")
def api_documentos() -> JSONResponse:
    return JSONResponse(content={"itens": listar_documentos()})


@app.get("/api/stats")
def api_stats() -> JSONResponse:
    """Totais para o painel; minutos economizados são estimativa (ver RENOMEADOR_MIN_MANUAL_POR_PDF)."""
    renomeados = contar_por_status("renomeado")
    min_por = _minutos_manuais_por_pdf()
    min_total = round(renomeados * min_por, 1)
    return JSONResponse(
        content={
            "renomeados_total": renomeados,
            "minutos_por_arquivo_estimativa": min_por,
            "minutos_economizados_estimativa": min_total,
        }
    )


@app.get("/api/revisao")
def api_revisao() -> JSONResponse:
    """Itens com status revisão (integrações / testes). A UI usa /api/documentos."""
    return JSONResponse(content={"itens": listar_revisao()})


@app.post("/api/upload")
async def api_upload(arquivos: list[UploadFile] = File(...)) -> JSONResponse:
    if not arquivos:
        raise HTTPException(status_code=400, detail="Nenhum arquivo enviado.")

    input_dir = _input_dir()
    enviados = []
    rejeitados = []
    avisos: list[dict[str, str]] = []

    for arquivo in arquivos:
        nome_original = (arquivo.filename or "").strip()
        if not nome_original.lower().endswith(".pdf"):
            rejeitados.append({"arquivo": nome_original or "sem_nome", "motivo": "Apenas PDF é permitido."})
            continue

        destino = input_dir / Path(nome_original).name
        contador = 1
        while destino.exists():
            destino = input_dir / f"{Path(nome_original).stem}_{contador}.pdf"
            contador += 1

        try:
            with destino.open("wb") as buffer:
                shutil.copyfileobj(arquivo.file, buffer)
            sch = schedule_pdf_processing(destino.resolve())
            if sch.get("novo"):
                enviados.append(destino.name)
            else:
                motivo = sch.get("aviso") or "Não foi possível agendar o processamento."
                avisos.append({"arquivo": destino.name, "motivo": str(motivo)})
        except Exception as exc:
            rejeitados.append({"arquivo": nome_original, "motivo": str(exc)})
        finally:
            await arquivo.close()

    return JSONResponse(
        content={"ok": True, "enviados": enviados, "rejeitados": rejeitados, "avisos": avisos}
    )


@app.get("/api/health")
def api_health() -> JSONResponse:
    return JSONResponse(content={"ok": True})


@app.post("/api/baixar-renomeados-zip")
def api_baixar_renomeados_zip(payload: BaixarRenomeadosZipPayload) -> Response:
    if payload.todos_renomeados:
        ids = listar_ids_renomeados(5000)
    else:
        ids = list(dict.fromkeys(i for i in payload.doc_ids if isinstance(i, int) and i > 0))
    if not ids:
        raise HTTPException(
            status_code=400,
            detail="Informe doc_ids ou use todos_renomeados=true.",
        )
    try:
        data, n = _montar_zip_renomeados(ids)
    except ValueError:
        raise HTTPException(
            status_code=404,
            detail="Nenhum PDF renomeado encontrado em disco para montar o arquivo.",
        ) from None
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    filename = f"renomeados_{ts}.zip"
    return Response(
        content=data,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Arquivos-No-Zip": str(n),
        },
    )


@app.post("/api/limpar-tudo")
def api_limpar_tudo(payload: LimparTudoPayload) -> JSONResponse:
    if not payload.confirm:
        raise HTTPException(
            status_code=400,
            detail="Defina confirm=true no JSON para apagar todos os dados e PDFs de input/output.",
        )
    registros = apagar_todos_documentos()
    pdfs = 0
    for pasta in (_input_dir(), _output_dir()):
        for arquivo in pasta.glob("*.pdf"):
            try:
                arquivo.unlink()
                pdfs += 1
            except OSError as exc:
                LOGGER.warning("Não foi possível apagar %s: %s", arquivo, exc)
    LOGGER.warning("Limpeza total solicitada: %s registros, %s PDFs.", registros, pdfs)
    return JSONResponse(
        content={"ok": True, "registros_removidos": registros, "pdfs_removidos": pdfs}
    )


@app.post("/api/aprovar")
def api_aprovar(payload: AprovarPayload) -> JSONResponse:
    try:
        atualizado = aprovar_documento(payload.doc_id, payload.nome_ajustado)
        return JSONResponse(content={"ok": True, "item": atualizado})
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/aprovar-lote")
def api_aprovar_lote(payload: AprovarLotePayload) -> JSONResponse:
    resultados = []
    erros = []
    for item in payload.itens:
        try:
            atualizado = aprovar_documento(item.doc_id, item.nome_ajustado)
            resultados.append(atualizado)
        except Exception as exc:
            erros.append({"doc_id": item.doc_id, "erro": str(exc)})

    return JSONResponse(
        content={
            "ok": len(erros) == 0,
            "aprovados": resultados,
            "erros": erros,
        }
    )


@app.post("/api/remover")
def api_remover(payload: RemoverPayload) -> JSONResponse:
    try:
        _remover_documento_revisao_ou_erro(payload.doc_id)
    except RemocaoInvalida as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return JSONResponse(content={"ok": True, "removido": True, "doc_id": payload.doc_id})


@app.post("/api/remover-lote")
def api_remover_lote(payload: RemoverLotePayload) -> JSONResponse:
    removidos = []
    erros = []
    for item in payload.itens:
        try:
            _remover_documento_revisao_ou_erro(item.doc_id)
            removidos.append(item.doc_id)
        except RemocaoInvalida as exc:
            erros.append({"doc_id": item.doc_id, "erro": exc.detail})
        except Exception as exc:
            erros.append({"doc_id": item.doc_id, "erro": str(exc)})

    return JSONResponse(content={"ok": len(erros) == 0, "removidos": removidos, "erros": erros})
