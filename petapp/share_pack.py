"""Safe, data-only ``.deskling`` character share-pack exporter and importer.

Security guarantees (eliminating workshop code-plugin malware risks):
- Pure data archive (ZIP with ``.deskling`` extension) containing ONLY allowlisted
  asset extensions (``.json``, ``.png``, ``.jpg``, ``.jpeg``, ``.webp``, ``.vrm``,
  ``.glb``, ``.vrma``, ``.wav``).  Any executable, script, DLL, or unknown file
  is rejected outright.
- Strict path-traversal guard (rejects ``..``, drive letters, leading slashes,
  and zip-slip entries) and bounded decompression limits (anti zip-bomb).
- ``manifest.json`` stores SHA-256 checksums for every bundled asset, verified
  before installing into the user's writable ``characters/`` directory.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
import time
import zipfile
from pathlib import Path
from typing import Any

from .config import SYSTEM_CHARACTER_SLUGS, CharacterConfig, load_character

log = logging.getLogger(__name__)

PACK_FORMAT_VERSION = 1
PACK_EXT = ".deskling"

#: Strictly data-only asset extensions allowed inside a .deskling archive.
ALLOWED_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".json",
        ".png",
        ".jpg",
        ".jpeg",
        ".webp",
        ".vrm",
        ".glb",
        ".vrma",
        ".wav",
    }
)

MAX_PACK_FILES = 80
MAX_SINGLE_FILE_BYTES = 120 * 1024 * 1024
MAX_TOTAL_UNCOMPRESSED_BYTES = 180 * 1024 * 1024

_SAFE_SLUG_RE = re.compile(r"[^0-9A-Za-z_\u4e00-\u9fff-]+")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _validate_rel_member(rel: str) -> list[str] | None:
    """Validate an archive-relative path and return safe path parts, or None if unsafe."""

    cleaned = str(rel or "").replace("\\", "/").strip("/")
    if not cleaned or "\x00" in cleaned:
        return None
    if cleaned.startswith("/") or ":" in cleaned.split("/")[0]:
        return None
    parts = [p for p in cleaned.split("/") if p]
    if not parts or any(p in {".", ".."} for p in parts):
        return None
    return parts


def _unique_slug(base_slug: str, characters_dir: Path) -> str:
    cleaned = _SAFE_SLUG_RE.sub("_", str(base_slug or "").strip()).strip("_") or "shared_pet"
    cleaned = cleaned[:28]
    if cleaned in SYSTEM_CHARACTER_SLUGS:
        cleaned = f"{cleaned}_shared"
    candidate = cleaned
    idx = 2
    while (characters_dir / candidate).exists() or candidate in SYSTEM_CHARACTER_SLUGS:
        candidate = f"{cleaned}_{idx}"
        idx += 1
    return candidate


def export_character_pack(character: CharacterConfig, out_path: Path) -> Path:
    """Package ``character.folder`` into a verified, data-only ``.deskling`` archive."""

    src_dir = Path(character.folder).resolve()
    if not src_dir.is_dir():
        raise ValueError(f"角色目录不存在：{src_dir}")

    dest = Path(out_path)
    if dest.suffix.lower() != PACK_EXT:
        dest = dest.with_suffix(PACK_EXT)
    dest.parent.mkdir(parents=True, exist_ok=True)

    file_hashes: dict[str, str] = {}
    bundled_files: list[tuple[str, Path]] = []
    total_size = 0

    for fp in sorted(src_dir.rglob("*")):
        if not fp.is_file():
            continue
        if fp.name.startswith("._"):
            continue
        ext = fp.suffix.lower()
        if ext not in ALLOWED_EXTENSIONS:
            continue
        rel = fp.relative_to(src_dir).as_posix()
        if _validate_rel_member(rel) is None:
            continue
        size = fp.stat().st_size
        if size > MAX_SINGLE_FILE_BYTES:
            continue
        total_size += size
        if total_size > MAX_TOTAL_UNCOMPRESSED_BYTES or len(bundled_files) >= MAX_PACK_FILES:
            raise ValueError("角色资源体积超出分享包安全上限。")
        data = fp.read_bytes()
        file_hashes[rel] = _sha256_bytes(data)
        bundled_files.append((rel, fp))

    if "config.json" not in file_hashes:
        raise ValueError("角色缺少 config.json，无法导出分享包。")

    manifest: dict[str, Any] = {
        "format": "deskling-character-pack",
        "format_version": PACK_FORMAT_VERSION,
        "exported_at": int(time.time()),
        "slug": character.slug,
        "name": character.name,
        "subtitle": character.subtitle,
        "files": file_hashes,
    }

    tmp = dest.with_suffix(dest.suffix + ".tmp")
    try:
        with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
            for rel, fp in bundled_files:
                zf.write(fp, f"character/{rel}")
        tmp.replace(dest)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    return dest


def import_character_pack(
    pack_path: Path,
    characters_dir: Path,
) -> CharacterConfig:
    """Validate and install a data-only ``.deskling`` character share pack safely."""

    src = Path(pack_path)
    if not src.is_file():
        raise ValueError(f"找不到分享包：{src}")
    if not zipfile.is_zipfile(src):
        raise ValueError("文件不是有效的 .deskling 角色分享包。")

    characters_dir = Path(characters_dir)
    characters_dir.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(src, "r") as zf:
        infos = zf.infolist()
        if len(infos) > MAX_PACK_FILES + 4:
            raise ValueError("分享包文件数量超过安全上限，已拒绝导入。")

        try:
            manifest_raw = zf.read("manifest.json").decode("utf-8-sig")
            manifest = json.loads(manifest_raw)
        except Exception as exc:
            raise ValueError("分享包缺少有效的 manifest.json 清单。") from exc

        if not isinstance(manifest, dict) or manifest.get("format") != "deskling-character-pack":
            raise ValueError("不是有效的 Deskling 角色分享包格式。")

        expected_hashes = manifest.get("files")
        if not isinstance(expected_hashes, dict) or "config.json" not in expected_hashes:
            raise ValueError("分享包清单不完整（缺少 config.json 摘要）。")

        preferred_slug = str(manifest.get("slug") or manifest.get("name") or src.stem)
        target_slug = _unique_slug(preferred_slug, characters_dir)
        dest_dir = characters_dir / target_slug
        staging_dir = characters_dir / f"._import_{target_slug}_{int(time.time() * 1000)}"
        staging_dir.mkdir(parents=True, exist_ok=True)

        total_bytes = 0
        extracted_rels: set[str] = set()
        try:
            for info in infos:
                if info.is_dir():
                    continue
                name = info.filename.replace("\\", "/")
                if name == "manifest.json":
                    continue
                if not name.startswith("character/"):
                    raise ValueError(f"分享包包含未授权路径：{name}")
                rel = name[len("character/") :]
                parts = _validate_rel_member(rel)
                if parts is None:
                    raise ValueError(f"检测到非法越界路径：{name}")
                ext = Path(parts[-1]).suffix.lower()
                if ext not in ALLOWED_EXTENSIONS:
                    raise ValueError(f"安全拦截：分享包不允许包含 {ext or '未知'} 类型文件（{rel}）")
                if info.file_size > MAX_SINGLE_FILE_BYTES:
                    raise ValueError(f"文件体积超限：{rel}")
                total_bytes += info.file_size
                if total_bytes > MAX_TOTAL_UNCOMPRESSED_BYTES:
                    raise ValueError("分享包解压总体积超过安全上限。")

                raw = zf.read(info)
                if len(raw) > MAX_SINGLE_FILE_BYTES:
                    raise ValueError(f"文件实际解压体积超限：{rel}")

                expected_sha = str(expected_hashes.get(rel) or "").strip().lower()
                if not expected_sha or _sha256_bytes(raw) != expected_sha:
                    raise ValueError(f"文件完整性校验失败（SHA-256 不匹配）：{rel}")

                out_file = (staging_dir / Path(*parts)).resolve()
                if not out_file.is_relative_to(staging_dir.resolve()):
                    raise ValueError(f"路径越界被拦截：{rel}")
                out_file.parent.mkdir(parents=True, exist_ok=True)
                out_file.write_bytes(raw)
                extracted_rels.add(rel)

            if "config.json" not in extracted_rels:
                raise ValueError("分享包未包含 config.json。")

            # Strip system lock flags so imported shared characters remain user-manageable
            cfg_file = staging_dir / "config.json"
            cfg_data = json.loads(cfg_file.read_text(encoding="utf-8-sig"))
            if isinstance(cfg_data, dict):
                cfg_data["system"] = False
                cfg_file.write_text(
                    json.dumps(cfg_data, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )

            staging_dir.rename(dest_dir)
            return load_character(dest_dir)
        except Exception:
            shutil.rmtree(staging_dir, ignore_errors=True)
            raise
