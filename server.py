"""PoC de servidor MCP + MarkItDown con bridge HTTP local para Modulo 7.5."""

from __future__ import annotations

import argparse
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import socket
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import URLError
from urllib.parse import unquote, urlparse
from urllib.request import Request, urlopen

from markitdown import MarkItDown
from mcp.server.mcpserver import MCPServer
from pdfminer.converter import TextConverter
from pdfminer.layout import LAParams
from pdfminer.pdfinterp import PDFPageInterpreter, PDFResourceManager
from pdfminer.pdfpage import PDFPage

from library_store import DEFAULT_CACHE_DIR, LibraryStore

MAX_UPLOAD_BYTES = 50 * 1024 * 1024  # 50 MB
DEFAULT_PORT = int(os.environ.get("MCP_BRIDGE_PORT", "8765"))
DEFAULT_ALLOWED_ORIGINS = frozenset(
    {
        "https://dev-modulo-7-5-web.danielcm.workers.dev",
        "https://modulo-7-5-web.danielcm.workers.dev",
    }
)
LOCALHOST_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


@dataclass
class ActiveDocument:
    file_id: str
    filename: str
    sha256: str
    markdown: str
    updated_at: float
    current_page: int | None = None
    total_pages: int | None = None


_state_lock = threading.Lock()
_active_doc: ActiveDocument | None = None
_markdown_cache: dict[str, str] = {}
_md_converter = MarkItDown()
_proxy_base_url: str | None = None
_bridge_port: int = DEFAULT_PORT
_http_server: ThreadingHTTPServer | None = None
_library_store = LibraryStore()


def _normalize_origin(origin: str) -> str:
    return origin.strip().rstrip("/")


def _extra_allowed_origins() -> set[str]:
    raw = os.environ.get("MCP_ALLOWED_ORIGINS", "")
    return {_normalize_origin(item) for item in raw.split(",") if item.strip()}


def is_allowed_origin(origin: str) -> bool:
    normalized = _normalize_origin(origin)
    if not normalized:
        return False
    if normalized in DEFAULT_ALLOWED_ORIGINS or normalized in _extra_allowed_origins():
        return True
    parsed = urlparse(normalized)
    if parsed.scheme not in {"http", "https"}:
        return False
    host = (parsed.hostname or "").lower()
    return host in LOCALHOST_HOSTS


