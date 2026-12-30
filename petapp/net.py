"""Safe HTTP client helpers, URL/ID validation, and Windows DPAPI secret storage."""

from __future__ import annotations

import base64
import ctypes
import hashlib
import ipaddress
import json
import logging
import re
import socket
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

USER_AGENT = "Deskling/2.1"
DEFAULT_MAX_JSON_BYTES = 10 * 1024 * 1024
DEFAULT_MAX_IMAGE_BYTES = 10 * 1024 * 1024
DEFAULT_MAX_MODEL_BYTES = 150 * 1024 * 1024
_CHUNK_SIZE = 64 * 1024

_DPAPI_PREFIX = "dpapi:"


def sanitize_id(value: str, *, max_len: int = 32, fallback: str = "item") -> str:
    """Strictly sanitize an external identifier to ``[A-Za-z0-9_-]``."""

    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "_", str(value or "")).strip("_-")
    if not cleaned:
        return fallback
    return cleaned[:max_len]


def safe_upload_filename(path: Path | str, default_ext: str = "png") -> str:
    """Return an ASCII-safe upload filename for multipart form-data headers."""

    ext = re.sub(r"[^A-Za-z0-9]+", "", Path(path).suffix.lstrip(".").lower())
    if ext not in {"png", "jpg", "jpeg", "webp", "bmp"}:
        ext = default_ext
    return f"upload.{ext}"


_FAKE_IP_NETWORK = ipaddress.ip_network("198.18.0.0/15")


