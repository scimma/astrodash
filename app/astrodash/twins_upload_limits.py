"""Resource limits for uploaded-spectrum twins search.

An upload request is public and runs model inference in a web worker, so its
size is bounded at three points:

* before Django parses the body, by the declared request length;
* while Django parses it, by an in-memory upload handler that stops at the
  byte and file-count limits, so uploaded spectra never touch disk;
* while files and ZIP members are read, by one decompressed-byte budget for
  the whole request. ZIP header sizes are never trusted.

The limits come from settings so they can be sized for the deployment.
"""

from __future__ import annotations

import hashlib
import io
import logging
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Iterable, Iterator

from django.core.cache import cache
from django.core.files.uploadedfile import InMemoryUploadedFile
from django.core.files.uploadhandler import FileUploadHandler, StopUpload

from astrodash.config.settings import get_settings
from astrodash.upload_preflight import SUPPORTED

logger = logging.getLogger(__name__)

READ_CHUNK_BYTES = 64 * 1024

REFUSAL_ATTRIBUTE = "twins_upload_refusal"


class UploadRefused(ValueError):
    """Raised when a request exceeds an upload limit; the message names it."""


@dataclass(frozen=True)
class UploadLimits:
    """The limits one upload request must stay within.

    Attributes:
        max_request_bytes: Largest request body accepted.
        max_files: Most files in one request.
        max_file_bytes: Largest single spectrum, uploaded or inside a ZIP.
        max_members: Most entries in one ZIP.
        max_spectra: Most spectra in one request, counting every file and
            every ZIP member.
        max_decompressed_bytes: Most bytes read across every file and ZIP
            member in the request, after decompression.
    """

    max_request_bytes: int
    max_files: int
    max_file_bytes: int
    max_members: int
    max_decompressed_bytes: int
    max_spectra: int = 250

    @classmethod
    def from_settings(cls) -> "UploadLimits":
        """Read the limits from the application settings."""
        settings = get_settings()
        return cls(
            max_request_bytes=settings.twins_upload_max_request_bytes,
            max_files=settings.twins_upload_max_files,
            max_file_bytes=settings.twins_upload_max_file_bytes,
            max_members=settings.twins_upload_max_zip_members,
            max_decompressed_bytes=settings.twins_upload_max_decompressed_bytes,
            max_spectra=settings.twins_upload_max_spectra,
        )


def megabytes(n: int) -> str:
    """Format a byte count as megabytes, as the limit messages state them."""
    return f"{n / (1024 * 1024):g} MB"


def _request_too_large(limits: UploadLimits) -> str:
    return f"Uploads are limited to {megabytes(limits.max_request_bytes)} per request"


def declared_length_refusal(request: Any, limits: UploadLimits) -> str | None:
    """Return a refusal message when the declared body length is over the limit.

    Args:
        request: The incoming request, before its body is read.
        limits: The upload limits.

    Returns:
        The message, or None when the declared length is acceptable.
    """
    try:
        length = int(request.META.get("CONTENT_LENGTH") or 0)
    except ValueError:
        return "The upload request has an invalid length"
    if length > limits.max_request_bytes:
        return _request_too_large(limits)
    return None


class CappedMemoryUploadHandler(FileUploadHandler):
    """Keep uploaded files in memory and stop at the byte and file-count limits.

    When a limit is crossed it records the refusal on the request and stops
    parsing, so nothing past the limit is read.
    """

    def __init__(self, request: Any, limits: UploadLimits):
        super().__init__(request)
        self.limits = limits
        self.files = 0
        self.received = 0
        self.buffer: io.BytesIO | None = None

    def _refuse(self, message: str) -> None:
        setattr(self.request, REFUSAL_ATTRIBUTE, message)
        raise StopUpload(connection_reset=True)

    def new_file(self, *args: Any, **kwargs: Any) -> None:
        super().new_file(*args, **kwargs)
        self.files += 1
        if self.files > self.limits.max_files:
            self._refuse(f"Select up to {self.limits.max_files} files per upload")
        self.buffer = io.BytesIO()

    def receive_data_chunk(self, raw_data: bytes, start: int) -> None:
        self.received += len(raw_data)
        if self.received > self.limits.max_request_bytes:
            self._refuse(_request_too_large(self.limits))
        self.buffer.write(raw_data)
        return None

    def file_complete(self, file_size: int) -> InMemoryUploadedFile:
        self.buffer.seek(0)
        return InMemoryUploadedFile(
            file=self.buffer,
            field_name=self.field_name,
            name=self.file_name,
            content_type=self.content_type,
            size=file_size,
            charset=self.charset,
            content_type_extra=self.content_type_extra,
        )


class _Budget:
    """The decompressed bytes still allowed for the request."""

    def __init__(self, limit: int):
        self.limit = limit
        self.used = 0

    def take(self, n: int) -> None:
        self.used += n
        if self.used > self.limit:
            raise UploadRefused(
                f"Uploads are limited to {megabytes(self.limit)} of spectra per request, "
                "after unzipping"
            )


def _read_member(
    archive: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    budget: _Budget,
    max_file_bytes: int,
) -> bytes:
    """Stream one ZIP member, charging the budget as bytes arrive.

    Returns:
        The member's bytes, or empty bytes when the member alone is over the
        per-file limit (it is then rejected as that file, not the request).
    """
    chunks: list[bytes] = []
    size = 0
    with archive.open(info) as member:
        while chunk := member.read(READ_CHUNK_BYTES):
            budget.take(len(chunk))
            size += len(chunk)
            if size > max_file_bytes:
                return b""
            chunks.append(chunk)
    return b"".join(chunks)


