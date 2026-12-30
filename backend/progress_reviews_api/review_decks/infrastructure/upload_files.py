"""Uploaded file checks: images re-encoded as JPEG and PowerPoint validation."""
import io


def _normalised_jpeg(data: bytes):
    """The upload re-encoded as a JPEG (orientation applied, metadata such as
    GPS location dropped), or None when it is not an image."""
    from PIL import Image, ImageOps

    try:
        with Image.open(io.BytesIO(data)) as probe:
            if probe.format not in {"JPEG", "PNG", "WEBP"}:
                return None
        image = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB")
    except Exception:
        return None
    image.thumbnail((2400, 2400))
    out = io.BytesIO()
    image.save(out, format="JPEG", quality=88)
    return out.getvalue()


def _is_pptx(data: bytes) -> bool:
    from pptx import Presentation

    try:
        return len(Presentation(io.BytesIO(data)).slides) > 0
    except Exception:
        return False