def _is_blocked_ip(
    addr: ipaddress.IPv4Address | ipaddress.IPv6Address,
    *,
    allow_fake_ip: bool = False,
) -> bool:
    if allow_fake_ip and isinstance(addr, ipaddress.IPv4Address) and addr in _FAKE_IP_NETWORK:
        return False
    return bool(
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


def _has_active_proxy(scheme: str, host: str) -> bool:
    """Return True when the system/env routes ``scheme`` traffic through an HTTP(S) proxy."""

    try:
        proxies = urllib.request.getproxies()
    except Exception:
        return False
    if not proxies:
        return False
    proxy_url = proxies.get(scheme) or proxies.get("https") or proxies.get("http") or proxies.get("all")
    if not proxy_url:
        return False
    return not urllib.request.proxy_bypass(host)


def _is_loopback_host(host: str) -> bool:
    lower = host.lower().strip("[]")
    if lower in {"localhost", "127.0.0.1", "::1"}:
        return True
    try:
        return ipaddress.ip_address(lower).is_loopback
    except ValueError:
        return False


def _is_internal_hostname(host: str) -> bool:
    lower = host.lower().strip(".").strip("[]")
    return lower in {"localhost", "metadata.google.internal"} or lower.endswith(
        (".local", ".internal", ".localhost", ".lan")
    )


def validate_url(
    url: str,
    *,
    allow_localhost_http: bool = False,
    resolve_dns: bool = True,
) -> str:
    """Validate that ``url`` uses HTTPS and does not target private/local networks.

    Rejects ``file://``, ``ftp://``, credentials in URLs, and loopback/private/
    link-local IP addresses (mitigating SSRF and local file exfiltration).
    When ``allow_localhost_http=True``, explicitly permits ``http://127.0.0.1``
    or ``http://localhost`` for user-configured local inference endpoints.
    """

    raw = str(url or "").strip()
    parsed = urllib.parse.urlsplit(raw)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").strip()

    if not host:
        raise ValueError(f"无效的 URL（缺少主机名）：{raw}")
    if parsed.username or parsed.password:
        raise ValueError("URL 不允许包含内嵌凭据。")

    is_local = _is_loopback_host(host)
    if scheme == "https":
        pass
    elif scheme == "http" and allow_localhost_http and is_local:
        return raw
    else:
        raise ValueError(f"仅允许 HTTPS 协议的外部链接（已拒绝：{scheme or 'unknown'}://）。")

    if is_local:
        if allow_localhost_http:
            return raw
        raise ValueError(f"已拒绝访问本机地址：{host}")

    if _is_internal_hostname(host):
        raise ValueError(f"已拒绝访问内网主机名：{host}")

    # Direct IP literal check (never allow Fake-IP or private IP literals directly)
    try:
        ip = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        ip = None
    if ip is not None:
        if _is_blocked_ip(ip, allow_fake_ip=False):
            raise ValueError(f"已拒绝访问内网或保留 IP 地址：{host}")
        return raw

    # When an explicit HTTP(S) proxy (e.g. Clash/corporate proxy) is active,
    # the proxy resolves public hostnames remotely while local DNS may return
    # Fake-IP or placeholder addresses.  Skip local DNS blocking in that case;
    # in direct/TUN mode allow RFC 2544 Fake-IP (198.18.0.0/15) while still
    # blocking real LAN/loopback/metadata DNS rebinding.
    if resolve_dns and not _has_active_proxy(scheme, host):
        try:
            infos = socket.getaddrinfo(host, parsed.port or 443, type=socket.SOCK_STREAM)
        except OSError:
            infos = []
        for _family, _socktype, _proto, _canonname, sockaddr in infos:
            ip_text = str(sockaddr[0]).split("%", 1)[0]
            try:
                resolved_ip = ipaddress.ip_address(ip_text)
            except ValueError:
                continue
            if _is_blocked_ip(resolved_ip, allow_fake_ip=True):
                raise ValueError(f"域名 {host} 解析到受限内网地址，已阻止请求。")

    return raw


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def __init__(self, *, allow_localhost_http: bool = False) -> None:
        super().__init__()
        self._allow_localhost_http = allow_localhost_http

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        resolved = urllib.parse.urljoin(req.full_url, newurl)
        validate_url(resolved, allow_localhost_http=self._allow_localhost_http)
        return super().redirect_request(req, fp, code, msg, headers, resolved)


def open_url(
    req_or_url: str | urllib.request.Request,
    *,
    timeout: float = 30.0,
    allow_localhost_http: bool = False,
) -> Any:
    """Open an HTTP/HTTPS URL with strict scheme, anti-SSRF, and redirect checks."""

    if isinstance(req_or_url, str):
        validated = validate_url(req_or_url, allow_localhost_http=allow_localhost_http)
        request = urllib.request.Request(validated, headers={"User-Agent": USER_AGENT})
    else:
        validate_url(req_or_url.full_url, allow_localhost_http=allow_localhost_http)
        request = req_or_url
        if not request.has_header("User-agent"):
            request.add_header("User-Agent", USER_AGENT)
    opener = urllib.request.build_opener(
        _SafeRedirectHandler(allow_localhost_http=allow_localhost_http)
    )
    return opener.open(request, timeout=timeout)


def _read_bounded(resp: Any, max_bytes: int) -> bytes:
    buf = bytearray()
    while True:
        chunk = resp.read(_CHUNK_SIZE)
        if not chunk:
            break
        buf.extend(chunk)
        if len(buf) > max_bytes:
            raise RuntimeError(f"远端响应体积超过上限（>{max_bytes // (1024 * 1024)} MB）。")
    return bytes(buf)


def fetch_bytes(
    url: str,
    *,
    timeout: float = 20.0,
    max_bytes: int = DEFAULT_MAX_IMAGE_BYTES,
    headers: dict[str, str] | None = None,
    allow_localhost_http: bool = False,
) -> bytes:
    req_headers = {"User-Agent": USER_AGENT}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(
        validate_url(url, allow_localhost_http=allow_localhost_http),
        headers=req_headers,
    )
    with open_url(req, timeout=timeout, allow_localhost_http=allow_localhost_http) as resp:
        return _read_bounded(resp, max_bytes)


def fetch_json(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    payload: dict[str, Any] | None = None,
    timeout: float = 30.0,
    max_bytes: int = DEFAULT_MAX_JSON_BYTES,
    allow_localhost_http: bool = False,
) -> Any:
    req_headers = {"User-Agent": USER_AGENT}
    if headers:
        req_headers.update(headers)
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(
        validate_url(url, allow_localhost_http=allow_localhost_http),
        data=data,
        headers=req_headers,
        method=method,
    )
    try:
        with open_url(req, timeout=timeout, allow_localhost_http=allow_localhost_http) as resp:
            raw = _read_bounded(resp, max_bytes).decode("utf-8", errors="replace")
            return json.loads(raw)
    except urllib.error.HTTPError as exc:
        body = exc.read(512).decode("utf-8", errors="replace")[:300]
        raise RuntimeError(f"云端接口返回 HTTP {exc.code}: {body}") from exc
    except ValueError:
        raise
    except Exception as exc:
        raise RuntimeError(f"网络请求失败：{exc}") from exc


def iter_sse_json(
    url: str,
    *,
    method: str = "POST",
    headers: dict[str, str] | None = None,
    payload: dict[str, Any] | None = None,
    timeout: float = 30.0,
    max_bytes: int = DEFAULT_MAX_JSON_BYTES,
    allow_localhost_http: bool = False,
) -> Any:
    """Stream Server-Sent Events JSON chunks (OpenAI-compatible) safely.

    If the remote endpoint ignores ``stream: true`` and returns a standard JSON
    body instead of ``text/event-stream``, the parsed JSON object is yielded once
    so callers handle both seamlessly.
    """

    req_headers = {"User-Agent": USER_AGENT, "Accept": "text/event-stream, application/json"}
    if headers:
        req_headers.update(headers)
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(
        validate_url(url, allow_localhost_http=allow_localhost_http),
        data=data,
        headers=req_headers,
        method=method,
    )
    try:
        with open_url(req, timeout=timeout, allow_localhost_http=allow_localhost_http) as resp:
            ctype = str(resp.headers.get("Content-Type") or "").lower()
            if "text/event-stream" not in ctype:
                raw = _read_bounded(resp, max_bytes).decode("utf-8", errors="replace").strip()
                if raw:
                    yield json.loads(raw)
                return
            total = 0
            for raw_line in resp:
                total += len(raw_line)
                if total > max_bytes:
                    raise RuntimeError("流式响应体积超过安全上限。")
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line or line.startswith(":"):
                    continue
                if line.startswith("data:"):
                    body = line[5:].strip()
                    if not body or body == "[DONE]":
                        if body == "[DONE]":
                            break
                        continue
                    try:
                        yield json.loads(body)
                    except ValueError:
                        continue
    except urllib.error.HTTPError as exc:
        body = exc.read(512).decode("utf-8", errors="replace")[:300]
        raise RuntimeError(f"云端接口返回 HTTP {exc.code}: {body}") from exc
    except ValueError:
        raise
    except Exception as exc:
        raise RuntimeError(f"流式网络请求失败：{exc}") from exc


def download_file(
    url: str,
    dest: Path,
    *,
    timeout: float = 120.0,
    max_bytes: int = DEFAULT_MAX_MODEL_BYTES,
    expected_magic: bytes | None = None,
    expected_sha256: str | None = None,
    headers: dict[str, str] | None = None,
    allow_localhost_http: bool = False,
) -> Path:
    """Atomically download a remote file with size, magic-header, and optional SHA-256 checks."""

    validated = validate_url(url, allow_localhost_http=allow_localhost_http)
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    req_headers = {"User-Agent": USER_AGENT}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(validated, headers=req_headers)

    hasher = hashlib.sha256() if expected_sha256 else None
    total = 0
    header_buf = bytearray()

    try:
        with open_url(req, timeout=timeout, allow_localhost_http=allow_localhost_http) as resp, tmp.open("wb") as fh:
            while True:
                chunk = resp.read(_CHUNK_SIZE)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise RuntimeError(f"下载文件超过大小限制（>{max_bytes // (1024 * 1024)} MB）。")
                if expected_magic is not None and len(header_buf) < len(expected_magic):
                    header_buf.extend(chunk[: len(expected_magic) - len(header_buf)])
                if hasher is not None:
                    hasher.update(chunk)
                fh.write(chunk)

        if expected_magic is not None and bytes(header_buf) != expected_magic:
            raise RuntimeError("下载的文件格式校验失败（魔数头不匹配），可能返回了错误页面。")
        if expected_sha256 is not None and hasher is not None:
            actual = hasher.hexdigest().lower()
            if actual != expected_sha256.strip().lower():
                raise RuntimeError("下载文件 SHA-256 校验失败，文件可能已损坏。")

        tmp.replace(dest)
        return dest
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"下载云端文件失败 (HTTP {exc.code})") from exc
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError(f"下载云端文件失败：{exc}") from exc
    finally:
        tmp.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# Windows DPAPI secret storage (zero external dependencies)
