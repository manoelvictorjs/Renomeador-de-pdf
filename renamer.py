import logging
import os
import re
import shutil
from pathlib import Path
from typing import Any

from database import atualizar_documento, inserir_documento, obter_documento
from ia_extractor import extrair_campos_ocr
from ocr import extrair_texto_pdf


LOGGER = logging.getLogger(__name__)
BASE_DIR = Path(__file__).resolve().parent
LIMIAR_CONFIANCA = 85.0
RESERVADOS_WINDOWS = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    "COM1",
    "COM2",
    "COM3",
    "COM4",
    "COM5",
    "COM6",
    "COM7",
    "COM8",
    "COM9",
    "LPT1",
    "LPT2",
    "LPT3",
    "LPT4",
    "LPT5",
    "LPT6",
    "LPT7",
    "LPT8",
    "LPT9",
}


def _input_dir() -> Path:
    return Path(os.getenv("RENOMEADOR_INPUT_DIR", str(BASE_DIR / "input")))


def _output_dir() -> Path:
    return Path(os.getenv("RENOMEADOR_OUTPUT_DIR", str(BASE_DIR / "output")))


def _slug_nome(nome: str) -> str:
    nome_limpo = re.sub(r"[^A-Za-zÀ-ÿ0-9 ]+", " ", nome)
    nome_limpo = re.sub(r"\s+", " ", nome_limpo).strip()
    slug = nome_limpo.replace(" ", "_").strip("._")[:140]
    if not slug:
        slug = "documento"
    if slug.upper() in RESERVADOS_WINDOWS:
        slug = f"arquivo_{slug}"
    return slug


def montar_nome_arquivo(nome_completo: str, codigo_servico: str) -> str:
    nome = _slug_nome(nome_completo)
    codigo = re.sub(r"[^A-Z0-9]", "", codigo_servico.upper())
    if not nome or not codigo:
        raise ValueError("Nome completo e código do serviço são obrigatórios.")
    return f"{nome}_{codigo}.pdf"


def _gerar_saida_unica(nome_base: str) -> Path:
    output_dir = _output_dir()
    output_dir.mkdir(parents=True, exist_ok=True)
    destino = output_dir / nome_base
    if not destino.exists():
        return destino

    stem = destino.stem
    sufixo = destino.suffix
    indice = 1
    while True:
        candidato = output_dir / f"{stem}_{indice}{sufixo}"
        if not candidato.exists():
            return candidato
        indice += 1


def processar_documento_por_id(doc_id: int) -> dict[str, Any]:
    """Executa OCR e renome a partir de um registo já criado com status pendente."""
    input_dir = _input_dir()
    output_dir = _output_dir()
    input_dir.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)

    doc = obter_documento(doc_id)
    if not doc:
        return {"status": "erro", "erro": "Documento não encontrado"}

    if doc.get("status") != "pendente":
        return doc

    pdf_path = Path(doc["caminho_input"])
    if not pdf_path.exists() or pdf_path.suffix.lower() != ".pdf":
        atualizar_documento(
            doc_id,
            {"status": "erro", "erro": f"Arquivo inválido ou ausente: {pdf_path}"},
        )
        return obter_documento(doc_id) or {"id": doc_id, "status": "erro"}

    atualizar_documento(doc_id, {"status": "processando"})

    try:
        texto_ocr = extrair_texto_pdf(pdf_path)
        if not texto_ocr.strip():
            raise RuntimeError("OCR vazio: não foi possível extrair texto do documento.")
        ia = extrair_campos_ocr(texto_ocr)
        nome = ia.get("nome_completo")
        codigo = ia.get("codigo_servico")
        confianca = max(0.0, min(float(ia.get("confianca", 0)), 100.0))

        sugerido = None
        if nome and codigo:
            sugerido = montar_nome_arquivo(nome, codigo)

        campos_update: dict[str, Any] = {
            "texto_ocr": texto_ocr,
            "nome_extraido": nome,
            "codigo_extraido": codigo,
            "nome_sugerido": sugerido,
            "confianca": confianca,
            "erro": None,
        }

        if sugerido and confianca >= LIMIAR_CONFIANCA:
            destino = _gerar_saida_unica(sugerido)
            try:
                shutil.move(str(pdf_path), str(destino))
            except Exception as exc:
                LOGGER.exception("Falha ao mover arquivo para saída.")
                raise RuntimeError(f"Erro ao mover arquivo para saída: {exc}") from exc
            campos_update.update(
                {
                    "arquivo_saida": destino.name,
                    "caminho_output": str(destino),
                    "status": "renomeado",
                }
            )
        else:
            campos_update.update({"status": "revisao"})

        atualizar_documento(doc_id, campos_update)
        resultado = obter_documento(doc_id)
        return resultado or {"id": doc_id, "status": campos_update["status"]}

    except Exception as exc:
        LOGGER.exception("Erro ao processar o PDF: %s", pdf_path.name)
        atualizar_documento(
            doc_id,
            {
                "status": "erro",
                "erro": str(exc),
            },
        )
        return {"id": doc_id, "status": "erro", "erro": str(exc)}


def processar_pdf(pdf_path: Path) -> dict[str, Any]:
    """Uso direto (ex.: testes): cria pendente e processa de imediato, sem fila global."""
    pdf_path = Path(pdf_path).resolve()
    if not pdf_path.exists() or pdf_path.suffix.lower() != ".pdf":
        return {"status": "erro", "erro": f"Arquivo inválido: {pdf_path}"}

    doc_id = inserir_documento(
        {
            "arquivo_original": pdf_path.name,
            "caminho_input": str(pdf_path),
            "status": "pendente",
        }
    )
    return processar_documento_por_id(doc_id)


def aprovar_documento(doc_id: int, nome_ajustado: str | None = None) -> dict[str, Any]:
    doc = obter_documento(doc_id)
    if not doc:
        raise ValueError("Documento não encontrado.")

    if doc["status"] == "pendente":
        raise ValueError("Documento ainda está na fila de processamento.")

    if doc["status"] not in ("revisao", "erro", "processando"):
        return doc

    origem = Path(doc["caminho_input"])
    if not origem.exists():
        raise FileNotFoundError("Arquivo original não está mais na pasta de entrada.")

    nome_final = (nome_ajustado or doc.get("nome_sugerido") or "").strip()
    if not nome_final:
        raise ValueError("Informe um nome de arquivo para aprovação.")
    if not nome_final.lower().endswith(".pdf"):
        nome_final += ".pdf"
    nome_slug = _slug_nome(Path(nome_final).stem)
    if not nome_slug:
        raise ValueError("Nome final inválido após sanitização.")
    nome_final = nome_slug + ".pdf"

    destino = _gerar_saida_unica(nome_final)
    try:
        shutil.move(str(origem), str(destino))
    except Exception as exc:
        raise RuntimeError(f"Falha ao mover arquivo aprovado: {exc}") from exc

    atualizar_documento(
        doc_id,
        {
            "arquivo_saida": destino.name,
            "caminho_output": str(destino),
            "status": "renomeado",
            "erro": None,
        },
    )
    atualizado = obter_documento(doc_id)
    if not atualizado:
        raise RuntimeError("Falha ao recuperar documento após aprovação.")
    return atualizado
