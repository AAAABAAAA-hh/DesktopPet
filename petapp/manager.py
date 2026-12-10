"""Owns pet windows, content, menus and desktop-wide mischief."""

from __future__ import annotations

import logging
import random
import time
import weakref
from pathlib import Path
from typing import Any, Callable, Iterable, Protocol

from PyQt6.QtCore import QObject, QPoint, QRect, Qt, QTimer
from PyQt6.QtGui import QAction, QGuiApplication, QIcon
from PyQt6.QtWidgets import QApplication, QMenu

from . import win32
from .ai_chat import ChatCommand, CompanionChatService
from .assets import CharacterAssets, CommonAssets, make_character_icon
from .audio import SoundPlayer
from .catalogs import load_animation_labels
from .config import (
    MAX_PETS_LIMIT,
    SYSTEM_CHARACTER_SLUGS,
    Catalog,
    CharacterConfig,
    FoodItem,
    Settings,
    is_system_character,
)
from .dialogs.chat_dialog import PetChatDialog
from .effects import MouseThief, RageOverlay, StickyNote
from .music_meter import SystemMusicMonitor
from .paths import (
    BUNDLED_ANIMATIONS_DIR,
    CHARACTERS_DIR,
    DATA_DIR,
    ICON_FILE,
    PROFILE_BACKUP_FILE,
    PROFILE_FILE,
    SOUNDS_DIR,
    TTS_CACHE_DIR,
    USER_ANIMATIONS_DIR,
)
from .profile import CompanionProfile
from .repository import CharacterRepository, posture_to_bust
from .social import SocialCoordinator
from .ui import AboutDialog, SettingsDialog
from .watchers import ActivityWatcher
from .window import MAX_SCALE, MIN_SCALE, PetWindow

log = logging.getLogger(__name__)


class TrayProtocol(Protocol):
    """Minimal interface exposed by :class:`TrayController` to :class:`PetManager`."""

    def hide(self) -> None: ...

    def refresh_tooltip(self) -> None: ...

    def refresh_icon(self) -> None: ...


