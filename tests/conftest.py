"""
Shared test setup. Most tests check the price logic with round numbers, so
sales tax is off by default here; the tax tests (test_tax.py) turn it on.
Every test gets its own empty data folder, so no test can touch the real data/.
"""

import pytest

import config


@pytest.fixture(autouse=True)
def no_sales_tax_by_default(monkeypatch):
    monkeypatch.setattr(config, "SALES_TAX_RATE", 0.0)


@pytest.fixture(autouse=True)
def temp_data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "data"))
