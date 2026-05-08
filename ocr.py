import logging
import os
from pathlib import Path

import pytesseract
from pytesseract import TesseractNotFoundError
from pdf2image import convert_from_path
from pdf2image.exceptions import PDFPopplerTimeoutError


LOGGER = logging.getLogger(__name__)
DEFAULT_TESSERACT_WINDOWS = Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe")


def _resolver_tesseract_cmd() -> str:
    """Resolve path do executável do Tesseract para Windows/env custom."""
    cmd_env = os.getenv("RENOMEADOR_TESSERACT_CMD", "").strip()
    if cmd_env:
        return cmd_env
    if os.name == "nt" and DEFAULT_TESSERACT_WINDOWS.exists():
        return str(DEFAULT_TESSERACT_WINDOWS)
    return pytesseract.pytesseract.tesseract_cmd


def _resolver_ocr_dpi() -> int:
    """
    DPI da rasterização (só 1ª página). Padrão 300 (melhor leitura de cabeçalhos).
    Defina RENOMEADOR_OCR_DPI=200 para acelerar se a qualidade continuar aceitável.
    """
    raw = (os.getenv("RENOMEADOR_OCR_DPI") or "300").strip()
    try:
        d = int(raw)
        return max(120, min(400, d))
    except ValueError:
        return 300


def _resolver_poppler_timeout_sec() -> int:
    """
    Segundos máximos para pdftoppm (Poppler) por PDF.
    Evita fila/UI presas em PDFs corrompidos ou muito pesados.
    """
    raw = (os.getenv("RENOMEADOR_POPPLER_TIMEOUT_SEC") or "120").strip()
    try:
        return max(10, min(600, int(raw)))
    except ValueError:
        return 120


def _resolver_tesseract_timeout_sec() -> int:
    """Segundos máximos para cada chamada ao Tesseract na 1ª página."""
    raw = (os.getenv("RENOMEADOR_TESSERACT_TIMEOUT_SEC") or "120").strip()
    try:
        return max(10, min(600, int(raw)))
    except ValueError:
        return 120


def _resolver_tesseract_config() -> str | None:
    """
    Opções extra do Tesseract (ex.: --psm 6). Por defeito vazio = comportamento nativo do Tesseract.
    """
    cfg = os.getenv("RENOMEADOR_TESSERACT_CONFIG", "").strip()
    return cfg if cfg else None


def _ocr_grayscale() -> bool:
    """Escala de cinzentos acelera um pouco; por defeito desligado para melhor leitura em papel timbrado."""
    v = os.getenv("RENOMEADOR_OCR_GRAYSCALE", "0").strip().lower()
    return v in ("1", "true", "yes", "on")


def _altura_corte_topo(altura_total: int) -> int:
    """
    Faixa vertical no topo da 1ª página enviada ao OCR.

    Por defeito: ~1/3 da página (comportamento original, cabeçalhos e contratos longos).

    Modo compacto (mais rápido, mais risco de cortar dados): defina RENOMEADOR_OCR_TOP_LINES
    (ex.: 4) e opcionalmente RENOMEADOR_OCR_LINES_PER_PAGE_EST (ex.: 40).

    Modo fração explícita: RENOMEADOR_OCR_TOP_FRACTION (0,05–1), ex.: 0,25.
    """
    if altura_total <= 0:
        return 1

    if os.getenv("RENOMEADOR_OCR_TOP_LINES", "").strip():
        try:
            linhas = int(os.getenv("RENOMEADOR_OCR_TOP_LINES", "4").strip())
        except ValueError:
            linhas = 14
        linhas = max(1, min(30, linhas))
        try:
            ref = float(
                (os.getenv("RENOMEADOR_OCR_LINES_PER_PAGE_EST") or "40").strip().replace(",", ".")
            )
        except ValueError:
            ref = 40.0
        ref = max(15.0, min(80.0, ref))
        ratio = min(1.0, linhas / ref)
        px = max(1, int(altura_total * ratio))
        try:
            min_px = int((os.getenv("RENOMEADOR_OCR_TOP_MIN_PX") or "80").strip())
        except ValueError:
            min_px = 80
        min_px = max(48, min(500, min_px))
        return min(altura_total, max(min_px, px))

    frac_env = os.getenv("RENOMEADOR_OCR_TOP_FRACTION", "").strip()
    if frac_env:
        try:
            fr = float(frac_env.replace(",", "."))
        except ValueError:
            fr = 0.3333
    else:
        fr = 0.3333
    fr = max(0.05, min(1.0, fr))
    return max(1, int(altura_total * fr))


