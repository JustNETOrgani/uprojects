import pytest
from fastapi import HTTPException

from app.core import uploader


@pytest.mark.asyncio
async def test_qr_upload_reports_missing_cloudinary_configuration(monkeypatch):
    monkeypatch.setattr(uploader.settings, "CLOUDINARY_CLOUD_NAME", None)
    monkeypatch.setattr(uploader.settings, "CLOUDINARY_API_KEY", None)
    monkeypatch.setattr(uploader.settings, "CLOUDINARY_API_SECRET", None)

    with pytest.raises(HTTPException) as exc_info:
        await uploader.upload_qr_to_cloudinary("unused.png")

    assert exc_info.value.status_code == 503
    assert "Cloudinary is not configured" in exc_info.value.detail
