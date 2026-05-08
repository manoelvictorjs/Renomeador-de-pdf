import io
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

import main
from database import init_db, inserir_documento


def test_api_documentos_retorna_lista(temp_env: Path) -> None:
    init_db()
    with TestClient(main.app) as client:
        resp = client.get("/api/documentos")
        assert resp.status_code == 200
        assert "itens" in resp.json()


def test_pagina_inicial_renderiza(temp_env: Path) -> None:
    init_db()
    with TestClient(main.app) as client:
        resp = client.get("/")
        assert resp.status_code == 200
        assert "Renomeador de PDFs" in resp.text


def test_api_aprovar_lote_lista_vazia(temp_env: Path) -> None:
    init_db()
    with TestClient(main.app) as client:
        resp = client.post("/api/aprovar-lote", json={"itens": []})
        assert resp.status_code == 422


def test_api_aprovar_ok(temp_env: Path) -> None:
    init_db()
    input_dir = Path(temp_env / "input")
    origem = input_dir / "scan002.pdf"
    origem.write_bytes(b"%PDF-1.4 fake")
    doc_id = inserir_documento(
        {
            "arquivo_original": origem.name,
            "caminho_input": str(origem),
            "nome_sugerido": "Maria_Silva_PROT.pdf",
            "status": "revisao",
        }
    )

    with TestClient(main.app) as client:
        resp = client.post("/api/aprovar", json={"doc_id": doc_id})
        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is True
        assert body["item"]["status"] == "renomeado"


def test_api_aprovar_doc_inexistente_retorna_404(temp_env: Path) -> None:
    init_db()
    with TestClient(main.app) as client:
        resp = client.post("/api/aprovar", json={"doc_id": 999999})
        assert resp.status_code == 404


def test_api_health(temp_env: Path) -> None:
    init_db()
    with TestClient(main.app) as client:
        resp = client.get("/api/health")
        assert resp.status_code == 200
        assert resp.json()["ok"] is True


def test_api_upload_aviso_quando_caminho_ja_renomeado_na_base(temp_env: Path) -> None:
    """O mesmo caminho já associado a renomeado: ficheiro grava-se mas resposta traz aviso explicativo."""
    init_db()
    input_dir = Path(temp_env / "input")
    only = input_dir / "only.pdf"
    inserir_documento(
        {
            "arquivo_original": only.name,
            "caminho_input": str(only.resolve()),
            "status": "renomeado",
            "arquivo_saida": "Saida_X.pdf",
        }
    )
    assert not only.exists()
    with TestClient(main.app) as client:
        resp = client.post(
            "/api/upload",
            files=[("arquivos", ("only.pdf", b"%PDF-1.4 fake", "application/pdf"))],
        )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["enviados"] == []
    assert len(body.get("avisos", [])) == 1
    assert "motivo" in body["avisos"][0]
    assert "renomeado" in body["avisos"][0]["motivo"].lower() or "tratado" in body["avisos"][0]["motivo"].lower()
    assert only.exists()


def test_api_stats_estimativa_renomeados(temp_env: Path, monkeypatch) -> None:
    init_db()
    output_dir = Path(temp_env / "output")
    pdf = output_dir / "X_CLI.pdf"
    pdf.write_bytes(b"%PDF")
    input_dir = Path(temp_env / "input")
    (input_dir / "a.pdf").write_bytes(b"%PDF")
    inserir_documento(
        {
            "arquivo_original": "a.pdf",
            "caminho_input": str(input_dir / "a.pdf"),
            "arquivo_saida": pdf.name,
            "caminho_output": str(pdf),
            "status": "renomeado",
        }
    )
    monkeypatch.delenv("RENOMEADOR_MIN_MANUAL_POR_PDF", raising=False)
    with TestClient(main.app) as client:
        resp = client.get("/api/stats")
        assert resp.status_code == 200
        body = resp.json()
        assert body["renomeados_total"] == 1
        assert body["minutos_por_arquivo_estimativa"] == 1.0
        assert body["minutos_economizados_estimativa"] == 1.0


def test_api_aprovar_lote_parcial_com_erro(temp_env: Path) -> None:
    init_db()
    input_dir = Path(temp_env / "input")
    origem = input_dir / "scan003.pdf"
    origem.write_bytes(b"%PDF-1.4 fake")
    doc_id_ok = inserir_documento(
        {
            "arquivo_original": origem.name,
            "caminho_input": str(origem),
            "nome_sugerido": "Paula_Santos_ORT.pdf",
            "status": "revisao",
        }
    )
    doc_id_invalido = 999999

    payload = {
        "itens": [
            {"doc_id": doc_id_ok},
            {"doc_id": doc_id_invalido},
        ]
    }
    with TestClient(main.app) as client:
        resp = client.post("/api/aprovar-lote", json=payload)
        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is False
        assert len(body["aprovados"]) == 1
        assert len(body["erros"]) == 1


