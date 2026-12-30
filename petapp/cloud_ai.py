"""Cloud AI integration for single-image-to-3D (.glb), anime redraw, and online catalogs.

Uses :mod:`petapp.net` for strict HTTPS validation, anti-SSRF redirect guards,
bounded downloads, and glTF magic-header verification.  Catalog constants and
animation label storage live in :mod:`petapp.catalogs` and are re-exported here
for backwards compatibility.
"""

from __future__ import annotations

import base64
import json
import logging
import shutil
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Callable

from . import net
from .ai_recreate import make_vrm_placeholder_png
from .catalogs import (  # noqa: F401
    CC0_VRM_CATALOG,
    ONLINE_VRMA_CATALOG,
    OPEN_SOURCE_AVATARS_URL,
    get_cc0_vrm_entry,
    load_animation_labels,
    save_animation_label,
)

log = logging.getLogger(__name__)

TRIPO_BASE_URL = "https://api.tripo3d.ai/v2/openapi"
HUNYUAN3D_SPACE_URL = "https://tencent-hunyuan3d-2.hf.space"
DEFAULT_IMAGE_API_BASE = "https://api.siliconflow.cn/v1"
DEFAULT_IMAGE_MODEL = "Kwai-Kolors/Kolors"


def fetch_online_cc0_catalog(*, timeout: float = 20.0) -> list[dict[str, str]]:
    """Fetch 300+ online CC0 VRM avatars from Open Source Avatars (zero local storage)."""

    try:
        raw = net.fetch_json(
            OPEN_SOURCE_AVATARS_URL,
            timeout=timeout,
            max_bytes=15 * 1024 * 1024,
        )
    except Exception as exc:
        raise RuntimeError(f"连接在线开源模型库失败：{exc}") from exc

    items = raw if isinstance(raw, list) else (raw.get("avatars", []) if isinstance(raw, dict) else [])
    result: list[dict[str, str]] = []
    seen_ids: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        if not item.get("is_public", True) or item.get("is_draft", False):
            continue
        fmt = str(item.get("format") or "").upper()
        url = str(item.get("model_file_url") or "").strip()
        if not url or (fmt and fmt != "VRM"):
            continue
        try:
            url = net.validate_url(url, resolve_dns=False)
        except ValueError:
            continue
        raw_aid = str(item.get("id") or "").strip()
        name = str(item.get("name") or "").strip()
        if not raw_aid or not name:
            continue
        safe_aid = net.sanitize_id(raw_aid, max_len=16, fallback="")
        if not safe_aid:
            continue
        entry_id = f"osa_{safe_aid}"
        if entry_id in seen_ids:
            continue
        seen_ids.add(entry_id)

        desc = str(item.get("description") or "").strip() or "开源 CC0 3D VRM 模型"
        thumb = str(item.get("thumbnail_url") or "").strip()
        if thumb:
            try:
                thumb = net.validate_url(thumb, resolve_dns=False)
            except ValueError:
                thumb = ""
        result.append(
            {
                "id": entry_id,
                "name": name[:24],
                "subtitle": "开源 CC0 · 3D",
                "style": desc[:60],
                "size": "在线按需下载",
                "license": "CC0",
                "accent": "#6366F1",
                "url": url,
                "thumbnail_url": thumb,
            }
        )
    return result


def download_vrm_from_url(
    url: str,
    out_vrm_path: Path,
    *,
    label: str = "3D 模型",
    progress_cb: Callable[[str], None] | None = None,
    timeout: float = 120.0,
) -> Path:
    """Download any remote .vrm file and validate its glTF binary magic header."""

    if progress_cb:
        progress_cb(f"正在下载开源 CC0 3D 模型「{label}」…")
    return net.download_file(
        url,
        out_vrm_path,
        timeout=timeout,
        max_bytes=120 * 1024 * 1024,
        expected_magic=b"glTF",
    )


def download_vrma_from_url(
    url: str,
    out_vrma_path: Path,
    *,
    label: str = "3D 动捕",
    progress_cb: Callable[[str], None] | None = None,
    timeout: float = 60.0,
) -> Path:
    """Download a remote .vrma animation file and verify its glTF header."""

    if progress_cb:
        progress_cb(f"正在下载开源动捕动作「{label}」…")
    return net.download_file(
        url,
        out_vrma_path,
        timeout=timeout,
        max_bytes=30 * 1024 * 1024,
        expected_magic=b"glTF",
    )