def extrair_texto_pdf(pdf_path: Path, idioma: str = "por") -> str:
    """
    Extrai texto da primeira página: faixa superior (por defeito ~1/3 da altura).
    """
    if not pdf_path.exists():
        raise FileNotFoundError(f"PDF não encontrado: {pdf_path}")
    if pdf_path.suffix.lower() != ".pdf":
        raise ValueError(f"Arquivo não é PDF: {pdf_path.name}")

    dpi = _resolver_ocr_dpi()
    poppler_timeout = _resolver_poppler_timeout_sec()
    try:
        imagens = convert_from_path(
            str(pdf_path),
            dpi=dpi,
            first_page=1,
            last_page=1,
            grayscale=_ocr_grayscale(),
            thread_count=1,
            timeout=poppler_timeout,
        )
    except PDFPopplerTimeoutError as exc:
        LOGGER.warning("Timeout do Poppler ao rasterizar: %s", pdf_path.name)
        raise RuntimeError(
            "Conversão do PDF excedeu o tempo limite (Poppler). "
            "Aumente RENOMEADOR_POPPLER_TIMEOUT_SEC ou verifique o ficheiro."
        ) from exc
    except Exception as exc:
        LOGGER.exception("Erro ao converter PDF em imagem: %s", pdf_path)
        raise RuntimeError(f"Falha ao converter PDF: {exc}") from exc

    pytesseract.pytesseract.tesseract_cmd = _resolver_tesseract_cmd()

    if not imagens:
        LOGGER.warning("Nenhuma página convertida para o arquivo %s", pdf_path.name)
        return ""

    imagem = imagens[0]
    largura, altura = imagem.size
    corte_altura = _altura_corte_topo(altura)
    imagem_topo = imagem.crop((0, 0, largura, corte_altura))

    tess_cfg = _resolver_tesseract_config()
    tess_timeout = _resolver_tesseract_timeout_sec()
    try:
        if tess_cfg:
            texto_final = pytesseract.image_to_string(
                imagem_topo,
                lang=idioma,
                config=tess_cfg,
                timeout=tess_timeout,
            ).strip()
        else:
            texto_final = pytesseract.image_to_string(
                imagem_topo,
                lang=idioma,
                config="",
                timeout=tess_timeout,
            ).strip()
    except TesseractNotFoundError as exc:
        raise RuntimeError(
            "Tesseract não encontrado. Instale o Tesseract OCR e/ou defina "
            "a variável RENOMEADOR_TESSERACT_CMD com o caminho do executável "
            "(ex.: C:\\Program Files\\Tesseract-OCR\\tesseract.exe)."
        ) from exc
    except RuntimeError as exc:
        if "tesseract process timeout" in str(exc).lower():
            LOGGER.warning("Timeout do Tesseract: %s", pdf_path.name)
            raise RuntimeError(
                "OCR excedeu o tempo limite (Tesseract). "
                "Aumente RENOMEADOR_TESSERACT_TIMEOUT_SEC ou reduza RENOMEADOR_OCR_DPI."
            ) from exc
        LOGGER.exception("Erro de OCR na primeira página do arquivo %s", pdf_path.name)
        texto_final = ""
    except Exception:
        LOGGER.exception("Erro de OCR na primeira página do arquivo %s", pdf_path.name)
        texto_final = ""

    if not texto_final:
        LOGGER.warning("OCR não retornou texto para o arquivo %s", pdf_path.name)

    return texto_final