# ---------------------------------------------------------------------------

if sys.platform == "win32":
    from ctypes import wintypes

    class _DATA_BLOB(ctypes.Structure):
        _fields_ = [
            ("cbData", wintypes.DWORD),
            ("pbData", ctypes.POINTER(ctypes.c_byte)),
        ]

    _crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    _crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),
        wintypes.LPCWSTR,
        ctypes.POINTER(_DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DATA_BLOB),
    ]
    _crypt32.CryptProtectData.restype = wintypes.BOOL

    _crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),
        ctypes.POINTER(wintypes.LPWSTR),
        ctypes.POINTER(_DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DATA_BLOB),
    ]
    _crypt32.CryptUnprotectData.restype = wintypes.BOOL

    _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    _kernel32.LocalFree.restype = ctypes.c_void_p

    _CRYPTPROTECT_UI_FORBIDDEN = 0x1


def protect_secret(plaintext: str) -> str:
    """Encrypt a local API key with Windows DPAPI (current-user scope)."""

    value = str(plaintext or "").strip()
    if not value:
        return ""
    if value.startswith(_DPAPI_PREFIX):
        return value
    if sys.platform != "win32":
        return value
    try:
        raw = value.encode("utf-8")
        buf = (ctypes.c_byte * len(raw)).from_buffer_copy(raw)
        in_blob = _DATA_BLOB(len(raw), buf)
        out_blob = _DATA_BLOB()
        ok = _crypt32.CryptProtectData(
            ctypes.byref(in_blob),
            "DesklingSecret",
            None,
            None,
            None,
            _CRYPTPROTECT_UI_FORBIDDEN,
            ctypes.byref(out_blob),
        )
        if not ok:
            log.warning("DPAPI 加密失败，将以原值保留")
            return value
        try:
            encrypted = ctypes.string_at(out_blob.pbData, out_blob.cbData)
            return _DPAPI_PREFIX + base64.b64encode(encrypted).decode("ascii")
        finally:
            _kernel32.LocalFree(out_blob.pbData)
    except Exception as exc:
        log.warning("DPAPI 加密异常：%s", exc)
        return value