class PetManager(QObject):
    def __init__(
        self,
        app: QApplication,
        characters: Iterable[CharacterConfig],
        catalog: Catalog,
        settings: Settings,
        settings_path: Path,
        *,
        characters_dir: Path = CHARACTERS_DIR,
        items_dir: Path | None = None,
    ) -> None:
        super().__init__()
        self.app = app
        self.characters = list(characters)
        self.by_slug = {character.slug: character for character in self.characters}
        self.catalog = catalog
        self.settings = settings
        self.settings_path = Path(settings_path)
        self.characters_dir = Path(characters_dir)
        self.repository = CharacterRepository(self.characters_dir)
        self.items_dir = Path(items_dir) if items_dir else None
        self.common = CommonAssets(catalog, ICON_FILE)
        self.audio = SoundPlayer(
            SOUNDS_DIR,
            settings.sound_enabled,
            tts_cache_dir=TTS_CACHE_DIR,
            tts_enabled=settings.tts_enabled,
            tts_rate=settings.tts_rate,
            tts_voice=settings.tts_voice,
        )

        self._windows: list[PetWindow] = []
        self._active: PetWindow | None = None
        self._asset_cache: dict[str, CharacterAssets] = {}
        self._icon_cache: dict[str, QIcon] = {}
        self._settings_dialog: SettingsDialog | None = None
        self._chat_dialog: PetChatDialog | None = None
        self._tray: TrayProtocol | None = None
        self._notes: list[StickyNote] = []
        self._overlays: list[RageOverlay] = []
        self._effect_timers: list[QTimer] = []
        self._last_activity_reaction = 0.0
        self._last_music_xp = 0.0
        self._last_health_reminder = time.monotonic()
        self._closed = False
        self._rng = random.Random()

        # Cross-version unified companion progression profile (shared across installs/updates)
        self.profile_path = PROFILE_FILE
        self.profile_backup_path = PROFILE_BACKUP_FILE
        self.profile = CompanionProfile.load_synced(
            self.profile_path,
            backup_path=self.profile_backup_path,
            legacy_paths=(DATA_DIR / "profile.json",),
        )
        self.chat_service = CompanionChatService()

        self._mouse_thief = MouseThief(parent=self)
        self._watcher = ActivityWatcher(parent=self)
        self._watcher.activity_started.connect(self._on_activity)
        self._social = SocialCoordinator(rng=self._rng)
        self._social_timer = QTimer(self)
        self._social_timer.setInterval(1600)
        self._social_timer.timeout.connect(self._tick_social)
        self._music_monitor = SystemMusicMonitor(
            is_self_playing=self.audio.is_voice_playing,
            parent=self,
        )
        self._music_monitor.music_started.connect(self._on_music_started)
        self._music_sync_timer = QTimer(self)
        self._music_sync_timer.setInterval(70)
        self._music_sync_timer.timeout.connect(self._sync_music_to_windows)
        self._companion_timer = QTimer(self)
        self._companion_timer.setInterval(60_000)
        self._companion_timer.timeout.connect(self._tick_companion_minute)
        self._sync_watcher()

    # ------------------------------------------------------------------
    # public-ish properties
    # ------------------------------------------------------------------
    @property
    def windows(self) -> list[PetWindow]:
        return list(self._windows)

    @property
    def active_window(self) -> PetWindow | None:
        if self._active is not None and self._active in self._windows:
            return self._active
        return self._windows[0] if self._windows else None

    @property
    def is_any_visible(self) -> bool:
        return any(window.isVisible() for window in self._windows)

    def has_character(self, slug: str) -> bool:
        return any(window.config.slug == slug for window in self._windows)

    def window_for_slug(self, slug: str) -> PetWindow | None:
        for window in self._windows:
            if window.config.slug == slug:
                return window
        return None

    def character_icon(self, config: CharacterConfig) -> QIcon:
        if config.slug not in self._icon_cache:
            self._icon_cache[config.slug] = make_character_icon(config, 96)
        return self._icon_cache[config.slug]

    def _sync_watcher(self) -> None:
        """Pause background foreground-window polling and social timer when not needed."""

        if self._closed or not self.settings.auto_watch or not self.is_any_visible:
            self._watcher.stop()
        else:
            self._watcher.start()
        visible_count = sum(1 for w in self._windows if w.isVisible())
        if self._closed or not self.settings.social_enabled or visible_count < 2:
            self._social_timer.stop()
        elif not self._social_timer.isActive():
            self._social_timer.start()

        if self._closed or not self.settings.music_dance_enabled or visible_count < 1:
            self._music_monitor.stop()
            self._music_sync_timer.stop()
            for w in self._windows:
                w.set_music_state(False, 0.0, 0.0)
        else:
            self._music_monitor.start()
            if not self._music_sync_timer.isActive():
                self._music_sync_timer.start()

        if self._closed or visible_count < 1:
            self._companion_timer.stop()
        elif not self._companion_timer.isActive():
            self._companion_timer.start()

    def _sync_music_to_windows(self) -> None:
        if self._closed:
            return
        active, energy, beat = self._music_monitor.state
        for w in self._windows:
            if w.isVisible():
                w.set_music_state(active, energy, beat)
            else:
                w.set_music_state(False, 0.0, 0.0)

    def _on_music_started(self) -> None:
        if self._closed or not self.settings.music_dance_enabled:
            return
        target = self.active_window
        if target is None or not target.isVisible():
            return
        if target.mode in {"idle", "sit"} and target._bubble is None:
            target.say(
                target.config.pick_line("music_dance", fallback="idle"),
                priority=0,
                duration=3.2,
            )
        now = time.monotonic()
        if now - self._last_music_xp >= 180.0:
            self._last_music_xp = now
            self.record_companion_interaction(target, "dance", xp=4)

    def _tick_companion_minute(self) -> None:
        if self._closed:
            return
        changed = False
        for w in self._windows:
            if not w.isVisible():
                continue
            leveled = self.profile.add_companion_minutes(w.config.slug, 1.0)
            changed = True
            if leveled is not None:
                prog = self.profile.for_character(w.config.slug)
                w.celebrate_level_up(leveled, prog.title, prog.badge)
        if changed:
            self.save_profile()

        if self.settings.health_reminder_enabled:
            now = time.monotonic()
            interval = max(15, int(self.settings.health_reminder_minutes)) * 60.0
            if now - self._last_health_reminder >= interval:
                target = self.active_window
                if target is not None and target.isVisible() and target.trigger_health_reminder():
                    self._last_health_reminder = now
                    self.record_companion_interaction(target, "health_break", xp=4)

    def save_profile(self) -> None:
        try:
            self.profile.save(self.profile_path, backup_path=self.profile_backup_path)
        except Exception:
            log.warning("保存跨版本养成档案失败", exc_info=True)

    def record_companion_interaction(self, window: PetWindow, kind: str, *, xp: int = 0) -> None:
        if self._closed:
            return
        leveled = self.profile.record_interaction(window.config.slug, kind, xp=xp)
        self.save_profile()
        if leveled is not None:
            prog = self.profile.for_character(window.config.slug)
            window.celebrate_level_up(leveled, prog.title, prog.badge)
        self.update_tooltip()

    def export_profile(self, dest_path: Path) -> None:
        self.profile.save(Path(dest_path))

    def import_merge_profile(self, src_path: Path) -> tuple[bool, str]:
        other = CompanionProfile._read_one(Path(src_path))
        if other is None:
            return False, "文件不是有效的 Deskling 养成档案 JSON。"
        self.profile.merge_from(other)
        self.save_profile()
        self.update_tooltip()
        return True, f"已无损合并 {len(other.characters)} 位角色的养成记录并同步到跨版本档案！"

    def show_chat(self, window: PetWindow | None = None) -> None:
        if self._closed:
            return
        target = window or self.active_window
        if target is None or not target.isVisible():
            return
        if self._chat_dialog is not None:
            try:
                self._chat_dialog.close()
                self._chat_dialog.deleteLater()
            except RuntimeError:
                pass
            self._chat_dialog = None
        dlg = PetChatDialog(self, target)
        dlg.finished.connect(lambda _res=0, d=dlg: self._chat_closed(d))
        self._chat_dialog = dlg
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()
        dlg.focus_input()

    def _chat_closed(self, dlg: PetChatDialog) -> None:
        if self._chat_dialog is dlg:
            self._chat_dialog = None

    def foreground_activity_hint(self) -> str:
        """Return a concise human-readable hint of the user's current foreground activity."""

        if not self.settings.auto_watch:
            return ""
        cat = self._watcher.last_category
        if cat == "work":
            return "正在写代码、学习或办公"
        if cat == "play":
            return "正在看视频或玩游戏放松"
        return ""

    def execute_chat_command(self, window: PetWindow, cmd: ChatCommand) -> bool:
        """Execute an actionable natural-language command issued via the chat box."""

        if self._closed or cmd is None:
            return False
        kind = cmd.kind
        if kind == "pomodoro":
            window.start_pomodoro(max(1.0, min(90.0, float(cmd.value or 25.0))))
            return True
        if kind == "stop_pomodoro":
            window.stop_studying()
            return True
        if kind == "sleep":
            window.sleep_now(auto=False)
            return True
        if kind == "wake":
            window.wake_up(by_user=True)
            return True
        if kind == "action" and cmd.target:
            window.perform_action(cmd.target, 2.8)
            return True
        if kind == "remind":
            delay_ms = int(max(5.0, min(14400.0, float(cmd.value or 60.0))) * 1000)
            label = cmd.target or "时间到啦！"
            win_ref = weakref.ref(window)

            def _fire_reminder() -> None:
                w = win_ref()
                if w is None or self._closed:
                    return
                try:
                    if not w.isVisible():
                        w.show()
                    w.raise_()
                    w.perform_action("wave", 2.6)
                    w._spawn_confetti(18)
                    w._play_sfx("sparkle")
                    w.say(f"⏰ 定时提醒：{label}", priority=2, duration=6.5, voice_kind="happy")
                except RuntimeError:
                    pass

            self._schedule(delay_ms, _fire_reminder)
            return True
        if kind == "summon" and cmd.target:
            kw = cmd.target.lower()
            for char in self.characters:
                if kw in char.name.lower() or kw in char.slug.lower():
                    self.summon_character(char)
                    return True
            return False
        if kind == "feed":
            foods = list(self.catalog.foods.values())
            if not foods:
                return False
            chosen = foods[0]
            if cmd.target:
                for item in foods:
                    if cmd.target in item.name or cmd.target.lower() in item.id.lower():
                        chosen = item
                        break
            window.feed_item(chosen)
            return True
        return False

    def _tick_social(self) -> None:
        if self._closed or not self.settings.social_enabled:
            return
        pair = self._social.find_encounter_pair(self._windows)
        if pair is None:
            return
        initiator, partner = pair
        self._social.trigger_encounter(initiator, partner, self._schedule)

    # ------------------------------------------------------------------
    # startup / quit
    # ------------------------------------------------------------------
    def attach_tray(self, tray: TrayProtocol) -> None:
        self._tray = tray
        self._update_tray()

    def start(self) -> PetWindow | None:
        if self._windows:
            return self.active_window
        if not self.characters:
            log.error("没有可用角色")
            return None
        preferred = self.by_slug.get(self.settings.last_character)
        character = preferred or self.characters[0]
        return self.spawn(character)

    def quit_app(self) -> None:
        self.shutdown()
        self.app.quit()

    def shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._watcher.stop()
        self._social_timer.stop()
        self._music_monitor.stop()
        self._music_sync_timer.stop()
        self._companion_timer.stop()
        self._mouse_thief.stop()
        self._clear_mischief()
        if self._chat_dialog is not None:
            try:
                self._chat_dialog.close()
            except Exception:
                pass
            self._chat_dialog = None
        if self._settings_dialog is not None:
            try:
                self._settings_dialog.close()
            except Exception:
                pass
            self._settings_dialog = None
        for timer in self._effect_timers:
            timer.stop()
        for window in list(self._windows):
            window.dispose()
        self._windows.clear()
        self._active = None
        if self._tray is not None:
            try:
                self._tray.hide()
            except Exception:
                pass
        self.audio.shutdown()
        self.save_profile()
        self.save_settings()

    def save_settings(self) -> None:
        try:
            self.settings.save(self.settings_path)
        except Exception:
            log.warning("保存设置失败", exc_info=True)

    # ------------------------------------------------------------------
    # window lifecycle
    # ------------------------------------------------------------------
    def _assets_for(self, character: CharacterConfig) -> CharacterAssets:
        if character.slug not in self._asset_cache:
            self._asset_cache[character.slug] = CharacterAssets(character, self.catalog, self.common)
        return self._asset_cache[character.slug]

    def _connect_window(self, window: PetWindow) -> None:
        window.activated.connect(self.activate)
        window.closed.connect(self._on_window_closed)
        window.rage_requested.connect(self._on_rage)
        window.stats_changed.connect(self._on_stats_changed)

    def spawn(
        self,
        character: CharacterConfig,
        *,
        position: QPoint | None = None,
        drop_in: bool = True,
        hint: bool = False,
        keep_y: bool = False,
    ) -> PetWindow | None:
        if self._closed:
            return None
        existing = self.window_for_slug(character.slug)
        if existing is not None:
            self.activate(existing)
            existing.say(self._rng.choice(["我在这儿呢。", "别召唤了，分身乏术。", "叫我干嘛？"]), priority=0)
            return existing
        if len(self._windows) >= self.settings.max_pets:
            active = self.active_window
            if active:
                active.say(
                    f"桌面住不下啦！最多同时在线 {self.settings.max_pets} 只桌宠。",
                    priority=1,
                )
            return None

        first_ever = self.settings.first_run and not self._windows
        hint = hint or first_ever
        if position is None and self._windows:
            position = self._pick_spawn_position(character)
        assets = self._assets_for(character)
        window = PetWindow(
            self,
            character,
            self.catalog,
            assets,
            self.common,
            self.settings,
            position=position,
            hint=hint,
            drop_in=drop_in,
            scale=self.effective_scale(character),
            keep_y=keep_y,
        )
        self._connect_window(window)
        self._windows.append(window)
        self.activate(window)
        window.show()
        self.audio.sfx("summon")
        self.settings.last_character = character.slug
        self.profile.check_in_today(character.slug)
        self.save_profile()
        if first_ever:
            self.settings.first_run = False
            self.save_settings()
        self._sync_watcher()
        self._update_tray()
        return window

    def _pick_spawn_position(self, character: CharacterConfig) -> QPoint:
        screen = QGuiApplication.primaryScreen()
        active = self.active_window
        if active is not None:
            screen = QGuiApplication.screenAt(active.window_center()) or screen
        available = screen.availableGeometry() if screen else QRect(0, 0, 1200, 800)
        pet_w = round(character.canvas[0] * self.effective_scale(character)) + 52
        pet_h = round(character.canvas[1] * self.effective_scale(character)) + 129
        existing_centres = [window.window_center().x() for window in self._windows]
        fractions = (0.14, 0.34, 0.63, 0.86)
        candidates = [available.left() + int(available.width() * f) for f in fractions]
        if existing_centres:
            candidates.sort(key=lambda centre: min(abs(centre - other) for other in existing_centres), reverse=True)
        chosen = candidates[0]
        x = chosen - pet_w // 2
        x = max(available.left() - 30, min(available.right() - pet_w + 30, x))
        y = available.bottom() - pet_h - 2
        return QPoint(x, y)

    def activate(self, window: PetWindow) -> None:
        if window not in self._windows:
            return
        self._active = window
        window.raise_()
        if win32.IS_WINDOWS and window.isVisible():
            try:
                win32.place_topmost(int(window.winId()))
            except Exception:
                pass
        self._update_tray()

    def _on_window_closed(self, window: PetWindow) -> None:
        if self._closed:
            return
        if window in self._windows:
            self._windows.remove(window)
            window.deleteLater()
        if self._active is window:
            self._active = self._windows[0] if self._windows else None
        self._sync_watcher()
        self._update_tray()

    def _dismiss_window(self, window: PetWindow) -> None:
        if window not in self._windows:
            return
        self._windows.remove(window)
        if self._active is window:
            self._active = self._windows[0] if self._windows else None
        window.dispose()
        self._sync_watcher()
        self._update_tray()

    def open_characters_folder(self) -> None:
        self.open_folder(self.characters_dir)

    def switch_character(self, slug: str) -> None:
        if self._closed:
            return
        target = self.by_slug.get(slug)
        if target is None:
            return
        existing = self.window_for_slug(slug)
        if existing is not None:
            if not existing.isVisible():
                existing.show()
            self.activate(existing)
            self._sync_watcher()
            existing.say("我在这儿，别把我切来切去的。", priority=1)
            return
        active = self.active_window
        if active is None:
            self.spawn(target)
            return
        screen = QGuiApplication.screenAt(active.window_center()) or QGuiApplication.primaryScreen()
        available = screen.availableGeometry() if screen else QRect(0, 0, 1200, 800)
        new_w = round(target.canvas[0] * self.effective_scale(target)) + 52
        centre = active.x() + active.width() / 2
        x = int(centre - new_w / 2)
        x = max(available.left() - 20, min(available.right() - new_w + 20, x))
        y = active.y()
        self._dismiss_window(active)
        self.spawn(target, position=QPoint(x, y), hint=False, drop_in=True)

    @staticmethod
    def _posture_to_bust(posture: Any) -> bool | None:
        return posture_to_bust(posture)

    def is_system_character(self, slug: str | CharacterConfig) -> bool:
        character = slug if isinstance(slug, CharacterConfig) else self.by_slug.get(str(slug))
        if character is None:
            return str(slug) in SYSTEM_CHARACTER_SLUGS
        return is_system_character(character)

    def can_delete_character(self, slug: str | CharacterConfig) -> bool:
        character = slug if isinstance(slug, CharacterConfig) else self.by_slug.get(str(slug))
        return character is not None and not is_system_character(character)

    def import_character(
        self,
        path: Path | str,
        *,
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
    ) -> tuple[bool, str, CharacterConfig | None]:
        """Create a new character from one uploaded image and use it now."""

        if self._closed:
            return False, "程序正在退出。", None
        try:
            character = self.repository.import_character(
                path,
                existing_characters=self.characters,
                settings=self.settings,
                name=name,
                subtitle=subtitle,
                posture=posture,
                title=title,
                big_head=big_head,
                head_scale=head_scale,
                recreate_3d=recreate_3d,
                anime_style=anime_style,
                generation_mode=generation_mode,
                progress_cb=progress_cb,
            )
        except ValueError as exc:
            return False, str(exc), None
        except Exception as exc:
            log.warning("导入角色失败：%s", exc)
            return False, f"导入失败：{exc}", None
        return self.register_imported_character(character)

    def register_imported_character(
        self,
        character: CharacterConfig,
    ) -> tuple[bool, str, CharacterConfig | None]:
        """Register an already-packaged character on the UI thread and switch to it."""
        if self._closed:
            return False, "程序正在退出。", None
        self.characters.append(character)
        self.by_slug[character.slug] = character
        self._icon_cache.pop(character.slug, None)
        if self.active_window is None:
            self.spawn(character)
        else:
            self.switch_character(character.slug)
        self._update_tray()
        message = f"已导入「{character.name}」，并切换为当前桌宠。"
        if character.cutout_method == "sticker":
            message += (
                " 本次使用了显式关闭 AI 的兼容路径；真人照片请安装 rembg/onnxruntime，"
                "默认会强制 AI 去底并拒绝生成贴纸。"
            )
        return True, message, character

    def update_character(
        self,
        slug: str,
        *,
        name: str | None = None,
        subtitle: str | None = None,
        posture: Any = None,
        title: str | None = None,
    ) -> tuple[bool, str]:
        """Edit a custom character's name / subtitle / posture in place."""

        character = self.by_slug.get(slug)
        if character is None:
            return False, "找不到这个角色。"
        try:
            updated = self.repository.update_character(
                character,
                all_characters=self.characters,
                name=name,
                subtitle=subtitle,
                posture=posture,
                title=title,
            )
        except ValueError as exc:
            return False, str(exc)
        except Exception as exc:
            log.warning("保存角色信息失败：%s", exc)
            return False, f"保存角色信息失败：{exc}"

        self.characters = [updated if c.slug == slug else c for c in self.characters]
        self.characters.sort(key=lambda c: (c.order, c.name))
        self.by_slug[slug] = updated
        self._asset_cache.pop(slug, None)
        self._icon_cache.pop(slug, None)

        window = self.window_for_slug(slug)
        if window is not None:
            visible = window.isVisible()
            position = QPoint(window.x(), window.y())
            was_perched = bool(window._perch_hwnd)
            self._dismiss_window(window)
            if visible and not self._closed:
                self.spawn(updated, position=position, drop_in=False, keep_y=was_perched)
        self.save_settings()
        self._update_tray()
        return True, f"已更新「{updated.name}」的角色信息。"

    def remodel_character_files(
        self,
        slug: str,
        *,
        generation_mode: str,
        progress_cb: Callable[[str], None] | None = None,
    ) -> CharacterConfig:
        """Rebuild or switch the modeling mode of an existing custom character on disk."""

        character = self.by_slug.get(slug)
        if character is None:
            raise ValueError("找不到这个角色。")
        return self.repository.remodel_character(
            character,
            generation_mode=generation_mode,
            settings=self.settings,
            progress_cb=progress_cb,
        )

    def reload_character(self, updated: CharacterConfig) -> tuple[bool, str]:
        """Refresh caches and respawn the live window after remodeling a character."""
        slug = updated.slug
        self.characters = [updated if c.slug == slug else c for c in self.characters]
        self.characters.sort(key=lambda c: (c.order, c.name))
        self.by_slug[slug] = updated
        self._asset_cache.pop(slug, None)
        self._icon_cache.pop(slug, None)

        window = self.window_for_slug(slug)
        if window is not None:
            visible = window.isVisible()
            position = QPoint(window.x(), window.y())
            was_perched = bool(window._perch_hwnd)
            self._dismiss_window(window)
            if visible and not self._closed:
                self.spawn(updated, position=position, drop_in=False, keep_y=was_perched)
        self._update_tray()
        return True, f"已重新生成「{updated.name}」的模型并立即生效。"

    def delete_character(self, slug: str | CharacterConfig) -> tuple[bool, str]:
        """Remove a custom character folder and every reference to it."""

        if self._closed:
            return False, "程序正在退出。"
        key = slug.slug if isinstance(slug, CharacterConfig) else str(slug)
        character = self.by_slug.get(key)
        if character is None:
            return False, "找不到这个角色。"
        if is_system_character(character):
            return False, f"「{character.name}」是系统初始角色，不能删除。"

        root = self.characters_dir.resolve()
        try:
            folder = character.folder.resolve()
        except OSError:
            folder = character.folder
        if folder.parent != root:
            return False, "只能删除角色目录内的自定义角色。"

        window = self.window_for_slug(key)
        had_window = window is not None
        window_position: QPoint | None = None
        window_visible = False
        if window is not None:
            window_position = QPoint(window.x(), window.y())
            window_visible = window.isVisible()
            self._dismiss_window(window)

        try:
            self.repository.delete_character_folder(character)
        except Exception as exc:
            log.warning("删除角色目录失败：%s", exc)
            if window_position is not None and window_visible and not self._closed:
                self.spawn(character, position=window_position, drop_in=False)
            return False, f"删除角色目录失败：{exc}"

        self.characters = [c for c in self.characters if c.slug != key]
        self.by_slug.pop(key, None)
        self._asset_cache.pop(key, None)
        self._icon_cache.pop(key, None)
        self.settings.scales.pop(key, None)
        if self.settings.last_character == key:
            self.settings.last_character = self.characters[0].slug if self.characters else ""
        self.save_settings()

        if had_window and not self._windows and self.characters and not self._closed:
            self.spawn(self.characters[0], drop_in=False)
        self._update_tray()
        return True, f"已删除「{character.name}」，角色目录也已清理。"

    remove_character = delete_character

    def summon_character(self, character: CharacterConfig) -> PetWindow | None:
        """Spawn another classmate (or bring a hidden one back)."""

        existing = self.window_for_slug(character.slug)
        if existing is not None:
            if not existing.isVisible():
                existing.show()
            existing.raise_()
            self.activate(existing)
            self._sync_watcher()
            existing.say(self._rng.choice(["我回来了！", "叫我干嘛？", "这里还有位置。"]), priority=1)
            return existing
        return self.spawn(character)

    def collapse_window(self, window: PetWindow) -> None:
        """Hide one pet in the tray without destroying it."""

        if window not in self._windows:
            return
        window.hide()
        if self._active is window:
            self._active = next(
                (other for other in self._windows if other is not window and other.isVisible()),
                None,
            )
        self._sync_watcher()
        self._update_tray()

    def toggle_visibility(self) -> None:
        if not self._windows:
            self.start()
            return
        if self.is_any_visible:
            for window in self._windows:
                window.hide()
        else:
            for window in self._windows:
                window.show()
                window.raise_()
            active = self.active_window
            if active:
                active.activate()
                active.say(
                    self._rng.choice(["我回来了！", "刚刚是不是想我了？", "休息够了，继续整活。"]),
                    priority=1,
                )
        self._sync_watcher()
        self._update_tray()

    def show_all(self) -> None:
        for window in self._windows:
            if not window.isVisible():
                window.show()
            window.raise_()
        self._sync_watcher()
        self._update_tray()

    def hide_all(self) -> None:
        for window in self._windows:
            window.hide()
        self._sync_watcher()
        self._update_tray()

    # ------------------------------------------------------------------
    # mass actions
    # ------------------------------------------------------------------
    def feed_all(self, food: FoodItem) -> None:
        for window in self._windows:
            if window.isVisible():
                window.feed_item(food)

    def pat_all(self) -> None:
        for window in self._windows:
            if window.isVisible():
                window.pat(force=True, quiet=False)

    def sleep_all(self) -> None:
        for window in self._windows:
            window.sleep_now(auto=False)
        self.update_tooltip()

    def wake_all(self) -> None:
        for window in self._windows:
            if window.sleeping:
                window.wake_up(by_user=True)
        self.update_tooltip()

    def start_pomodoro_all(self, minutes: float = 25.0) -> None:
        for window in self._windows:
            if window.isVisible() and not window.sleeping:
                window.start_pomodoro(minutes)
        self.update_tooltip()

    def stop_pomodoro_all(self) -> None:
        for window in self._windows:
            if window.mode == "study":
                window.stop_studying()
        self.update_tooltip()

    # ------------------------------------------------------------------
    # preferences
    # ------------------------------------------------------------------
    def set_mischief_enabled(self, enabled: bool) -> None:
        self.settings.mischief_enabled = bool(enabled)
        if not enabled:
            self._clear_mischief()
        self.save_settings()
        self._update_tray()

    def set_auto_watch_enabled(self, enabled: bool) -> None:
        self.settings.auto_watch = bool(enabled)
        self._sync_watcher()
        self.save_settings()
        self._update_tray()

    def set_sound_enabled(self, enabled: bool) -> None:
        self.settings.sound_enabled = bool(enabled)
        self.audio.set_enabled(enabled)
        self.save_settings()
        if enabled:
            self.audio.sfx("sparkle")
        self._update_tray()

    def set_tts_enabled(self, enabled: bool) -> None:
        self.settings.tts_enabled = bool(enabled)
        self.audio.set_tts_enabled(self.settings.tts_enabled)
        self.save_settings()
        self._update_tray()

    def set_tts_rate(self, rate: int) -> None:
        self.settings.tts_rate = max(-4, min(4, int(rate)))
        self.audio.set_tts_rate(self.settings.tts_rate)
        self.save_settings()

    def set_tts_voice(self, voice: str) -> None:
        self.settings.tts_voice = str(voice or "auto").strip() or "auto"
        self.audio.set_tts_voice(self.settings.tts_voice)
        self.save_settings()

    def test_tts_voice(self) -> bool:
        target = self.active_window
        character = target.config if target is not None else (self.characters[0] if self.characters else None)
        if character is None:
            return False
        return self.audio.speak_tts(
            character,
            f"你好呀！我是{character.name}，真人神经语音和口型同步已经就绪啦！",
            force=True,
        )

    def set_social_enabled(self, enabled: bool) -> None:
        self.settings.social_enabled = bool(enabled)
        self._sync_watcher()
        self.save_settings()
        self._update_tray()

    def set_music_dance_enabled(self, enabled: bool) -> None:
        self.settings.music_dance_enabled = bool(enabled)
        self._sync_watcher()
        self.save_settings()
        self._update_tray()

    def set_health_reminder_enabled(self, enabled: bool) -> None:
        self.settings.health_reminder_enabled = bool(enabled)
        self._last_health_reminder = time.monotonic()
        self.save_settings()
        self._update_tray()

    def set_health_reminder_minutes(self, minutes: int) -> None:
        self.settings.health_reminder_minutes = max(15, min(180, int(minutes)))
        self.save_settings()

    def apply_face_rig(self, slug: str, face_rig: dict[str, Any] | None) -> None:
        """Hot-push calibrated 2.5D face landmarks to a live window if open."""

        window = self.window_for_slug(slug)
        if window is not None:
            window.set_face_rig(face_rig)

    def set_max_pets(self, value: int) -> None:
        self.settings.max_pets = max(1, min(MAX_PETS_LIMIT, int(value)))
        self.save_settings()
        self._update_tray()

    def effective_scale(self, character: CharacterConfig) -> float:
        return self.settings.scale_for(character.slug, character.scale)

    def set_character_scale(self, slug: str, value: float) -> None:
        """Remember and immediately apply a display size for one character."""

        character = self.by_slug.get(slug)
        if character is None:
            return
        scale = max(MIN_SCALE, min(MAX_SCALE, float(value)))
        self.settings.scales[slug] = round(scale, 3)
        self.save_settings()
        window = self.window_for_slug(slug)
        if window is not None:
            window.set_scale(scale)

    # ------------------------------------------------------------------
    # foreground reactions
    # ------------------------------------------------------------------
    def _on_activity(self, category: str) -> None:
        if not self.settings.auto_watch:
            return
        now = time.monotonic()
        if now - self._last_activity_reaction < 70.0:
            return
        candidates = [w for w in self._windows if w.isVisible()]
        if not candidates:
            return
        target = self.active_window if self.active_window in candidates else candidates[0]
        target.react_to_activity(category)
        self._last_activity_reaction = now
        self.update_tooltip()

    # ------------------------------------------------------------------
    # mischief (opt-in; default OFF in Settings)
    # ------------------------------------------------------------------
    def _on_rage(self, window: PetWindow, line: str) -> None:
        self.activate(window)
        if not self.settings.mischief_enabled or self._closed:
            return
        screen = QGuiApplication.screenAt(window.window_center()) or QGuiApplication.primaryScreen()
        if screen is not None:
            overlay = RageOverlay(
                screen.geometry(),
                window.composed_head("angry"),
                window.config,
                line,
                duration=3.1,
            )
            overlay.finished.connect(lambda o=overlay: self._forget_overlay(o))
            self._overlays.append(overlay)
            overlay.start()
        ref = weakref.ref(window)

        def _fire_notes() -> None:
            self._show_rage_notes(ref, line)

        def _fire_theft() -> None:
            self._start_mouse_theft(ref)

        self._schedule(450, _fire_notes)
        self._schedule(800, _fire_theft)

    def _show_rage_notes(self, window_ref: weakref.ReferenceType[PetWindow], line: str) -> None:
        if not self.settings.mischief_enabled or self._closed:
            return
        window = window_ref()
        if window is None or not window.isVisible():
            return
        screen = QGuiApplication.screenAt(window.window_center()) or QGuiApplication.primaryScreen()
        if screen is None:
            return
        available = screen.availableGeometry()
        lines = [
            line,
            "鼠标借我三秒，马上还。",
            "这就是戳我的下场。",
            "别找了，你的光标在我这儿。",
        ]
        chosen = [line] + self._rng.sample(lines[1:], 2)
        positions = [
            QPoint(available.left() + 36 + self._rng.randint(0, 24), available.top() + 40 + self._rng.randint(0, 24)),
            QPoint(
                max(available.left() + 20, available.right() - 340 - self._rng.randint(0, 30)),
                available.top() + available.height() // 3 + self._rng.randint(-20, 20),
            ),
            QPoint(
                available.left() + 70 + self._rng.randint(0, 30),
                max(available.top() + 30, available.bottom() - 220 - self._rng.randint(0, 30)),
            ),
        ]
        for i, (text, position) in enumerate(zip(chosen, positions)):
            note = StickyNote(text, window.config, position, index=i)
            note.destroyed.connect(lambda _=None, n=note: self._forget_note(n))
            self._notes.append(note)
            note.show()
            note.raise_()

    def _start_mouse_theft(self, window_ref: weakref.ReferenceType[PetWindow]) -> None:
        if not self.settings.mischief_enabled or self._closed:
            return
        window = window_ref()
        if window is None or not window.isVisible():
            return

        def target() -> QPoint:
            from PyQt6.QtGui import QCursor

            win = window_ref()
            if win is None:
                return QCursor.pos()
            try:
                return win.head_center_global()
            except RuntimeError:
                return QCursor.pos()

        def allowed() -> bool:
            if not self.settings.mischief_enabled:
                return False
            win = window_ref()
            if win is None:
                return False
            try:
                return win.isVisible()
            except RuntimeError:
                return False

        self._mouse_thief.start(target, duration=2.35, allowed=allowed)

    def _clear_mischief(self) -> None:
        try:
            self._mouse_thief.stop()
        except Exception:
            pass
        for overlay in list(self._overlays):
            try:
                overlay.close()
                overlay.deleteLater()
            except Exception:
                pass
        self._overlays.clear()
        for note in list(self._notes):
            try:
                note.close()
                note.deleteLater()
            except Exception:
                pass
        self._notes.clear()

    def _forget_note(self, note: StickyNote) -> None:
        if note in self._notes:
            self._notes.remove(note)

    def _forget_overlay(self, overlay: RageOverlay) -> None:
        if overlay in self._overlays:
            self._overlays.remove(overlay)
        overlay.deleteLater()

    def _schedule(self, delay_ms: int, callback: Callable[[], None]) -> None:
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.setInterval(max(0, delay_ms))

        def run() -> None:
            try:
                callback()
            finally:
                if timer in self._effect_timers:
                    self._effect_timers.remove(timer)
                timer.deleteLater()

        timer.timeout.connect(run)
        self._effect_timers.append(timer)
        timer.start()

    # ------------------------------------------------------------------
    # menus
    # ------------------------------------------------------------------
    def _style_menu(self, menu: QMenu) -> QMenu:
        menu.setToolTipsVisible(True)
        menu.setFont(menu.font())
        return menu

    def add_food_actions(self, menu: QMenu, callback: Callable[[FoodItem], None]) -> None:
        for food in self.catalog.foods.values():
            action = QAction(self.common.food_icon(food), food.name, menu)
            action.setToolTip(
                f"{food.description}\n饱腹 +{int(food.hunger)} · 电量 {int(food.energy):+d}"
                + (f" · 火气 +{int(food.anger)}" if food.anger else "")
            )
            action.triggered.connect(lambda _=False, f=food: callback(f))
            menu.addAction(action)
        if not self.catalog.foods:
            action = menu.addAction("没有可投喂的食物")
            action.setEnabled(False)

    def add_wardrobe_actions(self, menu: QMenu, window: PetWindow) -> None:
        if not window.config.has_costumes:
            return
        for category, items in self.catalog.categories():
            if not items:
                continue
            submenu = self._style_menu(menu.addMenu(category))
            for item in items:
                if not item.is_accessory:
                    continue
                action = QAction(item.name, submenu)
                action.setCheckable(True)
                action.setChecked(item.id in window.accessories)
                action.setToolTip(item.description)
                action.triggered.connect(
                    lambda _=False, w=window, i=item: w.toggle_wardrobe(i)
                )
                submenu.addAction(action)
        if window.accessories:
            menu.addSeparator()
            reset = menu.addAction("取下所有挂件")
            reset.triggered.connect(lambda _=False, w=window: w.clear_wardrobe())

    def build_context_menu(self, window: PetWindow) -> QMenu:
        menu = self._style_menu(QMenu())
        header = QAction(self.character_icon(window.config), f"{window.config.name} · {window.config.subtitle}", menu)
        header.setEnabled(False)
        menu.addAction(header)
        prog = self.profile.for_character(window.config.slug)
        affection = menu.addAction(f"   {prog.summary_text()} · 打卡 {max(1, prog.streak_days)} 天")
        affection.setEnabled(False)
        status = menu.addAction(f"   {window.model.stat_line()}")
        status.setEnabled(False)
        menu.addSeparator()

        chat_act = menu.addAction(f"💬 和 {window.config.name} 聊天…")
        chat_act.triggered.connect(lambda _=False, w=window: QTimer.singleShot(0, lambda: self.show_chat(w)))

        pat = menu.addAction("摸摸头（滚轮也能摸）")
        pat.triggered.connect(lambda _=False, w=window: w.pat(force=True))

        custom_labels = load_animation_labels(BUNDLED_ANIMATIONS_DIR)
        custom_labels.update(load_animation_labels(USER_ANIMATIONS_DIR))
        perform_menu = self._style_menu(menu.addMenu("🎭 表演动作"))
        for default_label, act_key, dur in (
            ("👋 挥手打招呼", "wave", 2.6),
            ("💃 开心转圈跳舞", "dance", 3.4),
            ("🙆 伸个大懒腰", "stretch", 2.8),
            ("🎉 开心跳跃", "jump", 2.0),
            ("🫶 害羞比心", "shy", 2.8),
            ("🙇 鞠躬致谢", "bow", 2.4),
        ):
            label = custom_labels.get(act_key, default_label)
            act = perform_menu.addAction(label)
            act.triggered.connect(
                lambda _=False, w=window, k=act_key, d=dur: w.perform_action(k, d)
            )

        feed_menu = self._style_menu(menu.addMenu("投喂"))
        self.add_food_actions(feed_menu, window.feed_item)

        if window.config.has_costumes:
            wardrobe_menu = self._style_menu(menu.addMenu("换装"))
            self.add_wardrobe_actions(wardrobe_menu, window)

        switch_menu = self._style_menu(menu.addMenu("更换人物模型"))
        for character in self.characters:
            present_here = window.config.slug == character.slug
            action = QAction(
                self.character_icon(character),
                f"{character.name} · {character.subtitle}" + ("（当前）" if present_here else ""),
                switch_menu,
            )
            action.setCheckable(True)
            action.setChecked(present_here)
            action.setToolTip(
                f"把当前同学换成{character.name}"
                if not self.has_character(character.slug)
                else f"切换到桌面上的{character.name}"
            )
            action.triggered.connect(
                lambda _=False, slug=character.slug: QTimer.singleShot(
                    40, lambda: self.switch_character(slug)
                )
            )
            switch_menu.addAction(action)

        summon_menu = self._style_menu(menu.addMenu("➕ 召唤同学到桌面"))
        for character in self.characters:
            existing = self.window_for_slug(character.slug)
            if existing is not None and existing.isVisible():
                label = f"收起 {character.name}"
                action = QAction(self.character_icon(character), label, summon_menu)
                action.setToolTip("再点一次就把这位同学收起至托盘。")
                action.triggered.connect(
                    lambda _=False, w=existing: QTimer.singleShot(
                        0, lambda: self.collapse_window(w)
                    )
                )
            else:
                at_limit = existing is None and len(self._windows) >= self.settings.max_pets
                label = f"显示 {character.name}" if existing is not None else f"召唤 {character.name}"
                if at_limit:
                    label = f"{character.name}（已达上限）"
                action = QAction(self.character_icon(character), label, summon_menu)
                action.setEnabled(not at_limit)
                action.triggered.connect(
                    lambda _=False, c=character: QTimer.singleShot(
                        0, lambda: self.summon_character(c)
                    )
                )
            summon_menu.addAction(action)
        menu.addSeparator()

        if window.sleeping:
            sleep = menu.addAction("叫醒它")
            sleep.triggered.connect(lambda _=False, w=window: w.wake_up(by_user=True))
        else:
            sleep = menu.addAction("哄它睡觉")
            sleep.triggered.connect(lambda _=False, w=window: w.sleep_now(auto=False))

        if window.mode == "study":
            rem = int(window.pomodoro_remaining())
            mins, secs = divmod(rem, 60)
            stop_label = (
                f"🍅 结束番茄钟（剩 {mins:02d}:{secs:02d}）"
                if window._study_is_pomodoro
                else "下课，别学了"
            )
            study = menu.addAction(stop_label)
            study.triggered.connect(lambda _=False, w=window: w.stop_studying())
        else:
            pomo_today = self.settings.today_pomodoro_count()
            pomo_title = (
                f"🍅 番茄钟陪学（今日 {pomo_today} 个）"
                if pomo_today > 0
                else "🍅 番茄钟陪学"
            )
            pomo_menu = self._style_menu(menu.addMenu(pomo_title))
            pomo_menu.setEnabled(not window.sleeping)
            for label, pomo_mins in (
                ("🍅 25 分钟标准番茄钟", 25.0),
                ("⚡ 15 分钟轻专注", 15.0),
                ("🔥 45 分钟深度专注", 45.0),
            ):
                act = pomo_menu.addAction(label)
                act.triggered.connect(
                    lambda _=False, w=window, m=pomo_mins: w.start_pomodoro(m)
                )
            pomo_menu.addSeparator()
            quick = pomo_menu.addAction("📖 快速陪学 30 秒")
            quick.triggered.connect(lambda _=False, w=window: w.study_now(30.0, pomodoro=False))

        rage_label = "让它暴走"
        if window.model.rage_cooldown > 0:
            rage_label = f"还在消气（{int(window.model.rage_cooldown)} 秒）"
        rage = menu.addAction(rage_label)
        rage.setEnabled(window.model.rage_cooldown <= 0 and not window.sleeping)
        rage.triggered.connect(lambda _=False, w=window: w.force_rage(manual=True))
        menu.addSeparator()

        settings = menu.addAction("⚙️ 偏好设置…")
        settings.triggered.connect(lambda _=False: QTimer.singleShot(0, self.show_settings))
        folder = menu.addAction("打开角色素材文件夹")
        folder.triggered.connect(lambda _=False, c=window.config: self.open_folder(c.folder))
        collapse = menu.addAction("收起至托盘")
        collapse.setToolTip("把这个同学藏到托盘里，之后可以再次召唤。")
        collapse.triggered.connect(lambda _=False, w=window: self.collapse_window(w))
        menu.addSeparator()
        quit_action = menu.addAction("完全退出程序")
        quit_action.setToolTip("关闭所有桌宠和托盘图标。")
        quit_action.triggered.connect(self.quit_app)
        return menu

    def open_folder(self, path: Path) -> None:
        try:
            from PyQt6.QtCore import QUrl
            from PyQt6.QtGui import QDesktopServices

            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        except Exception:
            log.warning("打开文件夹失败：%s", path, exc_info=True)

    def show_help(self) -> None:
        dialog = AboutDialog(parent=None, open_folder_callback=lambda: self.open_folder(self.characters_dir))
        dialog.setWindowIcon(self.common.icon)
        active = self.active_window
        if active is not None:
            dialog.set_avatar(self.character_icon(active.config).pixmap(96, 96))
        dialog.raise_()
        dialog.activateWindow()
        dialog.exec()

    def show_settings(self) -> None:
        """Open the settings panel after the menu that invoked it has closed."""

        if self._closed:
            return
        if self._settings_dialog is not None:
            try:
                self._settings_dialog.show()
                self._settings_dialog.raise_()
                self._settings_dialog.activateWindow()
                return
            except RuntimeError:
                self._settings_dialog = None
        QTimer.singleShot(0, self._open_settings)

    def _open_settings(self) -> None:
        if self._closed or self._settings_dialog is not None:
            return
        dialog = SettingsDialog(self)
        dialog.setWindowModality(Qt.WindowModality.NonModal)
        dialog.finished.connect(lambda _result=0, d=dialog: self._settings_closed(d))
        self._settings_dialog = dialog
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        self._update_tray()

    def _settings_closed(self, dialog: SettingsDialog) -> None:
        if self._settings_dialog is dialog:
            self._settings_dialog = None
        self._update_tray()

    # ------------------------------------------------------------------
    # tray bridge
    # ------------------------------------------------------------------
    def tooltip_text(self) -> str:
        if not self._windows:
            return "桌面宠物 · 桌面空空如也"
        active = self.active_window
        if active is None:
            return f"桌面宠物 · 已召唤 {len(self._windows)} 位"
        text = f"{active.config.name}：{active.model.mood_label()} · 火气 {int(active.model.anger)}%"
        if len(self._windows) > 1:
            text += f" · 共 {len(self._windows)} 位"
        return text

    def update_tooltip(self) -> None:
        if self._tray is not None:
            try:
                self._tray.refresh_tooltip()
            except Exception:
                log.debug("刷新托盘失败", exc_info=True)

    def _update_tray(self) -> None:
        self.update_tooltip()
        if self._tray is not None:
            try:
                self._tray.refresh_icon()
            except Exception:
                log.debug("刷新托盘图标失败", exc_info=True)

    def _on_stats_changed(self, window: PetWindow) -> None:
        if self.active_window is window:
            self.update_tooltip()