class PairingStore:
    """Almacén local de tokens emitidos mediante pairing implícito."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (DEFAULT_CACHE_DIR / "paired_clients.json")
        self._lock = threading.Lock()
        self._internal_token: str = ""
        self._clients: dict[str, dict[str, object]] = {}
        self._load()

    def _load(self) -> None:
        with self._lock:
            if self.path.exists():
                try:
                    data = json.loads(self.path.read_text(encoding="utf-8"))
                    self._internal_token = str(data.get("internal_token") or "")
                    raw_clients = data.get("clients")
                    if isinstance(raw_clients, dict):
                        self._clients = {
                            str(k): dict(v)
                            for k, v in raw_clients.items()
                            if isinstance(v, dict) and v.get("token")
                        }
                except (OSError, ValueError):
                    self._clients = {}
            if not self._internal_token:
                self._internal_token = secrets.token_urlsafe(32)
                self._save_locked()

    def _save_locked(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "internal_token": self._internal_token,
            "clients": self._clients,
        }
        tmp_path = self.path.with_suffix(".tmp")
        tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp_path.replace(self.path)

    def get_internal_token(self) -> str:
        with self._lock:
            return self._internal_token

    def has_paired_clients(self) -> bool:
        with self._lock:
            return len(self._clients) > 0

    def issue_token(self, client_id: str, origin: str | None) -> str:
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._clients[client_id] = {
                "token": token,
                "origin": _normalize_origin(origin) if origin else None,
                "updated_at": time.time(),
            }
            self._save_locked()
        return token

    def is_valid_token(self, candidate: str) -> bool:
        if not candidate:
            return False
        with self._lock:
            if hmac.compare_digest(candidate, self._internal_token):
                return True
            return any(
                hmac.compare_digest(candidate, str(entry.get("token", "")))
                for entry in self._clients.values()
            )


_pairing_store = PairingStore()


def _log(msg: str) -> None:
    # Nunca escribir a stdout porque stdio MCP lo usa para JSON-RPC.
    print(f"[mcp-bridge] {msg}", file=sys.stderr, flush=True)


def _extract_pdf_with_page_markers(pdf_path: str) -> str:
    rsrcmgr = PDFResourceManager()
    laparams = LAParams()
    pages_md: list[str] = []
    with open(pdf_path, "rb") as fp:
        for page_num, page in enumerate(PDFPage.get_pages(fp), start=1):
            buf = io.StringIO()
            device = TextConverter(rsrcmgr, buf, laparams=laparams)
            interpreter = PDFPageInterpreter(rsrcmgr, device)
            interpreter.process_page(page)
            device.close()
            text = buf.getvalue().strip()
            pages_md.append(f"<!-- page: {page_num} -->\n{text}")
    return "\n\n".join(pages_md)


def _count_pdf_pages(markdown: str) -> int | None:
    matches = re.findall(r"<!-- page: \d+ -->", markdown)
    return len(matches) if matches else None


def _extract_page_section(markdown: str, page: int) -> str | None:
    marker = f"<!-- page: {page} -->"
    start = markdown.find(marker)
    if start == -1:
        return None
    next_match = re.search(r"<!-- page: \d+ -->", markdown[start + len(marker) :])
    if next_match:
        end = start + len(marker) + next_match.start()
        return markdown[start:end].strip()
    return markdown[start:].strip()


def convert_bytes_to_markdown(data: bytes, filename: str) -> tuple[str, str]:
    digest = hashlib.sha256(data).hexdigest()
    with _state_lock:
        cached = _markdown_cache.get(digest)
    if cached is not None:
        return digest, cached

    suffix = Path(filename).suffix.lower() or ".bin"
    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
            tmp.write(data)
            tmp_path = tmp.name
        if suffix == ".pdf":
            markdown = _extract_pdf_with_page_markers(tmp_path)
            if not markdown.strip():
                result = _md_converter.convert(tmp_path)
                markdown = result.text_content or ""
        else:
            result = _md_converter.convert(tmp_path)
            markdown = result.text_content or ""
    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.remove(tmp_path)

    with _state_lock:
        _markdown_cache[digest] = markdown
    return digest, markdown


def set_active_document(data: bytes, filename: str, file_id: str) -> ActiveDocument:
    digest, markdown = convert_bytes_to_markdown(data, filename)
    total_pages = _count_pdf_pages(markdown)
    with _state_lock:
        global _active_doc
        prev_page = (
            _active_doc.current_page
            if _active_doc is not None and _active_doc.file_id == file_id
            else (1 if total_pages else None)
        )
        doc = ActiveDocument(
            file_id=file_id,
            filename=filename,
            sha256=digest,
            markdown=markdown,
            updated_at=time.time(),
            current_page=prev_page,
            total_pages=total_pages,
        )
        _active_doc = doc
    _log(f"Documento activo actualizado: {filename} ({len(markdown)} chars)")
    return doc


def set_active_document_page(
    file_id: str, page: int, total_pages: int | None = None
) -> bool:
    with _state_lock:
        if _active_doc is None or _active_doc.file_id != str(file_id):
            return False
        _active_doc.current_page = page
        if total_pages is not None and _active_doc.total_pages is None:
            _active_doc.total_pages = total_pages
    return True


def _fetch_remote_active_document(base_url: str) -> ActiveDocument | None:
    req = Request(
        f"{base_url}/active-document/content",
        headers={"Authorization": f"Bearer {_pairing_store.get_internal_token()}"},
    )
    with urlopen(req, timeout=3) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    if not payload.get("has_document"):
        return None
    return ActiveDocument(
        file_id=str(payload["file_id"]),
        filename=str(payload["filename"]),
        sha256=str(payload.get("sha256", "")),
        markdown=str(payload.get("markdown", "")),
        updated_at=float(payload.get("updated_at", 0.0)),
        current_page=payload.get("current_page"),
        total_pages=payload.get("total_pages"),
    )


def _try_start_local_bridge(port: int, *, start_thread: bool = True) -> bool:
    global _http_server, _proxy_base_url
    try:
        server = start_bridge_server(port)
    except OSError:
        return False
    if start_thread:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
    with _state_lock:
        _http_server = server
        _proxy_base_url = None
    return True


def get_active_document() -> ActiveDocument | None:
    with _state_lock:
        proxy_url = _proxy_base_url
        port = _bridge_port
        local_doc = _active_doc
    if proxy_url is None:
        return local_doc
    try:
        return _fetch_remote_active_document(proxy_url)
    except (URLError, OSError, ValueError) as exc:
        _log(f"Bridge en {proxy_url} no disponible ({exc}); intentando tomar el puerto {port}.")
        if _try_start_local_bridge(port):
            _log(f"Este proceso asumió el bridge HTTP en http://127.0.0.1:{port}")
        return None


class BridgeHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        _log(format % args)

    def _get_origin(self) -> str | None:
        return self.headers.get("Origin")

    def _send_cors_headers(self) -> None:
        origin = self._get_origin()
        if origin and is_allowed_origin(origin):
            self.send_header("Access-Control-Allow-Origin", _normalize_origin(origin))
            self.send_header("Vary", "Origin")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header(
            "Access-Control-Allow-Headers",
            "Authorization, Content-Type, X-File-Name, X-File-Id, X-Course-Id, X-Display-Name, X-Updated-At",
        )
        self.send_header("Access-Control-Allow-Private-Network", "true")

    def _check_origin(self) -> bool:
        origin = self._get_origin()
        if origin and not is_allowed_origin(origin):
            self._send_json(403, {"error": "Origin not allowed"})
            return False
        return True

    def _require_auth(self) -> bool:
        auth_header = self.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            token = auth_header[7:].strip()
            if _pairing_store.is_valid_token(token):
                return True
        self._send_json(401, {"error": "Unauthorized"})
        return False

    def _send_json(self, status: int, payload: dict[str, object]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self._send_cors_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self) -> None:
        if not self._check_origin():
            return
        self.send_response(204)
        self._send_cors_headers()
        self.end_headers()

    def do_GET(self) -> None:
        if not self._check_origin():
            return

        if self.path == "/health":
            status = _library_store.get_sync_status()
            self._send_json(
                200,
                {
                    "ok": True,
                    "auth_required": True,
                    "paired": _pairing_store.has_paired_clients(),
                    "synced_files_count": len(status["files"]),
                    "courses_count": status["courses_count"],
                    "modules_count": status["modules_count"],
                    "calendar_events_count": status["calendar_events_count"],
                },
            )
            return

        if self.path == "/sync/status":
            if not self._require_auth():
                return
            self._send_json(200, _library_store.get_sync_status())
            return

        if self.path == "/active-document":
            if not self._require_auth():
                return
            doc = get_active_document()
            if not doc:
                self._send_json(200, {"has_document": False})
                return
            self._send_json(
                200,
                {
                    "has_document": True,
                    "file_id": doc.file_id,
                    "filename": doc.filename,
                    "markdown_chars": len(doc.markdown),
                    "current_page": doc.current_page,
                    "total_pages": doc.total_pages,
                    "updated_at": doc.updated_at,
                },
            )
            return

        if self.path == "/active-document/content":
            if not self._require_auth():
                return
            with _state_lock:
                doc = _active_doc
            if not doc:
                self._send_json(200, {"has_document": False})
                return
            self._send_json(
                200,
                {
                    "has_document": True,
                    "file_id": doc.file_id,
                    "filename": doc.filename,
                    "sha256": doc.sha256,
                    "markdown": doc.markdown,
                    "current_page": doc.current_page,
                    "total_pages": doc.total_pages,
                    "updated_at": doc.updated_at,
                },
            )
            return

        self._send_json(404, {"error": "Not found"})

    def _read_body_bytes(self) -> bytes | None:
        raw_len = self.headers.get("Content-Length")
        if not raw_len:
            self._send_json(400, {"error": "Missing Content-Length"})
            return None

        content_length = int(raw_len)
        if content_length <= 0 or content_length > MAX_UPLOAD_BYTES:
            self._send_json(413, {"error": "Invalid or oversized payload"})
            return None

        return self.rfile.read(content_length)

    def do_POST(self) -> None:
        if not self._check_origin():
            return

        if self.path == "/pair":
            raw_len = self.headers.get("Content-Length")
            client_id = ""
            if raw_len:
                try:
                    length = int(raw_len)
                except ValueError:
                    self._send_json(400, {"error": "Invalid Content-Length"})
                    return
                if length > 0:
                    if length > 16 * 1024:
                        self._send_json(413, {"error": "Payload too large"})
                        return
                    try:
                        payload = json.loads(self.rfile.read(length).decode("utf-8"))
                        if isinstance(payload, dict) and payload.get("client_id"):
                            client_id = str(payload["client_id"]).strip()
                    except ValueError:
                        self._send_json(400, {"error": "Invalid JSON"})
                        return
            if not client_id:
                client_id = secrets.token_hex(16)
            token = _pairing_store.issue_token(client_id, self._get_origin())
            self._send_json(
                200,
                {
                    "ok": True,
                    "paired": True,
                    "client_id": client_id,
                    "token": token,
                },
            )
            return

        if not self._require_auth():
            return

        if self.path == "/sync/catalog":
            data = self._read_body_bytes()
            if data is None:
                return
            try:
                payload = json.loads(data.decode("utf-8"))
                counts = _library_store.sync_catalog(payload)
            except Exception as exc:
                _log(f"Error sincronizando catálogo: {exc}")
                self._send_json(400, {"error": str(exc)})
                return
            self._send_json(200, {"ok": True, **counts})
            return

        if self.path == "/sync/file":
            data = self._read_body_bytes()
            if data is None:
                return
            raw_file_id = self.headers.get("X-File-Id")
            raw_course_id = self.headers.get("X-Course-Id", "0")
            if not raw_file_id:
                self._send_json(400, {"error": "Missing X-File-Id"})
                return
            try:
                file_id = int(raw_file_id)
                course_id = int(raw_course_id)
            except ValueError:
                self._send_json(400, {"error": "Invalid X-File-Id or X-Course-Id"})
                return

            filename = unquote(self.headers.get("X-File-Name", f"file-{file_id}.bin"))
            display_name = unquote(self.headers.get("X-Display-Name", filename))
            updated_at = self.headers.get("X-Updated-At", "")
            mime_type = self.headers.get("Content-Type", "application/octet-stream")

            try:
                digest, markdown = convert_bytes_to_markdown(data, filename)
                _library_store.upsert_file(
                    file_id=file_id,
                    course_id=course_id,
                    filename=filename,
                    display_name=display_name,
                    mime_type=mime_type,
                    size_bytes=len(data),
                    updated_at=updated_at,
                    sha256=digest,
                    markdown=markdown,
                )
            except Exception as exc:
                _log(f"Error convirtiendo archivo sincronizado {filename}: {exc}")
                self._send_json(500, {"error": str(exc)})
                return

            self._send_json(
                200,
                {
                    "ok": True,
                    "file_id": file_id,
                    "markdown_chars": len(markdown),
                    "sha256": digest,
                },
            )
            return

        if self.path == "/active-document/page":
            data = self._read_body_bytes()
            if data is None:
                return
            try:
                payload = json.loads(data.decode("utf-8"))
                file_id = str(payload["file_id"])
                page = int(payload["page"])
                total_pages = (
                    int(payload["total_pages"])
                    if payload.get("total_pages") is not None
                    else None
                )
            except (KeyError, TypeError, ValueError) as exc:
                self._send_json(400, {"error": f"Payload inválido: {exc}"})
                return
            updated = set_active_document_page(file_id, page, total_pages)
            self._send_json(200, {"ok": updated, "file_id": file_id, "page": page})
            return

        if self.path != "/active-document":
            self._send_json(404, {"error": "Not found"})
            return

        data = self._read_body_bytes()
        if data is None:
            return
        raw_name = self.headers.get("X-File-Name", "documento.bin")
        filename = unquote(raw_name)
        file_id = self.headers.get("X-File-Id", filename)

        try:
            doc = set_active_document(data, filename, file_id)
        except Exception as exc:
            _log(f"Error convirtiendo {filename}: {exc}")
            self._send_json(500, {"error": str(exc)})
            return

        self._send_json(
            200,
            {
                "ok": True,
                "file_id": doc.file_id,
                "filename": doc.filename,
                "markdown_chars": len(doc.markdown),
            },
        )


class ExclusiveBridgeHTTPServer(ThreadingHTTPServer):
    """HTTP server que falla si otro proceso ya ocupa el puerto."""

    allow_reuse_address = False

    def server_bind(self) -> None:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def start_bridge_server(port: int) -> ThreadingHTTPServer:
    server = ExclusiveBridgeHTTPServer(("127.0.0.1", port), BridgeHandler)
    _log(f"Bridge HTTP escuchando en http://127.0.0.1:{port}")
    return server


mcp = MCPServer("modulo7-active-doc")


@mcp.tool()
def get_active_document_info() -> dict[str, object]:
    """Obtiene metadatos del documento actualmente abierto en Modulo 7.5."""
    doc = get_active_document()
    if not doc:
        return {
            "has_document": False,
            "message": "No hay ningún documento enviado al bridge todavía.",
        }
    lines = doc.markdown.splitlines()
    return {
        "has_document": True,
        "file_id": doc.file_id,
        "filename": doc.filename,
        "markdown_chars": len(doc.markdown),
        "total_lines": len(lines),
        "current_page": doc.current_page,
        "total_pages": doc.total_pages,
    }


@mcp.tool()
def get_active_document_headings() -> list[str]:
    """Devuelve los encabezados Markdown (#, ##, ###) del documento abierto."""
    doc = get_active_document()
    if not doc:
        return ["No hay ningún documento abierto."]
    headings = [
        f"L{idx}: {line}"
        for idx, line in enumerate(doc.markdown.splitlines(), start=1)
        if line.lstrip().startswith("#")
    ]
    return headings or ["El documento no tiene encabezados Markdown detectados."]


def _paginate_markdown(markdown: str, start_char: int, max_chars: int) -> str:
    safe_start = max(0, start_char)
    safe_limit = max(500, min(max_chars, 30000))
    chunk = markdown[safe_start : safe_start + safe_limit]
    has_more = safe_start + safe_limit < len(markdown)
    footer = (
        f"\n\n--- [Mostrando chars {safe_start}..{safe_start + len(chunk)} de {len(markdown)}"
        + (f" | usa start_char={safe_start + len(chunk)} para continuar]" if has_more else " | FIN]")
    )
    return chunk + footer


@mcp.tool()
def read_active_document_markdown(
    start_char: int = 0, max_chars: int = 15000, page: int | None = None
) -> str:
    """Lee el documento abierto convertido a Markdown (por página PDF o paginado por caracteres)."""
    doc = get_active_document()
    if not doc:
        return "No hay ningún documento abierto."
    if page is not None:
        section = _extract_page_section(doc.markdown, page)
        if section is None:
            return f"No se encontró la página {page} en {doc.filename}."
        return _paginate_markdown(section, start_char, max_chars)
    return _paginate_markdown(doc.markdown, start_char, max_chars)


@mcp.tool()
def search_in_active_document(query: str, context_chars: int = 400) -> list[str]:
    """Busca coincidencias de texto dentro del documento abierto."""
    doc = get_active_document()
    if not doc:
        return ["No hay ningún documento abierto."]
    q = query.strip().lower()
    if not q:
        return ["La búsqueda está vacía."]
    lower_text = doc.markdown.lower()
    matches: list[str] = []
    idx = 0
    while len(matches) < 8:
        pos = lower_text.find(q, idx)
        if pos == -1:
            break
        start = max(0, pos - context_chars)
        end = min(len(doc.markdown), pos + len(q) + context_chars)
        matches.append(doc.markdown[start:end])
        idx = pos + len(q)
    return matches or [f"Sin coincidencias para '{query}'."]


@mcp.tool()
def list_courses(favorites_only: bool = False) -> list[dict[str, object]]:
    """Lista los cursos sincronizados desde Módulo 7.5 con su conteo de módulos y archivos descargados."""
    return _library_store.list_courses(favorites_only=favorites_only)


@mcp.tool()
def list_modules(course_id: int | None = None) -> list[dict[str, object]]:
    """Lista los módulos sincronizados, opcionalmente filtrados por course_id."""
    return _library_store.list_modules(course_id=course_id)


@mcp.tool()
def list_downloaded_files(
    course_id: int | None = None,
    module_id: int | None = None,
    query: str | None = None,
) -> list[dict[str, object]]:
    """Lista todos los archivos ya descargados en Módulo 7.5, filtrables por curso, módulo o nombre."""
    return _library_store.list_downloaded_files(
        course_id=course_id,
        module_id=module_id,
        query=query,
    )


@mcp.tool()
def get_downloaded_file_headings(file_id: int) -> list[str]:
    """Devuelve los encabezados Markdown (#, ##, ###) de un archivo descargado por su file_id."""
    record = _library_store.get_file_markdown(file_id)
    if not record:
        return [f"No se encontró ningún archivo descargado con file_id={file_id}."]
    headings = [
        f"L{idx}: {line}"
        for idx, line in enumerate(str(record["markdown"]).splitlines(), start=1)
        if line.lstrip().startswith("#")
    ]
    return headings or ["El documento no tiene encabezados Markdown detectados."]


@mcp.tool()
def read_downloaded_file(
    file_id: int,
    start_char: int = 0,
    max_chars: int = 15000,
    page: int | None = None,
) -> str:
    """Lee el contenido Markdown de un archivo descargado (por file_id), por página PDF o paginado por caracteres."""
    record = _library_store.get_file_markdown(file_id)
    if not record:
        return f"No se encontró ningún archivo descargado con file_id={file_id}."
    header = f"# {record['display_name']} (Curso: {record['course_name']} | file_id={file_id})\n\n"
    markdown = str(record["markdown"])
    if page is not None:
        section = _extract_page_section(markdown, page)
        if section is None:
            return f"No se encontró la página {page} en {record['display_name']}."
        return header + _paginate_markdown(section, start_char, max_chars)
    return header + _paginate_markdown(markdown, start_char, max_chars)


@mcp.tool()
def search_in_downloaded_files(
    query: str,
    course_id: int | None = None,
    module_id: int | None = None,
    context_chars: int = 300,
) -> list[dict[str, object]]:
    """Busca texto dentro de todos los archivos descargados, pudiendo filtrar por course_id y/o module_id."""
    return _library_store.search_in_files(
        query=query,
        course_id=course_id,
        module_id=module_id,
        context_chars=context_chars,
    )


@mcp.tool()
def list_calendar_events(
    from_date: str | None = None,
    to_date: str | None = None,
    course_id: int | None = None,
    limit: int = 50,
) -> list[dict[str, object]]:
    """Lista los eventos del calendario de Módulo 7.5 (entregas de Canvas y eventos personalizados)."""
    return _library_store.list_calendar_events(
        from_date=from_date,
        to_date=to_date,
        course_id=course_id,
        limit=limit,
    )


def main() -> None:
    global _bridge_port, _proxy_base_url
    parser = argparse.ArgumentParser(description="MCP + MarkItDown bridge PoC")
    parser.add_argument(
        "--bridge-only",
        action="store_true",
        help="Ejecuta solo el bridge HTTP sin iniciar el servidor MCP stdio.",
    )
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = parser.parse_args()
    _bridge_port = args.port

    if not _try_start_local_bridge(args.port, start_thread=not args.bridge_only):
        if args.bridge_only:
            _log(
                f"Error: el puerto {args.port} ya está en uso (¿otro bridge ejecutándose?)."
            )
            sys.exit(1)
        _proxy_base_url = f"http://127.0.0.1:{args.port}"
        _log(
            f"Puerto {args.port} ya ocupado; ejecutando MCP en modo proxy hacia {_proxy_base_url}"
        )

    if args.bridge_only and _http_server is not None:
        try:
            _http_server.serve_forever()
        except KeyboardInterrupt:
            _http_server.shutdown()
        return

    try:
        mcp.run(transport="stdio")
    finally:
        if _http_server is not None:
            _http_server.shutdown()


if __name__ == "__main__":
    main()
