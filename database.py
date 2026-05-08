import sqlite3
import os
from pathlib import Path
from typing import Any


DEFAULT_DB_PATH = Path(__file__).resolve().parent / "renomeador.db"


def _db_path() -> Path:
    path = os.getenv("RENOMEADOR_DB_PATH")
    return Path(path) if path else DEFAULT_DB_PATH


def get_connection() -> sqlite3.Connection:
    db_path = _db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, check_same_thread=False, timeout=30.0)
    conn.execute("PRAGMA busy_timeout=10000")
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA synchronous=NORMAL")
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS documentos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                arquivo_original TEXT NOT NULL,
                arquivo_saida TEXT,
                caminho_input TEXT NOT NULL,
                caminho_output TEXT,
                texto_ocr TEXT,
                nome_extraido TEXT,
                codigo_extraido TEXT,
                nome_sugerido TEXT,
                confianca REAL DEFAULT 0,
                status TEXT NOT NULL,
                erro TEXT,
                criado_em TEXT DEFAULT CURRENT_TIMESTAMP,
                atualizado_em TEXT DEFAULT CURRENT_TIMESTAMP
            )
            """
        )


def inserir_documento(payload: dict[str, Any]) -> int:
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO documentos (
                arquivo_original, arquivo_saida, caminho_input, caminho_output,
                texto_ocr, nome_extraido, codigo_extraido, nome_sugerido, confianca,
                status, erro
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                payload.get("arquivo_original"),
                payload.get("arquivo_saida"),
                payload.get("caminho_input"),
                payload.get("caminho_output"),
                payload.get("texto_ocr"),
                payload.get("nome_extraido"),
                payload.get("codigo_extraido"),
                payload.get("nome_sugerido"),
                payload.get("confianca", 0),
                payload.get("status", "pendente"),
                payload.get("erro"),
            ),
        )
        doc_id = cur.lastrowid
    return int(doc_id)


def atualizar_documento(doc_id: int, campos: dict[str, Any]) -> None:
    if not campos:
        return
    with get_connection() as conn:
        cur = conn.cursor()
        atribs = ", ".join([f"{chave} = ?" for chave in campos.keys()])
        valores = list(campos.values())
        valores.append(doc_id)
        cur.execute(
            f"""
            UPDATE documentos
            SET {atribs}, atualizado_em = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            valores,
        )


def contar_por_status(status: str) -> int:
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM documentos WHERE status = ?", (status,))
        return int(cur.fetchone()[0])


def repor_processando_interrompidos() -> int:
    """
    Volta a marcar como pendente os registos presos em 'processando' (ex.: reload do Uvicorn
    ou encerramento abrupto enquanto o worker corria).
    """
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            UPDATE documentos
            SET status = 'pendente', atualizado_em = CURRENT_TIMESTAMP
            WHERE status = 'processando'
            """
        )
        return int(cur.rowcount or 0)


def listar_ids_pendentes_fifo() -> list[int]:
    """IDs com status pendente, do mais antigo ao mais recente (fila justa)."""
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT id FROM documentos
            WHERE status = 'pendente'
            ORDER BY id ASC
            """
        )
        return [int(row[0]) for row in cur.fetchall()]


def listar_documentos(limit: int = 1000) -> list[dict[str, Any]]:
    """Lista os N registos mais recentes (UI). Fila + histórico partilham este payload."""
    limite = max(1, min(int(limit), 5000))
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT *
            FROM documentos
            ORDER BY id DESC
            LIMIT ?
            """,
            (limite,),
        )
        rows = [dict(row) for row in cur.fetchall()]
    return rows


def listar_ids_renomeados(limite: int = 5000) -> list[int]:
    """IDs com status renomeado e nome de saída definido (para pacotes ZIP)."""
    cap = max(1, min(int(limite), 20_000))
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT id FROM documentos
            WHERE status = 'renomeado'
              AND arquivo_saida IS NOT NULL
              AND TRIM(arquivo_saida) != ''
            ORDER BY id ASC
            LIMIT ?
            """,
            (cap,),
        )
        return [int(row[0]) for row in cur.fetchall()]


def listar_revisao() -> list[dict[str, Any]]:
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT *
            FROM documentos
            WHERE status = 'revisao'
            ORDER BY id ASC
            """
        )
        rows = [dict(row) for row in cur.fetchall()]
    return rows


def obter_documento(doc_id: int) -> dict[str, Any] | None:
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT * FROM documentos WHERE id = ?", (doc_id,))
        row = cur.fetchone()
    return dict(row) if row else None


def obter_documento_por_caminho_input(caminho: Path | str) -> dict[str, Any] | None:
    """Último registo cujo caminho_input resolve para o mesmo ficheiro (até 500 IDs recentes)."""
    try:
        alvo = Path(caminho).resolve()
    except OSError:
        alvo = Path(caminho)
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT * FROM documentos
            ORDER BY id DESC
            LIMIT 500
            """
        )
        for row in cur.fetchall():
            doc = dict(row)
            ci = doc.get("caminho_input") or ""
            try:
                if Path(ci).resolve() == alvo:
                    return doc
            except OSError:
                if ci == str(alvo):
                    return doc
    return None


def excluir_documento(doc_id: int) -> int:
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute("DELETE FROM documentos WHERE id = ?", (doc_id,))
        return int(cur.rowcount or 0)


def apagar_todos_documentos() -> int:
    """Remove todos os registros da tabela documentos (zera histórico no site)."""
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM documentos")
        total = int(cur.fetchone()[0])
        cur.execute("DELETE FROM documentos")
        try:
            cur.execute("DELETE FROM sqlite_sequence WHERE name = 'documentos'")
        except sqlite3.OperationalError:
            pass
    return total
