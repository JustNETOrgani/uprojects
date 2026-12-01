import cloudinary
import cloudinary
import cloudinary.uploader
from fastapi import UploadFile, HTTPException

from app.core.config import settings


async def upload_qr_to_cloudinary(file_path: str) -> str:
    """Async version for Cloudinary upload"""
    if not all(
        (
            settings.CLOUDINARY_CLOUD_NAME,
            settings.CLOUDINARY_API_KEY,
            settings.CLOUDINARY_API_SECRET,
        )
    ):
        raise HTTPException(
            status_code=503,
            detail="Cloudinary is not configured; QR image upload is unavailable.",
        )
    result = cloudinary.uploader.upload(file_path, folder="qrcodes")
    return result["secure_url"]