def test_api_remover_item_pendente(temp_env: Path) -> None:
    init_db()
    input_dir = Path(temp_env / "input")
    origem = input_dir / "fila.pdf"
    origem.write_bytes(b"%PDF-1.4 fake")
    doc_id = inserir_documento(
        {
            "arquivo_original": origem.name,
            "caminho_input": str(origem.resolve()),
            "status": "pendente",
        }
    )
    with TestClient(main.app) as client:
        resp = client.post("/api/remover", json={"doc_id": doc_id})
        assert resp.status_code == 200
        assert resp.json()["ok"] is True


def test_api_remover_item_revisao(temp_env: Path) -> None:
    init_db()
    input_dir = Path(temp_env / "input")
    origem = input_dir / "scan004.pdf"
    origem.write_bytes(b"%PDF-1.4 fake")
    doc_id = inserir_documento(
        {
            "arquivo_original": origem.name,
            "caminho_input": str(origem),
            "nome_sugerido": "Teste_CLIO.pdf",
            "status": "revisao",
        }
    )

    with TestClient(main.app) as client:
        resp = client.post("/api/remover", json={"doc_id": doc_id})
        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is True

        revisao = client.get("/api/revisao").json()["itens"]
        ids = {item["id"] for item in revisao}
        assert doc_id not in ids


def test_api_limpar_tudo_exige_confirm(temp_env: Path) -> None:
    init_db()
    with TestClient(main.app) as client:
        resp = client.post("/api/limpar-tudo", json={"confirm": False})
        assert resp.status_code == 400


def test_api_limpar_tudo_ok(temp_env: Path) -> None:
    init_db()
    input_dir = Path(temp_env / "input")
    output_dir = Path(temp_env / "output")
    (input_dir / "a.pdf").write_bytes(b"%PDF")
    (output_dir / "b.pdf").write_bytes(b"%PDF")
    inserir_documento(
        {
            "arquivo_original": "a.pdf",
            "caminho_input": str(input_dir / "a.pdf"),
            "status": "revisao",
        }
    )
    with TestClient(main.app) as client:
        resp = client.post("/api/limpar-tudo", json={"confirm": True})
        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is True
        assert body["registros_removidos"] >= 1
        assert client.get("/api/documentos").json()["itens"] == []


def test_api_baixar_zip_por_ids(temp_env: Path) -> None:
    init_db()
    output_dir = Path(temp_env / "output")
    pdf = output_dir / "Cliente_CLI999.pdf"
    pdf.write_bytes(b"%PDF-1.4 zip")
    input_dir = Path(temp_env / "input")
    (input_dir / "in.pdf").write_bytes(b"%PDF")
    doc_id = inserir_documento(
        {
            "arquivo_original": "in.pdf",
            "caminho_input": str(input_dir / "in.pdf"),
            "arquivo_saida": pdf.name,
            "caminho_output": str(pdf),
            "status": "renomeado",
        }
    )

    with TestClient(main.app) as client:
        resp = client.post("/api/baixar-renomeados-zip", json={"doc_ids": [doc_id]})
        assert resp.status_code == 200
        assert "zip" in (resp.headers.get("content-type") or "").lower()
        zf = zipfile.ZipFile(io.BytesIO(resp.content))
        assert pdf.name in zf.namelist()


def test_api_baixar_zip_sem_ids_nem_todos(temp_env: Path) -> None:
    init_db()
    with TestClient(main.app) as client:
        resp = client.post("/api/baixar-renomeados-zip", json={"doc_ids": []})
        assert resp.status_code == 400


def test_api_baixar_zip_ids_inexistentes(temp_env: Path) -> None:
    init_db()
    with TestClient(main.app) as client:
        resp = client.post("/api/baixar-renomeados-zip", json={"doc_ids": [999999]})
        assert resp.status_code == 404


def test_api_baixar_zip_todos_renomeados(temp_env: Path) -> None:
    init_db()
    output_dir = Path(temp_env / "output")
    pdf = output_dir / "Z_CLI.pdf"
    pdf.write_bytes(b"%PDF")
    input_dir = Path(temp_env / "input")
    (input_dir / "a.pdf").write_bytes(b"%PDF")
    inserir_documento(
        {
            "arquivo_original": "a.pdf",
            "caminho_input": str(input_dir / "a.pdf"),
            "arquivo_saida": pdf.name,
            "caminho_output": str(pdf),
            "status": "renomeado",
        }
    )

    with TestClient(main.app) as client:
        resp = client.post(
            "/api/baixar-renomeados-zip",
            json={"doc_ids": [], "todos_renomeados": True},
        )
        assert resp.status_code == 200
        zf = zipfile.ZipFile(io.BytesIO(resp.content))
        assert pdf.name in zf.namelist()


def test_api_remover_item_erro(temp_env: Path) -> None:
    init_db()
    input_dir = Path(temp_env / "input")
    origem = input_dir / "scan005.pdf"
    origem.write_bytes(b"%PDF-1.4 fake")
    doc_id = inserir_documento(
        {
            "arquivo_original": origem.name,
            "caminho_input": str(origem),
            "status": "erro",
            "erro": "Falha OCR",
        }
    )

    with TestClient(main.app) as client:
        resp = client.post("/api/remover", json={"doc_id": doc_id})
        assert resp.status_code == 200
        assert resp.json()["ok"] is True
