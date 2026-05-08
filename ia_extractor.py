"""Extração de nome do contratante e código do contrato a partir do texto OCR (regex/heurísticas locais)."""

import re
from typing import Any

CODIGOS_SERVICO_CONHECIDOS = {"ORT", "IMPL", "PROT", "ENDO", "PERIO", "CIR", "CLIN", "EST"}
LABELS_NOME = ("nome", "paciente", "contratante", "titular")


def _normalizar_codigo(codigo: str | None) -> str | None:
    if not codigo:
        return None
    return re.sub(r"[^A-Z0-9]", "", codigo.upper()) or None


def _normalizar_nome(nome: Any) -> str | None:
    if not isinstance(nome, str):
        return None
    nome = re.split(r"[,;|]|(?:\bCPF\b)|(?:\bRG\b)|(?:\bCONTRATO\b)", nome, maxsplit=1, flags=re.IGNORECASE)[0]
    nome_limpo = re.sub(r"\s+", " ", nome).strip()
    return nome_limpo.title() if nome_limpo else None


def _extrair_nome_local(texto_ocr: str) -> str | None:
    match_contratante = re.search(
        r"CONTRATANTE\s*[:\-]?\s*([^\r\n]{5,120})",
        texto_ocr,
        flags=re.IGNORECASE,
    )
    if match_contratante:
        return _normalizar_nome(match_contratante.group(1))

    for linha in texto_ocr.splitlines():
        linha_limpa = linha.strip()
        if not linha_limpa:
            continue

        low = linha_limpa.lower()
        if any(label in low for label in LABELS_NOME):
            match = re.search(
                r"(?:nome|paciente|contratante|titular)\s*[:\-]\s*([A-Za-zÀ-ÿ][A-Za-zÀ-ÿ\s]{5,80})",
                linha_limpa,
                flags=re.IGNORECASE,
            )
            if match:
                return _normalizar_nome(match.group(1))

    candidatos = re.findall(
        r"\b([A-ZÀ-Ý][a-zà-ÿ]+(?:\s+[A-ZÀ-Ý][a-zà-ÿ]+){1,4})\b",
        texto_ocr,
    )
    for candidato in candidatos:
        nome = _normalizar_nome(candidato)
        if nome and len(nome.split()) >= 2:
            return nome
    return None


def _extrair_codigo_local(texto_ocr: str) -> str | None:
    match_contrato = re.search(
        r"CONTRATO\s+DE\s+PRESTA[ÇC][AÃ]O\s+DE\s+SERVI[ÇC]OS.*?(?:N[º°O]\s*)?([A-Z]{3,8}\s*\d{2,})",
        texto_ocr.upper(),
        flags=re.IGNORECASE | re.DOTALL,
    )
    if match_contrato:
        return _normalizar_codigo(match_contrato.group(1))

    match_prefixo = re.search(r"\b([A-Z]{3,8}\d{2,})\b", texto_ocr.upper())
    if match_prefixo:
        return _normalizar_codigo(match_prefixo.group(1))

    match_prefixo_com_espaco = re.search(r"\b([A-Z]{3,8}\s+\d{2,})\b", texto_ocr.upper())
    if match_prefixo_com_espaco:
        return _normalizar_codigo(match_prefixo_com_espaco.group(1))

    for linha in texto_ocr.splitlines():
        linha_limpa = linha.strip()
        if not linha_limpa:
            continue
        match = re.search(r"(?:codigo|código|servico|serviço)\s*[:\-]?\s*([A-Za-z0-9\-]{3,12})", linha_limpa, flags=re.IGNORECASE)
        if match:
            codigo = _normalizar_codigo(match.group(1))
            if codigo:
                return codigo

    tokens = re.findall(r"\b[A-Z]{3,6}\b", texto_ocr.upper())
    for token in tokens:
        if token in CODIGOS_SERVICO_CONHECIDOS:
            return token
    return None


def extrair_campos_ocr(texto_ocr: str) -> dict[str, Any]:
    """Retorna nome_completo, codigo_servico (ex.: CLI000986), confianca e metadados."""
    if not texto_ocr or not texto_ocr.strip():
        raise ValueError("Texto OCR vazio; não é possível extrair campos.")

    nome_completo = _extrair_nome_local(texto_ocr)
    codigo_servico = _extrair_codigo_local(texto_ocr)

    confianca = 35.0
    if nome_completo:
        confianca += 40.0
    if codigo_servico:
        confianca += 25.0

    return {
        "nome_completo": nome_completo,
        "codigo_servico": codigo_servico,
        "confianca": round(min(confianca, 99.0), 2),
        "resposta_bruta": {"fonte": "regex_local"},
    }