def unprotect_secret(stored: str) -> str:
    """Decrypt a DPAPI-protected secret (transparently accepts legacy plaintext)."""

    value = str(stored or "").strip()
    if not value:
        return ""
    if not value.startswith(_DPAPI_PREFIX):
        return value
    if sys.platform != "win32":
        return ""
    try:
        encrypted = base64.b64decode(value[len(_DPAPI_PREFIX) :].encode("ascii"))
        if not encrypted:
            return ""
        buf = (ctypes.c_byte * len(encrypted)).from_buffer_copy(encrypted)
        in_blob = _DATA_BLOB(len(encrypted), buf)
        out_blob = _DATA_BLOB()
        ok = _crypt32.CryptUnprotectData(
            ctypes.byref(in_blob),
            None,
            None,
            None,
            None,
            _CRYPTPROTECT_UI_FORBIDDEN,
            ctypes.byref(out_blob),
        )
        if not ok:
            log.warning("DPAPI 解密失败（可能来自其他 Windows 账户）")
            return ""
        try:
            plain = ctypes.string_at(out_blob.pbData, out_blob.cbData)
            return plain.decode("utf-8")
        finally:
            _kernel32.LocalFree(out_blob.pbData)
    except Exception as exc:
        log.warning("DPAPI 解密异常：%s", exc)
        return ""
