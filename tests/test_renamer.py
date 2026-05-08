from pathlib import Path

import pytest

from database import init_db, inserir_documento, obter_documento
from renamer import _slug_nome, aprovar_documento, montar_nome_arquivo, processar_pdf


def test_montar_nome_arquivo() -> None:
    assert montar_nome_arquivo("Adriana Valdirene Coelho", "ort") == "Adriana_Valdirene_Coelho_ORT.pdf"


def test_slug_nome_reservado_windows() -> None:
    assert _slug_nome("CON") == "arquivo_CON"


def test_processar_pdf_invalido() -> None:
    result = processar_pdf(Path("arquivo_inexistente.pdf"))
    assert result["status"] == "erro"


def test_aprovar_recusa_quando_pendente(temp_env: Path) -> None:
    init_db()
    input_dir = Path(temp_env / "input")
    origem = input_dir / "pend.pdf"
    origem.write_bytes(b"%PDF-1.4 fake")
    doc_id = inserir_documento(
        {
            "arquivo_original": origem.name,
            "caminho_input": str(origem.resolve()),
            "status": "pendente",
        }
    )
    with pytest.raises(ValueError, match="fila"):
        aprovar_documento(doc_id)


def test_aprovar_documento_move_arquivo(temp_env: Path) -> None:
    init_db()
    input_dir = Path(temp_env / "input")
    output_dir = Path(temp_env / "output")
    origem = input_dir / "scan001.pdf"
    origem.write_bytes(b"%PDF-1.4 fake")

    doc_id = inserir_documento(
        {
            "arquivo_original": origem.name,
            "caminho_input": str(origem),
            "nome_sugerido": "Adriana_Valdirene_Coelho_ORT.pdf",
            "status": "revisao",
        }
    )

    resultado = aprovar_documento(doc_id)
    assert resultado["status"] == "renomeado"
    assert (output_dir / "Adriana_Valdirene_Coelho_ORT.pdf").exists()
    doc = obter_documento(doc_id)
    assert doc is not None
    assert doc["arquivo_saida"] == "Adriana_Valdirene_Coelho_ORT.pdf"
