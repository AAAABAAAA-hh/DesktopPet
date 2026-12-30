"""Live2D Cubism 3/4/5 (``.model3.json``) discovery, safe packaging, and runtime management.

Supports:
* Auto-discovering ``.model3.json`` models inside ``<character>/live2d/`` or ``<character>/``.
* Validating and strictly sanitizing all relative asset paths (``.moc3``, textures,
  ``.physics3.json``, ``.pose3.json``, ``.exp3.json``, ``.motion3.json``) to prevent
  path traversal or symlink escapes.
* Packaging either a local ``.model3.json`` (copying its sibling assets safely) or a
  ``.zip`` archive containing a Live2D model bundle with zip-slip & size-bomb guards.
* Discovering or safely downloading the official Live2D Cubism Core JS runtime
  (``live2dcubismcore.min.js``) into the cross-version user directory
  ``%APPDATA%\\Deskling\\live2d\\`` so strict local CSP stays intact.
"""

from __future__ import annotations

import json
import logging
import shutil
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Callable

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QFont, QImage, QLinearGradient, QPainter, QPainterPath

from . import net, paths

log = logging.getLogger(__name__)

CUBISM_CORE_FILENAME = "live2dcubismcore.min.js"
CUBISM_CORE_OFFICIAL_URL = (
    "https://cubism.live2d.com/sdk-web/cubismcore/live2dcubismcore.min.js"
)

#: Strict allowlist of file extensions copied/extracted for Live2D bundles.
LIVE2D_ALLOWED_EXTS: frozenset[str] = frozenset(
    {
        ".json",
        ".moc3",
        ".png",
        ".jpg",
        ".jpeg",
        ".webp",
        ".wav",
        ".mp3",
        ".ogg",
    }
)

MAX_LIVE2D_ZIP_FILES = 300
MAX_LIVE2D_ZIP_BYTES = 120 * 1024 * 1024  # 120 MB uncompressed ceiling


def find_cubism_core() -> Path | None:
    """Locate ``live2dcubismcore.min.js`` in bundled vendor or shared user runtime dirs."""

    for folder in (paths.BUNDLED_LIVE2D_DIR, paths.LIVE2D_RUNTIME_DIR):
        cand = folder / CUBISM_CORE_FILENAME
        try:
            if cand.is_file() and cand.stat().st_size >= 16_000:
                return cand
        except OSError:
            continue
    return None


def cubism_core_installed() -> bool:
    return find_cubism_core() is not None


def download_cubism_core(
    dest_dir: Path | None = None,
    progress_cb: Callable[[str], None] | None = None,
) -> Path:
    """Download the official Live2D Cubism Core Web SDK JS runtime safely."""

    target_dir = Path(dest_dir) if dest_dir is not None else paths.ensure_live2d_runtime_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    dest = target_dir / CUBISM_CORE_FILENAME
    if progress_cb:
        progress_cb("正在从 Live2D 官方源拉取 Cubism Core 运行时…")
    tmp = dest.with_suffix(".js.download")
    try:
        net.download_file(
            CUBISM_CORE_OFFICIAL_URL,
            tmp,
            timeout=30.0,
            max_bytes=6 * 1024 * 1024,
        )
        head = tmp.read_bytes()[:4096]
        if b"Live2DCubismCore" not in head and b"Live2DCubismCore" not in tmp.read_bytes():
            raise ValueError("下载的文件不是有效的 Live2D Cubism Core 运行时")
        tmp.replace(dest)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    if progress_cb:
        progress_cb("✅ Live2D Cubism Core 运行时已就绪")
    return dest


def _safe_rel_path(root: Path, rel: Any) -> Path | None:
    """Resolve ``root / rel`` while enforcing strict containment inside ``root``."""

    if not isinstance(rel, str):
        return None
    cleaned = rel.strip().replace("\\", "/")
    if not cleaned or "\x00" in cleaned or cleaned.startswith("/") or Path(cleaned).is_absolute():
        return None
    try:
        base = root.resolve()
        candidate = (base / cleaned).resolve()
    except OSError:
        return None
    if not candidate.is_relative_to(base):
        log.warning("拦截越界 Live2D 资源路径：%s", rel)
        return None
    return candidate


def _is_valid_model3_json(path: Path) -> bool:
    if not path.is_file() or not path.name.lower().endswith(".model3.json"):
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return False
    if not isinstance(data, dict):
        return False
    refs = data.get("FileReferences")
    if not isinstance(refs, dict):
        return False
    moc = refs.get("Moc")
    textures = refs.get("Textures")
    return isinstance(moc, str) and bool(moc.strip()) and isinstance(textures, list) and len(textures) > 0


