from pathlib import Path
import uuid

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile

from app.api.deps import current_user
from app.core.config import settings
from app.models import User

router = APIRouter(prefix="/uploads", tags=["uploads"])
ALLOWED = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp", ".pdf": "application/pdf"}


@router.post("", status_code=201)
async def upload_file(file: UploadFile = File(...), _user: User = Depends(current_user)):
    ext = Path(file.filename or "").suffix.lower()
    if ext not in ALLOWED or file.content_type != ALLOWED[ext]:
        raise HTTPException(415, "Only JPEG, PNG, WebP images and PDF files are accepted")
    content = await file.read(settings.upload_max_bytes + 1)
    if not content:
        raise HTTPException(422, "Uploaded file is empty")
    if len(content) > settings.upload_max_bytes:
        raise HTTPException(413, "File exceeds upload size limit")
    # Verify common file signatures rather than trusting the supplied MIME type.
    signatures = {".jpg": (b"\xff\xd8\xff",), ".jpeg": (b"\xff\xd8\xff",), ".png": (b"\x89PNG\r\n\x1a\n",), ".webp": (b"RIFF",), ".pdf": (b"%PDF-",)}
    if not any(content.startswith(signature) for signature in signatures[ext]):
        raise HTTPException(415, "File contents do not match the declared type")
    if ext == ".webp" and content[8:12] != b"WEBP":
        raise HTTPException(415, "Invalid WebP file")
    directory = Path(settings.media_dir)
    directory.mkdir(parents=True, exist_ok=True)
    filename = f"{uuid.uuid4().hex}{ext}"
    (directory / filename).write_bytes(content)
    return {"filename": filename, "url": f"/media/{filename}", "size": len(content), "content_type": ALLOWED[ext]}
