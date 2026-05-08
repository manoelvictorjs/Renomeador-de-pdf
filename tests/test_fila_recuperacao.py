"""Recuperação da fila em memória vs. SQLite (reload do servidor)."""

from pathlib import Path

from database import (
    atualizar_documento,
    init_db,
    inserir_documento,
    listar_ids_pendentes_fifo,
    obter_documento,
    repor_processando_interrompidos,
)


def test_repor_processando_e_listagem_fifo(temp_env: Path) -> None:
    init_db()
    a = inserir_documento(
        {
            "arquivo_original": "a.pdf",
            "caminho_input": str(temp_env / "input" / "a.pdf"),
            "status": "pendente",
        }
    )
    b = inserir_documento(
        {
            "arquivo_original": "b.pdf",
            "caminho_input": str(temp_env / "input" / "b.pdf"),
            "status": "pendente",
        }
    )
    atualizar_documento(b, {"status": "processando"})

    n = repor_processando_interrompidos()
    assert n == 1
    assert obter_documento(b)["status"] == "pendente"
    assert listar_ids_pendentes_fifo() == [a, b]