def discover_live2d_model(character_dir: Path) -> Path | None:
    """Find the primary ``.model3.json`` inside a character directory, if any."""

    folder = Path(character_dir)
    if not folder.is_dir():
        return None

    # 1. Explicit config.json declaration takes precedence if valid and safe
    cfg_path = folder / "config.json"
    if cfg_path.is_file():
        try:
            raw = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
            l2d = raw.get("live2d") if isinstance(raw, dict) else None
            if isinstance(l2d, dict) and isinstance(l2d.get("model"), str):
                cand = _safe_rel_path(folder, l2d["model"])
                if cand is not None and _is_valid_model3_json(cand):
                    return cand
        except Exception:
            pass

    # 2. Conventional live2d/ subdirectory (recursive depth up to 2)
    l2d_dir = folder / "live2d"
    if l2d_dir.is_dir():
        for cand in sorted(l2d_dir.rglob("*.model3.json")):
            if _is_valid_model3_json(cand):
                return cand

    # 3. Direct root *.model3.json
    for cand in sorted(folder.glob("*.model3.json")):
        if _is_valid_model3_json(cand):
            return cand

    return None


def parse_live2d_manifest(model3_path: Path) -> dict[str, Any]:
    """Parse ``.model3.json`` and collect all validated local asset paths."""

    model3 = Path(model3_path).resolve()
    root = model3.parent
    raw = json.loads(model3.read_text(encoding="utf-8-sig"))
    if not isinstance(raw, dict):
        raise ValueError("Live2D .model3.json 顶层必须是对象")
    refs = raw.get("FileReferences")
    if not isinstance(refs, dict):
        raise ValueError("Live2D .model3.json 缺少 FileReferences 字段")

    moc = _safe_rel_path(root, refs.get("Moc"))
    if moc is None or not moc.is_file():
        raise ValueError("Live2D 模型缺少有效的 .moc3 主体文件")

    textures: list[Path] = []
    for tex_rel in refs.get("Textures") or []:
        tex = _safe_rel_path(root, tex_rel)
        if tex is not None and tex.is_file():
            textures.append(tex)
    if not textures:
        raise ValueError("Live2D 模型缺少有效的贴图文件 (Textures)")

    physics = _safe_rel_path(root, refs.get("Physics"))
    if physics is not None and not physics.is_file():
        physics = None

    pose = _safe_rel_path(root, refs.get("Pose"))
    if pose is not None and not pose.is_file():
        pose = None

    expressions: dict[str, Path] = {}
    raw_exps = refs.get("Expressions")
    if isinstance(raw_exps, list):
        for entry in raw_exps:
            if not isinstance(entry, dict):
                continue
            exp_name = str(entry.get("Name") or "").strip()
            exp_path = _safe_rel_path(root, entry.get("File"))
            if exp_name and exp_path is not None and exp_path.is_file():
                expressions[exp_name] = exp_path

    motions: dict[str, list[Path]] = {}
    raw_motions = refs.get("Motions")
    if isinstance(raw_motions, dict):
        for group_name, entries in raw_motions.items():
            if not isinstance(group_name, str) or not isinstance(entries, list):
                continue
            valid: list[Path] = []
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                mp = _safe_rel_path(root, entry.get("File"))
                if mp is not None and mp.is_file():
                    valid.append(mp)
            if valid:
                motions[group_name] = valid

    groups: dict[str, list[str]] = {}
    raw_groups = raw.get("Groups")
    if isinstance(raw_groups, list):
        for g in raw_groups:
            if not isinstance(g, dict):
                continue
            gname = str(g.get("Name") or "").strip()
            gids = g.get("Ids")
            if gname and isinstance(gids, list):
                groups[gname] = [str(x) for x in gids if isinstance(x, str)]

    hit_areas: list[dict[str, str]] = []
    raw_hits = raw.get("HitAreas")
    if isinstance(raw_hits, list):
        for h in raw_hits:
            if isinstance(h, dict) and h.get("Id") and h.get("Name"):
                hit_areas.append({"id": str(h["Id"]), "name": str(h["Name"])})

    return {
        "model3": model3,
        "root_dir": root,
        "moc": moc,
        "textures": textures,
        "physics": physics,
        "pose": pose,
        "expressions": expressions,
        "motions": motions,
        "groups": groups,
        "hit_areas": hit_areas,
    }


def is_live2d_source(path: Path) -> bool:
    """True when ``path`` is a ``.model3.json`` file or a ``.zip`` containing one."""

    p = Path(path)
    lower = p.name.lower()
    if lower.endswith(".model3.json"):
        return p.is_file()
    if p.suffix.lower() == ".zip" and p.is_file():
        try:
            with zipfile.ZipFile(p, "r") as zf:
                return any(
                    not info.is_dir() and info.filename.lower().endswith(".model3.json")
                    for info in zf.infolist()
                )
        except (zipfile.BadZipFile, OSError):
            return False
    return False