def _encode_image_data_uri(source_image: Path, max_side: int = 1024) -> str:
    """Encode an image as a compact data URI, resizing huge photos when Pillow is available."""

    try:
        import io
        from PIL import Image

        with Image.open(source_image) as im:
            rgb = im.convert("RGB")
            if max(rgb.size) > max_side:
                rgb.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            rgb.save(buf, format="JPEG", quality=90)
            b64 = base64.b64encode(buf.getvalue()).decode("ascii")
            return f"data:image/jpeg;base64,{b64}"
    except Exception:
        b64 = base64.b64encode(source_image.read_bytes()).decode("ascii")
        mime = "image/jpeg" if source_image.suffix.lower() in {".jpg", ".jpeg"} else "image/png"
        return f"data:{mime};base64,{b64}"


def _multipart_upload(
    url: str,
    file_path: Path,
    *,
    api_key: str,
    field_name: str = "file",
    timeout: float = 45.0,
) -> dict[str, Any]:
    validated = net.validate_url(url)
    boundary = f"----DesklingBoundary{uuid.uuid4().hex}"
    safe_name = net.safe_upload_filename(file_path)
    ext = Path(safe_name).suffix.lstrip(".")
    mime = "image/jpeg" if ext in {"jpg", "jpeg"} else f"image/{ext}"
    file_bytes = file_path.read_bytes()

    body = bytearray()
    body.extend(f"--{boundary}\r\n".encode("ascii"))
    body.extend(
        f'Content-Disposition: form-data; name="{field_name}"; filename="{safe_name}"\r\n'.encode("ascii")
    )
    body.extend(f"Content-Type: {mime}\r\n\r\n".encode("ascii"))
    body.extend(file_bytes)
    body.extend(f"\r\n--{boundary}--\r\n".encode("ascii"))

    req = urllib.request.Request(
        validated,
        data=bytes(body),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "User-Agent": net.USER_AGENT,
        },
        method="POST",
    )
    try:
        with net.open_url(req, timeout=timeout) as resp:
            raw = resp.read(net.DEFAULT_MAX_JSON_BYTES).decode("utf-8", errors="replace")
            return dict(json.loads(raw))
    except urllib.error.HTTPError as exc:
        detail = exc.read(512).decode("utf-8", errors="replace")[:300]
        raise RuntimeError(f"Tripo3D 上传图片失败 (HTTP {exc.code}): {detail}") from exc


def _prepare_upload_png(file_path: Path, max_side: int = 768) -> bytes:
    """Normalize any local photo (Chinese path / WebP / huge JPEG) into a clean RGB PNG."""

    try:
        import io
        from PIL import Image

        with Image.open(file_path) as im:
            rgb = im.convert("RGB")
            if max(rgb.size) > max_side:
                rgb.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            rgb.save(buf, format="PNG")
            return buf.getvalue()
    except Exception:
        return file_path.read_bytes()


def _is_localhost_url(url: str) -> bool:
    low = str(url or "").strip().lower()
    return low.startswith(("http://127.0.0.1", "http://localhost", "http://[::1]"))