def _unsafe(info: zipfile.ZipInfo) -> bool:
    path = PurePosixPath(info.filename)
    return (
        path.is_absolute()
        or ".." in path.parts
        or "\\" in info.filename
        or bool(info.flag_bits & 1)
    )


def read_uploads(
    files: Iterable[tuple[str, Any]], limits: UploadLimits
) -> Iterator[tuple[str, bytes]]:
    """Yield each uploaded spectrum and ZIP member as ``(name, bytes)``.

    Unsafe, encrypted or oversized members are yielded with empty bytes, so
    they are rejected individually, as the preview reports them. Nested ZIPs
    and unsupported files inside a ZIP are skipped.

    Args:
        files: ``(name, file-like)`` pairs from the parsed request.
        limits: The upload limits.

    Yields:
        ``(name, bytes)`` for each spectrum.

    Raises:
        UploadRefused: When the request's decompressed bytes, its number of
            spectra, or a ZIP's entry count pass their limits.
    """
    budget = _Budget(limits.max_decompressed_bytes)
    spectra = 0
    for name, data in _read_files(files, limits, budget):
        spectra += 1
        if spectra > limits.max_spectra:
            raise UploadRefused(
                f"An upload may hold at most {limits.max_spectra} spectra, "
                "counting the files inside ZIPs"
            )
        yield name, data


def _read_files(
    files: Iterable[tuple[str, Any]], limits: UploadLimits, budget: _Budget
) -> Iterator[tuple[str, bytes]]:
    for name, handle in files:
        raw = handle.read() if hasattr(handle, "read") else handle
        if Path(name).suffix.lower() != ".zip":
            budget.take(len(raw))
            yield name, raw if len(raw) <= limits.max_file_bytes else b""
            continue
        try:
            archive = zipfile.ZipFile(io.BytesIO(raw))
        except (zipfile.BadZipFile, OSError, ValueError):
            yield name, b""
            continue
        with archive:
            infos = [m for m in archive.infolist() if not m.is_dir()]
            if len(infos) > limits.max_members:
                raise UploadRefused(
                    f"A ZIP may hold at most {limits.max_members} files"
                )
            for info in infos:
                suffix = PurePosixPath(info.filename).suffix.lower()
                if _unsafe(info):
                    yield info.filename, b""
                elif suffix in SUPPORTED:
                    try:
                        data = _read_member(
                            archive, info, budget, limits.max_file_bytes
                        )
                    except UploadRefused:
                        raise
                    except (
                        zipfile.BadZipFile,
                        zlib.error,
                        OSError,
                        EOFError,
                        NotImplementedError,
                    ):
                        # A damaged member is rejected on its own; the rest of
                        # the ZIP is still read.
                        data = b""
                    yield info.filename, data


BROWSER_KEY_PREFIX = "twins-upload:browser:"
SLOT_KEY_PREFIX = "twins-upload:slot:"


def site_slot_keys() -> list[str]:
    """Return the cache keys of the site-wide heavy-work slots.

    Twins uploads and API classifications share this pool, so heavy work
    never occupies more web workers than it allows.
    """
    slots = max(1, get_settings().twins_upload_max_concurrent)
    return [f"{SLOT_KEY_PREFIX}{i}" for i in range(slots)]


def browser_lock_key(csrf_cookie: str) -> str:
    """Return the cache key that holds one browser's upload lock.

    The CSRF cookie identifies the browser: the explorer sets it, every
    accepted upload carries it, and all of a browser's tabs share it. Only a
    hash of it is used, never the value.
    """
    return BROWSER_KEY_PREFIX + hashlib.sha256(csrf_cookie.encode()).hexdigest()


class UploadGate:
    """One upload at a time per browser, and at most a set number site-wide.

    Both are atomic ``cache.add`` entries with a timeout a little longer than
    a web worker's request timeout, so an entry left by a killed worker
    expires on its own. When the cache is unreachable the gate lets uploads
    through and logs a warning, as the rest of the app does without Redis.
    """

    def __init__(self, csrf_cookie: str | None):
        settings = get_settings()
        self.timeout = settings.twins_upload_lock_seconds
        self.browser_key = browser_lock_key(csrf_cookie) if csrf_cookie else None
        self.held: list[str] = []

    def enter(self) -> str | None:
        """Take this browser's lock and a site-wide slot.

        Returns:
            None when the upload may run, ``"browser"`` when this browser
            already has an upload running, or ``"busy"`` when every slot is
            taken.
        """
        try:
            if self.browser_key:
                if not cache.add(self.browser_key, 1, self.timeout):
                    return "browser"
                self.held.append(self.browser_key)
            for key in site_slot_keys():
                if cache.add(key, 1, self.timeout):
                    self.held.append(key)
                    return None
            self.exit()
            return "busy"
        except Exception as exc:  # noqa: BLE001 - the gate is best-effort
            logger.warning("Upload concurrency unenforced; cache unavailable: %s", exc)
            self.exit()
            return None

    def exit(self) -> None:
        """Release whatever :meth:`enter` took."""
        held, self.held = self.held, []
        try:
            for key in held:
                cache.delete(key)
        except Exception as exc:  # noqa: BLE001 - entries expire on their own
            logger.warning("Upload lock not released; cache unavailable: %s", exc)