def _render_live2d_fallback_images(
    dest_folder: Path,
    *,
    name: str,
    accent: str,
    preview_candidates: list[Path],
) -> None:
    """Create crisp ``body.png`` and ``avatar.png`` for settings cards and 2D fallback."""

    chosen: QImage | None = None
    for cand in preview_candidates:
        if not cand.is_file():
            continue
        img = QImage(str(cand))
        if not img.isNull() and img.width() >= 32 and img.height() >= 32:
            chosen = img.convertToFormat(QImage.Format.Format_RGBA8888)
            break

    body_path = dest_folder / "body.png"
    avatar_path = dest_folder / "avatar.png"

    if chosen is not None:
        # Fit into 512x768 transparent portrait canvas
        canvas = QImage(512, 768, QImage.Format.Format_RGBA8888)
        canvas.fill(QColor(0, 0, 0, 0))
        scaled = chosen.scaled(
            440,
            680,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        p = QPainter(canvas)
        p.drawImage((512 - scaled.width()) // 2, (768 - scaled.height()) // 2, scaled)
        p.end()
        canvas.save(str(body_path), "PNG")

        # 256x256 avatar
        av = QImage(256, 256, QImage.Format.Format_RGBA8888)
        av.fill(QColor(0, 0, 0, 0))
        av_s = chosen.scaled(
            236,
            236,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        p2 = QPainter(av)
        p2.drawImage((256 - av_s.width()) // 2, (256 - av_s.height()) // 2, av_s)
        p2.end()
        av.save(str(avatar_path), "PNG")
        return

    # Stylized clean Live2D badge fallback
    for out_path, size in ((body_path, (480, 720)), (avatar_path, (256, 256))):
        img = QImage(size[0], size[1], QImage.Format.Format_RGBA8888)
        img.fill(QColor(0, 0, 0, 0))
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        grad = QLinearGradient(0, 0, size[0], size[1])
        c1 = QColor(accent)
        if not c1.isValid():
            c1 = QColor("#7B68EE")
        grad.setColorAt(0.0, c1.lighter(120))
        grad.setColorAt(1.0, c1.darker(115))
        path = QPainterPath()
        m = size[0] * 0.1
        path.addRoundedRect(m, m, size[0] - 2 * m, size[1] - 2 * m, 36, 36)
        p.fillPath(path, grad)
        p.setPen(QColor(255, 255, 255))
        p.setFont(QFont("Microsoft YaHei UI", max(14, size[0] // 10), QFont.Weight.Bold))
        p.drawText(img.rect(), Qt.AlignmentFlag.AlignCenter, f"Live2D\n{name[:6]}")
        p.end()
        img.save(str(out_path), "PNG")


def _extract_safe_live2d_zip(zip_path: Path, dest_dir: Path) -> Path:
    """Safely extract allowed Live2D bundle files from ``zip_path`` and return ``.model3.json``."""

    total_bytes = 0
    file_count = 0
    dest_resolved = dest_dir.resolve()
    dest_resolved.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            file_count += 1
            if file_count > MAX_LIVE2D_ZIP_FILES:
                raise ValueError(f"Live2D 压缩包文件数超过上限 ({MAX_LIVE2D_ZIP_FILES})")
            norm = info.filename.replace("\\", "/").lstrip("/")
            if not norm or "\x00" in norm or norm.startswith("__MACOSX/"):
                continue
            parts = [seg for seg in norm.split("/") if seg]
            if any(seg in {".", ".."} for seg in parts):
                raise ValueError(f"Live2D 压缩包包含危险路径：{info.filename}")
            ext = Path(parts[-1]).suffix.lower()
            if ext not in LIVE2D_ALLOWED_EXTS:
                continue
            total_bytes += max(0, int(info.file_size))
            if total_bytes > MAX_LIVE2D_ZIP_BYTES:
                raise ValueError("Live2D 压缩包解压体积超过安全上限 (120 MB)")
            target = dest_resolved.joinpath(*parts).resolve()
            if not target.is_relative_to(dest_resolved):
                raise ValueError(f"Live2D 压缩包路径越界：{info.filename}")
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src_fh, target.open("wb") as dst_fh:
                shutil.copyfileobj(src_fh, dst_fh, length=65536)

    found = sorted(dest_resolved.rglob("*.model3.json"))
    for cand in found:
        if _is_valid_model3_json(cand):
            return cand
    raise ValueError("压缩包内未找到有效的 Live2D .model3.json 模型文件")


def _collect_bundle_files(manifest: dict[str, Any]) -> list[Path]:
    """Return every local file referenced by a parsed Live2D manifest."""

    files: list[Path] = [manifest["model3"], manifest["moc"]]
    files.extend(manifest["textures"])
    if manifest["physics"] is not None:
        files.append(manifest["physics"])
    if manifest["pose"] is not None:
        files.append(manifest["pose"])
    files.extend(manifest["expressions"].values())
    for group_paths in manifest["motions"].values():
        files.extend(group_paths)

    # Also include optional sibling display-info (.cdi3.json) or user-data (.userdata3.json)
    root: Path = manifest["root_dir"]
    for extra_pat in ("*.cdi3.json", "*.userdata3.json"):
        for cand in root.glob(extra_pat):
            if cand.is_file():
                files.append(cand.resolve())
    # Deduplicate while preserving order
    seen: set[Path] = set()
    unique: list[Path] = []
    for f in files:
        if f not in seen:
            seen.add(f)
            unique.append(f)
    return unique


def package_live2d_character(
    source: Path | str,
    characters_dir: Path | str,
    *,
    name: str,
    slug: str,
    subtitle: str = "Live2D 动态立绘角色",
    scale: float = 0.82,
    accent: str = "#7B68EE",
    bust_mode: bool = False,
) -> Path:
    """Import a Live2D ``.model3.json`` folder or ``.zip`` bundle into ``characters/<slug>``."""

    src = Path(source)
    if not src.is_file():
        raise ValueError(f"找不到 Live2D 模型文件：{src}")

    dest_root = Path(characters_dir) / slug
    tmp_dir = Path(characters_dir) / f"._{slug}_live2d_staging"
    shutil.rmtree(tmp_dir, ignore_errors=True)
    tmp_dir.mkdir(parents=True, exist_ok=True)
    extract_tmp: tempfile.TemporaryDirectory[str] | None = None

    try:
        if src.suffix.lower() == ".zip":
            extract_tmp = tempfile.TemporaryDirectory(prefix="deskling_l2d_zip_")
            model3_src = _extract_safe_live2d_zip(src, Path(extract_tmp.name))
        else:
            model3_src = src.resolve()

        manifest = parse_live2d_manifest(model3_src)
        src_root: Path = manifest["root_dir"]
        l2d_dest = tmp_dir / "live2d"
        l2d_dest.mkdir(parents=True, exist_ok=True)

        bundle_files = _collect_bundle_files(manifest)
        for fp in bundle_files:
            rel = fp.relative_to(src_root)
            out_fp = (l2d_dest / rel).resolve()
            if not out_fp.is_relative_to(l2d_dest.resolve()):
                raise ValueError(f"非法 Live2D 相对路径：{rel}")
            out_fp.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(fp, out_fp)

        model3_rel = (Path("live2d") / manifest["model3"].relative_to(src_root)).as_posix()

        # Look for an explicit preview/icon PNG first, then fall back to first texture
        preview_candidates: list[Path] = []
        for pname in ("icon.png", "preview.png", "avatar.png", "thumb.png", "thumbnail.png"):
            cand = src_root / pname
            if cand.is_file():
                preview_candidates.append(cand)
        preview_candidates.extend(manifest["textures"])

        _render_live2d_fallback_images(
            tmp_dir,
            name=name,
            accent=accent,
            preview_candidates=preview_candidates,
        )

        config_payload: dict[str, Any] = {
            "name": name,
            "slug": slug,
            "subtitle": (subtitle or "Live2D 动态立绘角色")[:60],
            "accent": accent,
            "scale": max(0.5, min(1.35, float(scale))),
            "category": "human",
            "render_mode": "live2d",
            "bust_mode": bool(bust_mode),
            "posture": "sit" if bust_mode else "stand",
            "canvas": [512, 768],
            "head_rect": [0.20, 0.05, 0.60, 0.34],
            "body_rect": [0.18, 0.38, 0.64, 0.58],
            "mouth": [0.50, 0.25],
            "avatar": "avatar.png",
            "layers": {
                "body": "body.png",
                "walk": "body.png",
                "dangle": "body.png",
            },
            "expressions": {"normal": "body.png"},
            "live2d": {
                "model": model3_rel,
                "expressions": sorted(manifest["expressions"].keys()),
                "motion_groups": sorted(manifest["motions"].keys()),
            },
            "lines": {
                "greet": [f"你好呀！我是 Live2D 伙伴 {name}，移动鼠标我会看着你哦～"],
                "idle": ["今天也在桌面上元气满满地陪着你呢～", "需要休息一下的时候随时叫我哦！"],
                "pat": ["嘿嘿，摸头好舒服呀～", "再多摸两下也可以哦！"],
                "feed": ["哇，好好吃！谢谢投喂～"],
            },
        }
        (tmp_dir / "config.json").write_text(
            json.dumps(config_payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

        if dest_root.exists():
            shutil.rmtree(dest_root)
        tmp_dir.replace(dest_root)
        return dest_root
    except Exception:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise
    finally:
        if extract_tmp is not None:
            extract_tmp.cleanup()
