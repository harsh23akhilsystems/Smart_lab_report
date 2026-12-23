"""Hospital logo and certificate uploads: checked by content (not by name or browser type), then stored.

Logos are decoded and re-encoded as PNG (at most 800 px), so only plain pixels are kept: no SVG, scripts,
metadata or a second file hidden inside. Certificates may be a PDF, PNG or JPEG; images are re-encoded
the same way. PDFs are kept as they are and only ever served, as a download, to that hospital's staff
and to admins.
"""

import hashlib
import io

from PIL import Image, UnidentifiedImageError

from app.models import AssetKind, HospitalAsset

LOGO_MAX_BYTES = 2 * 1024 * 1024
CERT_MAX_BYTES = 5 * 1024 * 1024
LOGO_MAX_PX = 800
MAX_PIXELS = 25_000_000  # refuse decompression bombs before decoding


class AssetError(ValueError):
    """Safe message for the person uploading."""


def sniff(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"%PDF-"):
        return "application/pdf"
    return None


def _png(data: bytes, max_px: int) -> bytes:
    try:
        with Image.open(io.BytesIO(data)) as im:
            if im.width * im.height > MAX_PIXELS:
                raise AssetError("This image is too large. Use one under 5000 × 5000 pixels.")
            im.load()
            img = im.convert("RGBA")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as e:
        raise AssetError("This image could not be read. Upload a PNG or JPG file.") from e
    img.thumbnail((max_px, max_px))
    out = io.BytesIO()
    img.save(out, format="PNG", optimize=True)
    return out.getvalue()


def make_logo(hospital_id: str, kind: AssetKind, data: bytes) -> HospitalAsset:
    if not data:
        raise AssetError("The logo file is empty.")
    if len(data) > LOGO_MAX_BYTES:
        raise AssetError("Logos must be 2 MB or smaller.")
    if sniff(data) not in ("image/png", "image/jpeg"):
        raise AssetError("Logos must be a PNG or JPG image.")
    png = _png(data, LOGO_MAX_PX)
    return HospitalAsset(
        hospital_id=hospital_id,
        kind=kind,
        content_type="image/png",
        data=png,
        sha256=hashlib.sha256(png).hexdigest(),
    )


def make_certificate(hospital_id: str, data: bytes) -> HospitalAsset:
    if not data:
        raise AssetError("The certificate file is empty.")
    if len(data) > CERT_MAX_BYTES:
        raise AssetError("Certificates must be 5 MB or smaller.")
    kind = sniff(data)
    if kind is None:
        raise AssetError("Certificates must be a PDF, PNG or JPG file.")
    if kind != "application/pdf":
        data, kind = _png(data, 2400), "image/png"
    return HospitalAsset(
        hospital_id=hospital_id,
        kind=AssetKind.CERTIFICATE,
        content_type=kind,
        data=data,
        sha256=hashlib.sha256(data).hexdigest(),
    )


def data_uri(asset: HospitalAsset | None) -> str | None:
    """Inline image for the report and the PDF (no extra request, works offline in the PDF renderer)."""
    if asset is None or asset.kind == AssetKind.CERTIFICATE or asset.content_type != "image/png":
        return None
    import base64

    return "data:image/png;base64," + base64.b64encode(asset.data).decode()
