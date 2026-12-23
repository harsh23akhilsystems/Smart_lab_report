"""Curated real photos for the lifestyle cards (report/lifestyle_photos.py)."""

from pathlib import Path
from typing import get_args

import pytest
from PIL import Image

from app.services.ai.advice.schemas import LifestyleCategory
from app.services.report import lifestyle_photos as lp


def test_every_category_has_a_photo_brief() -> None:
    assert set(lp.SHOWS) == set(get_args(LifestyleCategory))


def test_photo_missing_web_and_print(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lp, "PHOTO_DIR", tmp_path)
    lp._data_uri.cache_clear()
    assert lp.photo("sleep", embed=False) is None  # no file → card keeps its icon-only look
    Image.new("RGB", (8, 8)).save(tmp_path / "sleep.webp", "WEBP")
    web = lp.photo("sleep", embed=False)
    assert web is not None and web["src"] == "/static/img/lifestyle/sleep.webp" and web["alt"]
    pdf = lp.photo("sleep", embed=True)
    assert pdf is not None and str(pdf["src"]).startswith("data:image/webp;base64,")
    assert lp.photo("unknown", embed=False) is None
    lp._data_uri.cache_clear()
