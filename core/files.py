"""Content-addressed file storage (ported from HealthResearch library/storage.py).

Files live under settings.FILES_DIR/<core|farm-ID>/ab/<sha16>_<name>. They are only ever served
through core.views.serve_file, which checks that the user may see the file's farm.
"""
import hashlib
import mimetypes
import re
from pathlib import Path

from django.conf import settings

from .models import StoredFile

SAFE = re.compile(r"[^A-Za-z0-9._-]+")
IMAGE_TYPES = {"image/jpeg", "image/png", "image/gif", "image/webp", "image/bmp", "image/tiff"}


def safe_name(name: str, default="file") -> str:
    name = SAFE.sub("_", Path(name or "").name).strip("._") or default
    return name[-120:]


def guess_mime(name: str, fallback="application/octet-stream") -> str:
    return mimetypes.guess_type(name)[0] or fallback


def root() -> Path:
    return Path(settings.FILES_DIR)


def abs_path(rel: str) -> Path:
    base = root().resolve()
    p = (base / rel).resolve()
    if base not in p.parents:
        raise ValueError("Path escapes the files folder")
    return p


def _store(chunks, name: str, farm) -> tuple[str, str, int]:
    base = root()
    folder = "core" if farm is None else f"farm-{farm.pk}"
    (base / folder).mkdir(parents=True, exist_ok=True)
    tmp = base / folder / f".incoming-{id(chunks)}"
    h = hashlib.sha256()
    size = 0
    with open(tmp, "wb") as out:
        for chunk in chunks:
            h.update(chunk)
            size += len(chunk)
            out.write(chunk)
    sha = h.hexdigest()
    rel = Path(folder) / sha[:2] / f"{sha[:16]}_{safe_name(name)}"
    dest = base / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        tmp.unlink()
    else:
        tmp.replace(dest)
    return str(rel), sha, size


def save_upload(upload, farm, user=None) -> StoredFile:
    rel, sha, size = _store(upload.chunks(), upload.name, farm)
    f = StoredFile.objects.create(
        farm=farm, path=rel, original_name=safe_name(upload.name)[:300], sha256=sha, size=size,
        mime=getattr(upload, "content_type", "") or guess_mime(upload.name), uploaded_by=user)
    make_thumb(f)
    return f


def save_bytes(data: bytes, name: str, farm, mime: str = "", user=None) -> StoredFile:
    rel, sha, size = _store([data], name, farm)
    f = StoredFile.objects.create(farm=farm, path=rel, original_name=safe_name(name)[:300], sha256=sha,
                                  size=size, mime=mime or guess_mime(name), uploaded_by=user)
    make_thumb(f)
    return f


def save_path(path: Path, farm, user=None) -> StoredFile:
    def chunks():
        with open(path, "rb") as fh:
            while block := fh.read(1 << 20):
                yield block
    rel, sha, size = _store(chunks(), path.name, farm)
    f = StoredFile.objects.create(farm=farm, path=rel, original_name=safe_name(path.name)[:300], sha256=sha,
                                  size=size, mime=guess_mime(path.name), uploaded_by=user)
    make_thumb(f)
    return f


def file_path(f: StoredFile) -> Path:
    return abs_path(f.path)


def make_thumb(f: StoredFile) -> None:
    """Small JPEG preview for photos (phone photos are big)."""
    if f.mime not in IMAGE_TYPES:
        return
    try:
        from PIL import Image, ImageOps
        with Image.open(file_path(f)) as img:
            img = ImageOps.exif_transpose(img).convert("RGB")
            img.thumbnail((480, 480))
            rel = str(Path(f.path).with_name(Path(f.path).stem + ".thumb.jpg"))
            img.save(abs_path(rel), "JPEG", quality=82)
        f.thumb_path = rel
        f.save(update_fields=["thumb_path"])
    except Exception:  # noqa: BLE001 — a broken image must not break the upload
        pass


def copy_to_farm(f: StoredFile, farm) -> StoredFile:
    """Copy a Core file into a farm (used when copying Core content to a farm)."""
    return save_path(file_path(f), farm)
