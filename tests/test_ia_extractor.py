import pytest

from ia_extractor import _normalizar_codigo, extrair_campos_ocr


def test_normalizar_codigo() -> None:
    assert _normalizar_codigo(" ort-01 ") == "ORT01"
    assert _normalizar_codigo(None) is None


def test_extrair_campos_erro_quando_texto_vazio() -> None:
    with pytest.raises(ValueError):
        extrair_campos_ocr("")


def test_extrair_campos_contratante_e_prefixo_contrato() -> None:
    texto = """
    CONTRATANTE: Luis Carlos da Silva
    CONTRATO DE PRESTAÇÃO DE SERVIÇOS ODONTOLOGICOS Nº CLIO06711
    """
    dados = extrair_campos_ocr(texto)
    assert dados["nome_completo"] == "Luis Carlos Da Silva"
    assert dados["codigo_servico"] == "CLIO06711"


def test_extrair_nome_para_na_virgula() -> None:
    texto = """
    CONTRATANTE: Luis Carlos da Silva, brasileiro, casado
    CONTRATO DE PRESTACAO DE SERVICOS ODONTOLOGICOS N CLIO 06711
    """
    dados = extrair_campos_ocr(texto)
    assert dados["nome_completo"] == "Luis Carlos Da Silva"
    assert dados["codigo_servico"] == "CLIO06711"
