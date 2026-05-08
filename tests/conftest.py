from pathlib import Path

import pytest


@pytest.fixture()
def temp_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    base = tmp_path / "renomeador_test"
    input_dir = base / "input"
    output_dir = base / "output"
    input_dir.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)

    db_path = base / "renomeador.db"
    monkeypatch.setenv("RENOMEADOR_DB_PATH", str(db_path))
    monkeypatch.setenv("RENOMEADOR_INPUT_DIR", str(input_dir))
    monkeypatch.setenv("RENOMEADOR_OUTPUT_DIR", str(output_dir))
    return base
