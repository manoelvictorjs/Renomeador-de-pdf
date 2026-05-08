from pathlib import Path

from database import init_db, listar_revisao, obter_documento
from renamer import processar_pdf


def test_pipeline_renomeia_quando_confianca_alta(
    temp_env: Path, monkeypatch
) -> None:
    init_db()
    input_dir = Path(temp_env / "input")
    output_dir = Path(temp_env / "output")
    origem = input_dir / "scan100.pdf"
    origem.write_bytes(b"%PDF-1.4 fake")

    monkeypatch.setattr("renamer.extrair_texto_pdf", lambda _: "Contrato de teste")
    monkeypatch.setattr(
        "renamer.extrair_campos_ocr",
        lambda _: {
            "nome_completo": "Adriana Valdirene Coelho",
            "codigo_servico": "ORT",
            "confianca": 93.0,
            "resposta_bruta": {},
        },
    )

    resultado = processar_pdf(origem)
    assert resultado["status"] == "renomeado"
    assert (output_dir / "Adriana_Valdirene_Coelho_ORT.pdf").exists()
    assert not origem.exists()


def test_pipeline_envia_para_revisao_quando_confianca_baixa(
    temp_env: Path, monkeypatch
) -> None:
    init_db()
    input_dir = Path(temp_env / "input")
    origem = input_dir / "scan101.pdf"
    origem.write_bytes(b"%PDF-1.4 fake")

    monkeypatch.setattr("renamer.extrair_texto_pdf", lambda _: "Contrato de teste")
    monkeypatch.setattr(
        "renamer.extrair_campos_ocr",
        lambda _: {
            "nome_completo": "Maria Souza",
            "codigo_servico": "PROT",
            "confianca": 70.0,
            "resposta_bruta": {},
        },
    )

    resultado = processar_pdf(origem)
    assert resultado["status"] == "revisao"
    assert origem.exists()

    revisao = listar_revisao()
    assert len(revisao) >= 1
    assert revisao[0]["id"] == resultado["id"]
    doc = obter_documento(resultado["id"])
    assert doc is not None
    assert doc["nome_sugerido"] == "Maria_Souza_PROT.pdf"
