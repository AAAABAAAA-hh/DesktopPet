"""Character storage service: import, metadata edit, remodel, and deletion on disk."""

from __future__ import annotations

import json
import logging
import shutil
from pathlib import Path
from typing import Any, Callable, Iterable

from . import cloud_ai, packager
from .config import CharacterConfig, Settings, is_system_character, load_character

log = logging.getLogger(__name__)


def posture_to_bust(posture: Any) -> bool | None:
    """Convert a UI posture choice into ``bust_mode``."""

    if posture is None:
        return None
    if isinstance(posture, bool):
        return posture
    key = str(posture).strip().lower()
    if key in {"sit", "sitting", "desk", "sit_desk", "坐姿", "坐姿趴桌", "趴桌"}:
        return True
    if key in {"stand", "standing", "站姿", "站立"}:
        return False
    return None


def _atomic_write_json(config_file: Path, payload: dict[str, Any]) -> None:
    tmp = config_file.with_suffix(".json.tmp")
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(config_file)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


class CharacterRepository:
    """Disk-backed CRUD and modeling operations for Deskling characters."""

    def __init__(self, characters_dir: Path) -> None:
        self.characters_dir = Path(characters_dir)

    def import_character(
        self,
        path: Path | str,
        *,
        existing_characters: Iterable[CharacterConfig],
        settings: Settings,
        name: str | None = None,
        subtitle: str | None = None,
        posture: Any = None,
        title: str | None = None,
        big_head: bool | None = None,
        head_scale: float = 1.4,
        recreate_3d: bool = False,
        anime_style: str = "shinkai",
        generation_mode: str = "",
        progress_cb: Callable[[str], None] | None = None,
    ) -> CharacterConfig:
        if subtitle is None and title is not None:
            subtitle = title
        clean_name = None if name is None else str(name).strip()
        if name is not None and not clean_name:
            raise ValueError("请先给这位同学起一个名字。")
        clean_subtitle = None if subtitle is None else str(subtitle).strip()
        if subtitle is not None and not clean_subtitle:
            clean_subtitle = "自定义导入角色"
        bust_mode = posture_to_bust(posture)
        existing = list(existing_characters)
        return packager.package_character(
            Path(path),
            self.characters_dir,
            existing_slugs={c.slug for c in existing},
            existing_names={c.name for c in existing},
            order=max((c.order for c in existing), default=0.0),
            name=clean_name,
            subtitle=clean_subtitle or "自定义导入角色",
            bust_mode=bust_mode,
            posture="sit" if bust_mode else ("stand" if bust_mode is False else None),
            big_head=big_head,
            head_scale=head_scale,
            recreate_3d=recreate_3d,
            anime_style=anime_style,
            generation_mode=generation_mode,
            tripo_api_key=settings.tripo_api_key,
            hf_token=settings.hf_token,
            image_api_key=settings.image_api_key,
            image_api_base=settings.image_api_base,
            image_api_model=settings.image_api_model,
            use_blender_rig=bool(getattr(settings, "use_blender_rig", False)),
            progress_cb=progress_cb,
        )

    def update_character(
        self,
        character: CharacterConfig,
        *,
        all_characters: Iterable[CharacterConfig],
        name: str | None = None,
        subtitle: str | None = None,
        posture: Any = None,
        title: str | None = None,
    ) -> CharacterConfig:
        if subtitle is None and title is not None:
            subtitle = title
        if character.is_system:
            raise ValueError(f"「{character.name}」是系统初始角色，信息已锁定。")

        config_file = character.folder / "config.json"
        raw = json.loads(config_file.read_text(encoding="utf-8-sig"))
        if not isinstance(raw, dict):
            raise ValueError("角色配置格式不正确。")

        if name is not None:
            clean_name = str(name).strip()[:24]
            if not clean_name:
                raise ValueError("角色名称不能为空。")
            duplicate = any(
                other.slug != character.slug and other.name == clean_name
                for other in all_characters
            )
            if duplicate:
                raise ValueError(f"已经有一位叫「{clean_name}」的同学了。")
            raw["name"] = clean_name
        if subtitle is not None:
            raw["subtitle"] = str(subtitle).strip()[:60] or "自定义导入角色"
        if posture is not None:
            bust_mode = posture_to_bust(posture)
            if bust_mode is None:
                raise ValueError("未知的姿态类型。")
            raw["bust_mode"] = bust_mode
            raw["posture"] = "sit" if bust_mode else "stand"

        try:
            original = config_file.read_text(encoding="utf-8")
        except OSError:
            original = ""
        try:
            _atomic_write_json(config_file, raw)
            return load_character(character.folder)
        except Exception:
            if original:
                try:
                    config_file.write_text(original, encoding="utf-8")
                except OSError:
                    log.debug("回滚角色配置失败", exc_info=True)
            raise

    def remodel_character(
        self,
        character: CharacterConfig,
        *,
        generation_mode: str,
        settings: Settings,
        progress_cb: Callable[[str], None] | None = None,
    ) -> CharacterConfig:
        """Rebuild or switch the modeling mode of an existing custom character on disk.

        Safe to run on a background worker thread; caller reloads caches/windows
        on the UI thread afterward.
        """

        if character.is_system:
            raise ValueError(f"「{character.name}」是系统初始角色，无法修改建模方式。")

        folder = character.folder
        config_file = folder / "config.json"
        raw = json.loads(config_file.read_text(encoding="utf-8-sig"))
        if not isinstance(raw, dict):
            raise ValueError("角色配置格式不正确。")
        source_img = next(
            (folder / name for name in ("body_full.png", "body.png", "avatar.png") if (folder / name).is_file()),
            None,
        )

        mode = str(generation_mode or "").strip()
        breed_variant = ""
        semantic_label = ""
        if mode == "auto_3d":
            if source_img is None:
                raise ValueError("该角色缺少可用于智能 3D 重建的原图。")
            from . import subject_classifier

            if progress_cb:
                progress_cb("正在通过视觉 AI 识别角色主体（人物 / 各类萌宠）…")
            cls_res = subject_classifier.classify_subject(
                source_img,
                source_path=source_img,
                name=character.name,
            )
            mode = cls_res.recommended_mode
            breed_variant = cls_res.breed_variant
            semantic_label = cls_res.semantic_label
            if progress_cb:
                progress_cb(
                    f"已识别为{cls_res.label_zh}（置信度 {int(round(cls_res.confidence * 100))}%），正在构建对应 3D 模型…"
                )

        if mode == "2d":
            (folder / "model.vrm").unlink(missing_ok=True)
            (folder / "model.glb").unlink(missing_ok=True)
            (folder / "anime25d.json").unlink(missing_ok=True)
            raw["render_mode"] = "2d"
        elif mode == "anime25d":
            if source_img is None:
                raise ValueError("该角色缺少可用于立体化的原图。")
            from . import vision

            img = packager.load_photo(source_img)
            meta_25d: dict[str, Any] = {"mode": "anime25d", "style": "original"}
            face_rig = vision.detect_face_landmarks(img)
            if face_rig is not None:
                meta_25d["face_rig"] = face_rig
            (folder / "model.vrm").unlink(missing_ok=True)
            (folder / "model.glb").unlink(missing_ok=True)
            (folder / "anime25d.json").write_text(
                json.dumps(meta_25d, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            raw["render_mode"] = "2d"
        elif mode == "reconstruct_vrm":
            if source_img is None:
                raise ValueError("该角色缺少可用于 3D VRM 重建的原图。")
            from . import vrm_reconstructor

            img = packager.load_photo(source_img)
            cutout, _sticker, _method = packager._prepare_subject(img, True)
            canvas, _content = packager._place_on_canvas(cutout)
            vrm_info = vrm_reconstructor.reconstruct_humanoid_vrm(
                canvas,
                folder / "model.vrm",
                title=character.name,
                progress_cb=progress_cb,
            )
            (folder / "model.glb").unlink(missing_ok=True)
            (folder / "anime25d.json").unlink(missing_ok=True)
            raw["render_mode"] = "vrm3d"
            raw["category"] = "human"
            raw["reconstruct_info"] = vrm_info
        elif mode in {
            "reconstruct_pet3d",
            "reconstruct_dog3d",
            "reconstruct_cat3d",
            "reconstruct_fox3d",
            "reconstruct_penguin3d",
            "reconstruct_rabbit3d",
            "reconstruct_panda3d",
            "reconstruct_bear3d",
            "reconstruct_bird3d",
        }:
            if source_img is None:
                raise ValueError("该角色缺少可用于 3D 萌宠重建的原图。")
            from . import pet3d_reconstructor

            img = packager.load_photo(source_img)
            cutout, _sticker, _method = packager._prepare_subject(img, True)
            canvas, _content = packager._place_on_canvas(cutout)
            if mode != "reconstruct_pet3d" and mode.startswith("reconstruct_") and mode.endswith("3d"):
                sp_hint = mode[len("reconstruct_") : -len("3d")]
            else:
                sp_hint = pet3d_reconstructor.infer_species_hint(character.name, character.slug)
            pet_info = pet3d_reconstructor.reconstruct_quadruped_glb(
                canvas,
                folder / "model.glb",
                species_hint=sp_hint,
                breed_variant=breed_variant,
                semantic_label=semantic_label,
                use_blender_rig=bool(getattr(settings, "use_blender_rig", False)),
                progress_cb=progress_cb,
            )
            (folder / "model.vrm").unlink(missing_ok=True)
            (folder / "anime25d.json").unlink(missing_ok=True)
            raw["render_mode"] = "glb3d"
            raw["category"] = "animal"
            raw["reconstruct_info"] = pet_info
        elif mode in {"local_mesh3d", "local_anime_mesh3d"}:
            if source_img is None:
                raise ValueError("该角色缺少可用于真 3D 建模的原图。")
            from . import ai_recreate, mesh3d

            img = packager.load_photo(source_img)
            cutout, _sticker, _method = packager._prepare_subject(img, True)
            if mode == "local_anime_mesh3d":
                if progress_cb:
                    progress_cb("正在本地 AI 二次元幻化…")
                cutout = ai_recreate.stylize_anime(cutout, style="shinkai")
            canvas, _content = packager._place_on_canvas(cutout)
            geometry = packager._measure_layers(canvas)
            head_layer, body_layer = packager._slice_layers(canvas, geometry)
            head_bbox = packager._alpha_bbox(head_layer)
            avatar = packager._avatar_image(canvas, head_bbox)
            canvas.save(str(folder / "body_full.png"), "PNG")
            head_layer.save(str(folder / "head.png"), "PNG")
            body_layer.save(str(folder / "body.png"), "PNG")
            avatar.save(str(folder / "avatar.png"), "PNG")
            mesh_info = mesh3d.build_volumetric_glb_from_image(
                canvas,
                folder / "model.glb",
                progress_cb=progress_cb,
            )
            (folder / "model.vrm").unlink(missing_ok=True)
            (folder / "anime25d.json").unlink(missing_ok=True)
            raw["render_mode"] = "glb3d"
            raw["mesh3d_info"] = mesh_info
        elif mode == "local_anime25d":
            if source_img is None:
                raise ValueError("该角色缺少可用于二次元重绘的原图。")
            from . import ai_recreate, vision

            img = packager.load_photo(source_img)
            cutout, _sticker, _method = packager._prepare_subject(img, True)
            cutout = ai_recreate.stylize_anime(cutout, style="shinkai")
            canvas, _content = packager._place_on_canvas(cutout)
            geometry = packager._measure_layers(canvas)
            head_layer, body_layer = packager._slice_layers(canvas, geometry)
            head_bbox = packager._alpha_bbox(head_layer)
            avatar = packager._avatar_image(canvas, head_bbox)
            canvas.save(str(folder / "body_full.png"), "PNG")
            head_layer.save(str(folder / "head.png"), "PNG")
            body_layer.save(str(folder / "body.png"), "PNG")
            avatar.save(str(folder / "avatar.png"), "PNG")
            (folder / "model.vrm").unlink(missing_ok=True)
            (folder / "model.glb").unlink(missing_ok=True)
            local_meta: dict[str, Any] = {"mode": "anime25d", "style": "shinkai"}
            face_rig = vision.detect_face_landmarks(canvas)
            if face_rig is not None:
                local_meta["face_rig"] = face_rig
            (folder / "anime25d.json").write_text(
                json.dumps(local_meta, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            raw["render_mode"] = "2d"
        elif mode == "free_hunyuan3d":
            if source_img is None:
                raise ValueError("该角色缺少可用于建模的原图。")
            tmp_glb = folder / "._remodel_hunyuan.glb"
            try:
                cloud_ai.generate_free_hunyuan3d_glb(
                    source_img,
                    tmp_glb,
                    hf_token=settings.hf_token,
                    progress_cb=progress_cb,
                )
                tmp_glb.replace(folder / "model.glb")
            finally:
                tmp_glb.unlink(missing_ok=True)
            (folder / "model.vrm").unlink(missing_ok=True)
            (folder / "anime25d.json").unlink(missing_ok=True)
            raw["render_mode"] = "glb3d"
        elif mode == "tripo3d":
            if source_img is None:
                raise ValueError("该角色缺少可用于建模的原图。")
            tmp_glb = folder / "._remodel_tripo.glb"
            try:
                cloud_ai.generate_tripo3d_glb(
                    source_img,
                    tmp_glb,
                    api_key=settings.tripo_api_key,
                    progress_cb=progress_cb,
                )
                tmp_glb.replace(folder / "model.glb")
            finally:
                tmp_glb.unlink(missing_ok=True)
            (folder / "model.vrm").unlink(missing_ok=True)
            (folder / "anime25d.json").unlink(missing_ok=True)
            raw["render_mode"] = "glb3d"
        elif mode == "cloud_anime":
            if source_img is None:
                raise ValueError("该角色缺少可用于重绘的原图。")
            tmp_png = folder / "._remodel_redraw.png"
            try:
                cloud_ai.generate_cloud_anime_redraw(
                    source_img,
                    tmp_png,
                    api_key=settings.image_api_key,
                    api_base=settings.image_api_base,
                    model=settings.image_api_model,
                    prompt_hint=character.subtitle,
                    progress_cb=progress_cb,
                )
                img = packager.load_photo(tmp_png)
                cutout, _sticker, _method = packager._prepare_subject(img, True)
                canvas, _content = packager._place_on_canvas(cutout)
                geometry = packager._measure_layers(canvas)
                head_layer, body_layer = packager._slice_layers(canvas, geometry)
                head_bbox = packager._alpha_bbox(head_layer)
                avatar = packager._avatar_image(canvas, head_bbox)
                canvas.save(str(folder / "body_full.png"), "PNG")
                head_layer.save(str(folder / "head.png"), "PNG")
                body_layer.save(str(folder / "body.png"), "PNG")
                avatar.save(str(folder / "avatar.png"), "PNG")
            finally:
                tmp_png.unlink(missing_ok=True)
            (folder / "model.vrm").unlink(missing_ok=True)
            (folder / "model.glb").unlink(missing_ok=True)
            (folder / "anime25d.json").write_text(
                json.dumps({"mode": "anime25d", "style": "3d_anime"}, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            raw["render_mode"] = "2d"
            raw["bust_mode"] = False
            raw["posture"] = "stand"
        else:
            raise ValueError(f"不支持的建模方式：{mode}")

        _atomic_write_json(config_file, raw)
        return load_character(folder)

    def delete_character_folder(self, character: CharacterConfig) -> None:
        if is_system_character(character):
            raise ValueError(f"「{character.name}」是系统初始角色，不能删除。")
        root = self.characters_dir.resolve()
        try:
            folder = character.folder.resolve()
        except OSError:
            folder = character.folder
        if folder.parent != root:
            raise ValueError("只能删除角色目录内的自定义角色。")
        try:
            shutil.rmtree(folder)
        except FileNotFoundError:
            pass
