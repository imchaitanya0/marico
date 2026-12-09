from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
WORKBOOK = ROOT / "Marico_Synthetic_Data.xlsx"


@pytest.fixture(scope="session")
def workbook_path() -> Path:
    return WORKBOOK


@pytest.fixture(scope="session")
def ds(workbook_path):
    from app.core.data import load_dataset

    return load_dataset(workbook_path)