def _gradio_upload(
    space_url: str,
    file_path: Path,
    *,
    hf_token: str = "",
    timeout: float = 45.0,
) -> str:
    """Upload a local image to a Gradio Space (or local Gradio 3D server) and return its temp path."""

    is_local = _is_localhost_url(space_url)
    upload_url = net.validate_url(f"{space_url.rstrip('/')}/upload", allow_localhost_http=is_local)
    boundary = f"----DesklingGradio{uuid.uuid4().hex}"
    file_bytes = _prepare_upload_png(file_path)

    body = bytearray()
    body.extend(f"--{boundary}\r\n".encode("ascii"))
    body.extend(b'Content-Disposition: form-data; name="files"; filename="input.png"\r\n')
    body.extend(b"Content-Type: image/png\r\n\r\n")
    body.extend(file_bytes)
    body.extend(f"\r\n--{boundary}--\r\n".encode("ascii"))

    headers = {
        "Content-Type": f"multipart/form-data; boundary={boundary}",
        "User-Agent": net.USER_AGENT,
    }
    if hf_token.strip():
        headers["Authorization"] = f"Bearer {hf_token.strip()}"

    req = urllib.request.Request(upload_url, data=bytes(body), headers=headers, method="POST")
    try:
        with net.open_url(req, timeout=timeout, allow_localhost_http=is_local) as resp:
            res = json.loads(resp.read(net.DEFAULT_MAX_JSON_BYTES).decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        detail = exc.read(512).decode("utf-8", errors="replace")[:300]
        raise RuntimeError(f"上传图片到免费云端失败 (HTTP {exc.code}): {detail}") from exc
    except Exception as exc:
        raise RuntimeError(f"连接免费云端服务失败：{exc}") from exc

    if isinstance(res, list) and res and isinstance(res[0], str):
        return res[0]
    raise RuntimeError(f"云端上传未返回文件路径：{res}")


def _extract_glb_candidates(obj: Any, base_url: str) -> list[str]:
    """Recursively collect candidate .glb download URLs from a Gradio SSE payload."""

    base = base_url.rstrip("/")
    found: list[str] = []

    def _add(url: str) -> None:
        if url and url not in found:
            found.append(url)

    def _walk(node: Any) -> None:
        if isinstance(node, dict):
            u = str(node.get("url") or "")
            p = str(node.get("path") or "")
            if p and ".glb" in p.lower():
                _add(f"{base}/file={p}")
                _add(f"{base}/gradio_api/file={p}")
            if u and (".glb" in u.lower() or ".glb" in p.lower()):
                if "/file=" in u:
                    tail = u.split("/file=", 1)[1]
                    _add(f"{base}/file={tail}")
                _add(u)
            for v in node.values():
                _walk(v)
        elif isinstance(node, list):
            for item in node:
                _walk(item)

    _walk(obj)
    return found


def _run_hunyuan_endpoint(
    base: str,
    endpoint: str,
    remote_path: str,
    *,
    hf_token: str = "",
    progress_cb: Callable[[str], None] | None = None,
    poll_timeout: float = 180.0,
) -> list[str]:
    auth_headers: dict[str, str] = {}
    is_local = _is_localhost_url(base)
    if hf_token.strip():
        auth_headers["Authorization"] = f"Bearer {hf_token.strip()}"
    call_res = net.fetch_json(
        f"{base}/call/{endpoint}",
        method="POST",
        headers=auth_headers,
        payload={
            "data": [
                "",
                {"path": remote_path, "meta": {"_type": "gradio.FileData"}},
                None,
                None,
                None,
                None,
                20,
                5.0,
                1234,
                256,
                True,
                8000,
                True,
            ]
        },
        timeout=30.0,
        allow_localhost_http=is_local,
    )
    event_id = str(call_res.get("event_id") or "").strip() if isinstance(call_res, dict) else ""
    if not event_id:
        raise RuntimeError(f"混元 3D 云端未返回任务 ID：{call_res}")

    sse_headers = {"User-Agent": net.USER_AGENT, "Accept": "text/event-stream"}
    sse_headers.update(auth_headers)
    req = urllib.request.Request(
        net.validate_url(f"{base}/call/{endpoint}/{event_id}", allow_localhost_http=is_local),
        headers=sse_headers,
        method="GET",
    )
    current_event = ""
    start_ts = time.monotonic()
    with net.open_url(req, timeout=poll_timeout, allow_localhost_http=is_local) as resp:
        for raw_line in resp:
            if time.monotonic() - start_ts > poll_timeout:
                raise RuntimeError("免费云端生成超时，请稍后重试。")
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            if line.startswith("event:"):
                current_event = line[6:].strip()
                if current_event == "heartbeat" and progress_cb:
                    elapsed = int(time.monotonic() - start_ts)
                    label = "贴图与 3D 网格" if endpoint == "generation_all" else "3D 网格"
                    progress_cb(f"免费云端 GPU 正在生成 {label}…（已用时 {elapsed}s）")
            elif line.startswith("data:"):
                payload_str = line[5:].strip()
                if current_event == "error":
                    raise RuntimeError(f"endpoint_error:{payload_str[:160]}")
                if current_event == "complete":
                    outputs = json.loads(payload_str)
                    candidates = _extract_glb_candidates(outputs, base)
                    if candidates:
                        return candidates
                    raise RuntimeError("endpoint_empty")
    raise RuntimeError("endpoint_empty")


def generate_free_hunyuan3d_glb(
    image_path: Path,
    out_glb_path: Path,
    *,
    hf_token: str = "",
    progress_cb: Callable[[str], None] | None = None,
    space_url: str = HUNYUAN3D_SPACE_URL,
    poll_timeout: float = 240.0,
) -> Path:
    """Turn a single image into a 3D ``.glb`` via public Tencent Hunyuan3D-2 Space."""

    is_local = _is_localhost_url(space_url)
    base = net.validate_url(space_url, allow_localhost_http=is_local).rstrip("/")
    if progress_cb:
        progress_cb("正在压缩并上传照片到免费云端（腾讯混元 3D）…")
    remote_path = _gradio_upload(base, image_path, hf_token=hf_token)

    candidates: list[str] = []
    last_err = ""
    for idx, ep in enumerate(("shape_generation", "generation_all")):
        try:
            if progress_cb:
                if idx == 0:
                    progress_cb("已提交单图转3D 任务，正在等待免费云端 GPU（约 20~40 秒）…")
                else:
                    progress_cb("正在切换备用云端通道重试…")
            candidates = _run_hunyuan_endpoint(
                base,
                ep,
                remote_path,
                hf_token=hf_token,
                progress_cb=progress_cb,
                poll_timeout=poll_timeout,
            )
            if candidates:
                break
        except Exception as exc:
            last_err = str(exc)
            log.info("Hunyuan3D %s fallback: %s", ep, last_err)
            continue

    if not candidates:
        if "endpoint_error:null" in last_err:
            raise RuntimeError(
                "免费公共 GPU（HuggingFace ZeroGPU）当前 IP 的匿名免费额度已用完（约几小时后自动恢复）。\n\n"
                "• 立刻可用方案 1：选择「🎨 本地 AI 二次元重绘 + 2.5D 立体」（100% 本机离线，永不限流）；\n"
                "• 立刻可用方案 2：在「设置 → ☁️ AI 3D 接口」填入免费 HuggingFace Token（hf_...，额度提升 5 倍）或 Tripo3D Key。"
            )
        raise RuntimeError(
            f"免费云端当前繁忙或排队已满（{last_err[:120]}），请稍后重试或改用本地 AI 二次元 2.5D 模式。"
        )

    if progress_cb:
        progress_cb("生成完成！正在自动下载并校验 3D 模型…")
    dl_err = ""
    for url in candidates:
        try:
            net.download_file(
                url,
                out_glb_path,
                timeout=90.0,
                max_bytes=120 * 1024 * 1024,
                expected_magic=b"glTF",
            )
            if out_glb_path.is_file() and out_glb_path.stat().st_size > 128:
                return out_glb_path
        except Exception as exc:
            dl_err = str(exc)
            continue
    raise RuntimeError(f"下载生成的 3D 模型失败：{dl_err}")


def generate_tripo3d_glb(
    image_path: Path,
    out_glb_path: Path,
    *,
    api_key: str,
    progress_cb: Callable[[str], None] | None = None,
    poll_timeout: float = 180.0,
) -> Path:
    """Turn a single image into a real textured 3D ``.glb`` mesh via Tripo3D API."""

    key = api_key.strip()
    if not key:
        raise ValueError("请先在「设置 → ☁️ AI 3D 接口」中填写 Tripo3D API Key。")

    if progress_cb:
        progress_cb("正在上传图片到 Tripo3D 云端…")
    upload_res = _multipart_upload(f"{TRIPO_BASE_URL}/upload", image_path, api_key=key)
    image_token = (upload_res.get("data") or {}).get("image_token", "")
    if not image_token:
        raise RuntimeError(f"Tripo3D 未返回 image_token：{upload_res}")

    ext = Path(net.safe_upload_filename(image_path)).suffix.lstrip(".")
    if ext == "jpeg":
        ext = "jpg"
    if progress_cb:
        progress_cb("正在提交单图转3D 模型任务…")
    task_res = net.fetch_json(
        f"{TRIPO_BASE_URL}/task",
        method="POST",
        headers={"Authorization": f"Bearer {key}"},
        payload={
            "type": "image_to_model",
            "file": {"type": ext, "file_token": image_token},
        },
    )
    task_id = (task_res.get("data") or {}).get("task_id", "") if isinstance(task_res, dict) else ""
    if not task_id:
        raise RuntimeError(f"Tripo3D 创建任务失败：{task_res}")

    deadline = time.monotonic() + poll_timeout
    model_url = ""
    consecutive_errors = 0
    while time.monotonic() < deadline:
        try:
            status_res = net.fetch_json(
                f"{TRIPO_BASE_URL}/task/{task_id}",
                headers={"Authorization": f"Bearer {key}"},
            )
            consecutive_errors = 0
        except Exception as exc:
            consecutive_errors += 1
            if consecutive_errors >= 3:
                raise RuntimeError(f"Tripo3D 轮询连续失败：{exc}") from exc
            log.debug("Tripo3D 轮询抖动重试 (%d/3): %s", consecutive_errors, exc)
            time.sleep(2.0 * consecutive_errors)
            continue

        data = (status_res.get("data") or {}) if isinstance(status_res, dict) else {}
        status = str(data.get("status", "")).lower()
        prog = int(data.get("progress", 0) or 0)
        if progress_cb:
            progress_cb(f"Tripo3D 正在生成 3D 网格与贴图… {prog}%")
        if status == "success":
            output = data.get("output") or {}
            model_url = output.get("model") or output.get("pbr_model") or output.get("base_model") or ""
            break
        if status in {"failed", "cancelled", "unknown"}:
            raise RuntimeError(f"Tripo3D 生成失败：{data}")
        time.sleep(2.5)

    if not model_url:
        raise RuntimeError("Tripo3D 生成超时或未返回模型下载链接。")

    # Stage 2: Automatically run Tripo3D auto-rigging so the 3D character gets a real movable skeleton
    try:
        if progress_cb:
            progress_cb("正在为 Tripo3D 模型自动绑定 3D 骨骼（Auto-Rig）…")
        rig_res = net.fetch_json(
            f"{TRIPO_BASE_URL}/task",
            method="POST",
            headers={"Authorization": f"Bearer {key}"},
            payload={
                "type": "animate_rig",
                "original_model_task_id": task_id,
                "out_format": "glb",
            },
            timeout=30.0,
        )
        rig_task_id = (rig_res.get("data") or {}).get("task_id", "") if isinstance(rig_res, dict) else ""
        if rig_task_id:
            rig_deadline = time.monotonic() + min(90.0, poll_timeout)
            while time.monotonic() < rig_deadline:
                st = net.fetch_json(
                    f"{TRIPO_BASE_URL}/task/{rig_task_id}",
                    headers={"Authorization": f"Bearer {key}"},
                )
                rdata = (st.get("data") or {}) if isinstance(st, dict) else {}
                rstatus = str(rdata.get("status", "")).lower()
                rprog = int(rdata.get("progress", 0) or 0)
                if progress_cb:
                    progress_cb(f"Tripo3D 正在绑定全身骨骼权重… {rprog}%")
                if rstatus == "success":
                    rout = rdata.get("output") or {}
                    rigged_url = rout.get("model") or rout.get("pbr_model") or ""
                    if rigged_url:
                        model_url = rigged_url
                    break
                if rstatus in {"failed", "cancelled", "unknown"}:
                    break
                time.sleep(2.5)
    except Exception as exc:
        log.debug("Tripo3D 自动绑骨跳过，使用原 3D 网格：%s", exc)

    if progress_cb:
        progress_cb("正在下载并校验生成的 3D .glb 模型…")
    return net.download_file(
        model_url,
        out_glb_path,
        timeout=120.0,
        max_bytes=120 * 1024 * 1024,
        expected_magic=b"glTF",
    )


def generate_cloud_anime_redraw(
    source_image: Path,
    out_png_path: Path,
    *,
    api_key: str,
    api_base: str = DEFAULT_IMAGE_API_BASE,
    model: str = DEFAULT_IMAGE_MODEL,
    prompt_hint: str = "",
    progress_cb: Callable[[str], None] | None = None,
) -> Path:
    """Recreate an uploaded photo as a crisp full-body 3D-anime chibi figure via Cloud Image API."""

    key = api_key.strip()
    if not key:
        raise ValueError("请先在「设置 → ☁️ AI 3D 接口」中填写生图 API Key（如硅基流动 SiliconFlow）。")

    base = (api_base.strip() or DEFAULT_IMAGE_API_BASE).rstrip("/")
    endpoint = base if base.endswith("/images/generations") else f"{base}/images/generations"
    endpoint = net.validate_url(endpoint, allow_localhost_http=True)

    if progress_cb:
        progress_cb("正在压缩并上传图片到云端生图接口…")
    data_uri = _encode_image_data_uri(source_image)

    prompt = (
        "Full-body standing 3D toon-shaded anime figurine character based directly on the reference person: "
        "faithfully preserve the exact hairstyle, hair color, eye color, facial features, expression, and top outfit; "
        "if the reference is half-body, naturally extend into a complete full body from head to shoes with matching skirt or pants, socks, and casual sneakers; "
        "relaxed natural forward-facing contrapposto standing pose, hands relaxed at sides, entire body fully visible with generous margins; "
        "high-end VRoid / Blender 3D anime cel-shaded rendering, crisp clean silhouette, studio lighting, "
        "100% pure solid flat white background (#FFFFFF), no floor shadow, no text, no watermark"
    )
    if prompt_hint.strip():
        prompt = f"{prompt}, {prompt_hint.strip()}"

    payload: dict[str, Any] = {
        "model": model.strip() or DEFAULT_IMAGE_MODEL,
        "prompt": prompt,
        "image_size": "768x1024",
        "batch_size": 1,
        "image": data_uri,
    }
    if progress_cb:
        progress_cb("云端大模型正在重绘二次元全身立绘…")
    res = net.fetch_json(
        endpoint,
        method="POST",
        headers={"Authorization": f"Bearer {key}"},
        payload=payload,
        timeout=90.0,
        allow_localhost_http=True,
    )
    images = (res.get("images") or res.get("data") or []) if isinstance(res, dict) else []
    if not images:
        raise RuntimeError(f"云端生图未返回图片：{res}")
    first = images[0]
    out_png_path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(first, dict) and first.get("url"):
        if progress_cb:
            progress_cb("正在下载生成的二次元立绘…")
        net.download_file(
            str(first["url"]),
            out_png_path,
            timeout=60.0,
            max_bytes=25 * 1024 * 1024,
            allow_localhost_http=True,
        )
    elif isinstance(first, dict) and first.get("b64_json"):
        out_png_path.write_bytes(base64.b64decode(first["b64_json"]))
    else:
        raise RuntimeError(f"无法解析云端生图响应：{first}")
    return out_png_path


def package_glb_character(
    glb_source: Path | str,
    characters_dir: Path | str,
    *,
    name: str,
    slug: str,
    subtitle: str = "3D GLB 模型",
    scale: float = 0.68,
    accent: str = "#6D5DF6",
    preview_source: Path | None = None,
    category: str = "human",
) -> Path:
    """Package any .glb 3D model (from Tripo3D / Hunyuan3D / Meshy) as a Deskling character."""

    src = Path(glb_source)
    dest = Path(characters_dir) / slug
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dest / "model.glb")

    if preview_source is not None and preview_source.is_file():
        try:
            from PIL import Image

            with Image.open(preview_source) as raw_im:
                im = raw_im.convert("RGBA")
                im.thumbnail((720, 1080), Image.Resampling.LANCZOS)
                canvas = Image.new("RGBA", (720, 1080), (0, 0, 0, 0))
                canvas.paste(im, ((720 - im.width) // 2, (1080 - im.height) // 2), im)
                canvas.save(dest / "body.png", "PNG")
                side = min(im.width, im.height)
                crop = im.crop(((im.width - side) // 2, 0, (im.width + side) // 2, side))
                crop.resize((256, 256), Image.Resampling.LANCZOS).save(dest / "avatar.png", "PNG")
        except Exception:
            make_vrm_placeholder_png(dest / "body.png", accent=accent, label=name[:2] or "3D")
            make_vrm_placeholder_png(dest / "avatar.png", accent=accent, label=name[:2] or "3D")
    else:
        make_vrm_placeholder_png(dest / "body.png", accent=accent, label=name[:2] or "3D")
        make_vrm_placeholder_png(dest / "avatar.png", accent=accent, label=name[:2] or "3D")

    config = {
        "name": name,
        "subtitle": subtitle,
        "accent": accent,
        "scale": scale,
        "order": 10.0,
        "temper": 1.0,
        "render_mode": "glb3d",
        "category": "animal" if str(category).strip().lower() in {"animal", "pet"} else "human",
        "canvas": [360, 540],
        "head_rect": [0.18, 0.05, 0.64, 0.34],
        "body_rect": [0.16, 0.38, 0.68, 0.60],
        "mouth": [0.5, 0.25],
        "avatar": "avatar.png",
        "layers": {"body": "body.png", "walk": "body.png", "dangle": "body.png"},
        "expressions": {"normal": "body.png"},
    }
    (dest / "config.json").write_text(
        json.dumps(config, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return dest
