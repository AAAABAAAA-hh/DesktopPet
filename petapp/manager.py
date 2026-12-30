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
from .dialogs.wardrobe_popup import WardrobePopup
from .effects import MouseThief, RageOverlay, StickyNote
from .hotkeys import GlobalHotkeyManager
from .music_meter import SystemMusicMonitor
from .paths import (
    BUNDLED_ANIMATIONS_DIR,
    CHARACTERS_DIR,
    CHAT_MEMORY_FILE,
    DATA_DIR,
    ICON_FILE,
    PROFILE_BACKUP_FILE,
    PROFILE_FILE,
    REMINDERS_FILE,
    SOUNDS_DIR,
    TODOS_FILE,
    TTS_CACHE_DIR,
    USER_ANIMATIONS_DIR,
)
from .profile import (
    AFFECTION_HIDDEN_ACTIONS,
    CompanionProfile,
    OutfitSpec,
    accessory_by_id,
    character_all_accessories,
    character_outfits,
    outfit_by_id,
)
from .reminders import ReminderItem, ReminderStore, TodoStore
from .repository import CharacterRepository, posture_to_bust
from .share_pack import export_character_pack, import_character_pack
from .social import SocialCoordinator
from .typing_meter import SystemTypingMonitor
from .ui import AboutDialog, SettingsDialog
from .watchers import ActivityWatcher, FullscreenWatcher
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
        profile_path: Path | None = None,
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
        self._wardrobe_popup: WardrobePopup | None = None
        self._tray: TrayProtocol | None = None
        self._notes: list[StickyNote] = []
        self._overlays: list[RageOverlay] = []
        self._effect_timers: list[QTimer] = []
        self._last_activity_reaction = 0.0
        self._last_music_xp = 0.0
        self._last_health_reminder = time.monotonic()
        self._closed = False
        self._rng = random.Random()

        # Cross-version unified companion progression, chat memory, reminders & todos
        if profile_path is not None:
            self.profile_path = Path(profile_path)
            self.profile_backup_path = self.profile_path.with_suffix(".backup.json")
            self.profile = CompanionProfile.load_synced(
                self.profile_path,
                backup_path=self.profile_backup_path,
            )
        else:
            self.profile_path = PROFILE_FILE
            self.profile_backup_path = PROFILE_BACKUP_FILE
            self.profile = CompanionProfile.load_synced(
                self.profile_path,
                backup_path=self.profile_backup_path,
                legacy_paths=(DATA_DIR / "profile.json",),
            )
        self.chat_service = CompanionChatService(storage_path=CHAT_MEMORY_FILE)
        self.reminders = ReminderStore(REMINDERS_FILE)
        self.todos = TodoStore(TODOS_FILE)
        self.last_command_feedback: str = ""
        self._dnd_hidden_windows: list[PetWindow] = []
        self._in_fullscreen_dnd = False

        self._mouse_thief = MouseThief(parent=self)
        self._watcher = ActivityWatcher(parent=self)
        self._watcher.activity_started.connect(self._on_activity)
        self._fullscreen_watcher = FullscreenWatcher(
            exclude_provider=self._own_window_hwnds,
            parent=self,
        )
        self._fullscreen_watcher.fullscreen_changed.connect(self._on_fullscreen_changed)
        self._hotkeys = GlobalHotkeyManager(
            on_boss_key=self.toggle_visibility,
            on_quick_chat=self.show_chat,
        )
        self._reminder_timer = QTimer(self)
        self._reminder_timer.setInterval(2000)
        self._reminder_timer.timeout.connect(self._tick_reminders)
        self._reminder_timer.start()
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
        self._typing_monitor = SystemTypingMonitor(parent=self)
        self._typing_monitor.burst_typing.connect(self._on_typing_burst)
        self._typing_sync_timer = QTimer(self)
        self._typing_sync_timer.setInterval(75)
        self._typing_sync_timer.timeout.connect(self._sync_typing_to_windows)
        self._companion_timer = QTimer(self)
        self._companion_timer.setInterval(60_000)
        self._companion_timer.timeout.connect(self._tick_companion_minute)
        self._sync_hotkeys()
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

    def _own_window_hwnds(self) -> set[int]:
        hwnds: set[int] = set()
        for w in self._windows:
            h = win32.pet_window_handle(w)
            if h:
                hwnds.add(h)
        for dlg in (self._chat_dialog, self._settings_dialog, self._wardrobe_popup):
            if dlg is not None:
                try:
                    h = int(dlg.winId())
                    if h:
                        hwnds.add(h)
                except Exception:
                    pass
        return hwnds

    def _sync_hotkeys(self) -> None:
        if self._closed or not self.settings.global_hotkeys_enabled:
            self._hotkeys.stop()
        else:
            self._hotkeys.start()

    def _sync_render_quality(self) -> None:
        count = max(1, len(self._windows))
        mode = self.settings.render_quality
        for w in self._windows:
            w.set_render_quality(mode, count)

    def _on_fullscreen_changed(self, is_fullscreen: bool) -> None:
        if self._closed:
            return
        if is_fullscreen:
            if self._in_fullscreen_dnd or not self.settings.fullscreen_dnd_enabled:
                return
            visible = [w for w in self._windows if w.isVisible()]
            if not visible:
                return
            self._in_fullscreen_dnd = True
            self._dnd_hidden_windows = visible
            self.audio.stop()
            for w in visible:
                w.hide()
            self._sync_watcher()
            log.info("检测到全屏应用，已自动静默隐身 %d 位桌宠", len(visible))
        else:
            if not self._in_fullscreen_dnd:
                return
            self._in_fullscreen_dnd = False
            to_restore = [w for w in self._dnd_hidden_windows if w in self._windows]
            self._dnd_hidden_windows = []
            for w in to_restore:
                w.show()
                w.raise_()
            self._sync_watcher()
            self._update_tray()
            if to_restore:
                log.info("已退出全屏，恢复显示 %d 位桌宠", len(to_restore))

    def _sync_watcher(self) -> None:
        """Pause background foreground-window polling and social timer when not needed."""

        if self._closed or not self.settings.auto_watch or not self.is_any_visible:
            self._watcher.stop()
        else:
            self._watcher.start()

        should_watch_fs = (
            not self._closed
            and self.settings.fullscreen_dnd_enabled
            and (self.is_any_visible or self._in_fullscreen_dnd)
        )
        if should_watch_fs:
            self._fullscreen_watcher.start()
        else:
            self._fullscreen_watcher.stop()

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

        if self._closed or not self.settings.typing_companion_enabled or visible_count < 1:
            self._typing_monitor.stop()
            self._typing_sync_timer.stop()
            for w in self._windows:
                w.set_typing_state(False, 0.0, 0.0)
        else:
            self._typing_monitor.start()
            if not self._typing_sync_timer.isActive():
                self._typing_sync_timer.start()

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

    def _sync_typing_to_windows(self) -> None:
        if self._closed:
            return
        active, cadence, pulse = self._typing_monitor.state
        for w in self._windows:
            if w.isVisible():
                w.set_typing_state(active, cadence, pulse)
            else:
                w.set_typing_state(False, 0.0, 0.0)

    def _on_typing_burst(self) -> None:
        if self._closed or not self.settings.typing_companion_enabled:
            return
        target = self.active_window
        if target is None or not target.isVisible():
            return
        if target.mode in {"idle", "sit", "study"} and target._bubble is None:
            target.say(
                self._rng.choice(
                    [
                        "键盘都敲出火星子啦！专注状态超棒～",
                        "手速飞起！我也在旁边同步帮你打节拍加油哦！",
                        "哒哒哒哒～一起冲刺把这部分搞定！",
                    ]
                ),
                priority=0,
                duration=3.2,
            )
            target._spawn_sparkles(3)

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

    def _character_for_slug(self, slug: str) -> CharacterConfig | None:
        for ch in self.characters:
            if ch.slug == slug:
                return ch
        return None

    def active_affection_accessories(self, slug: str) -> list[str]:
        """Return currently equipped 3D accessories (universal + character-exclusive) for ``slug``."""

        cfg = self._character_for_slug(slug)
        catalog = character_all_accessories(cfg)
        return self.profile.for_character(slug).active_accessories(catalog_map=catalog)

    def active_outfit(self, slug: str) -> OutfitSpec:
        """Return the active 3D outfit preset for ``slug``."""

        cfg = self._character_for_slug(slug)
        prog = self.profile.for_character(slug)
        return outfit_by_id(cfg, prog.equipped_outfit)

    def active_outfit_payload(self, slug: str) -> dict[str, Any]:
        """Return the JSON-serializable outfit spec payload for the JS 3D outfit engine."""

        return self.active_outfit(slug).to_payload()

    def active_mesh_overrides(self, slug: str) -> dict[str, bool]:
        """Return manual built-in mesh visibility overrides for ``slug``."""

        return dict(self.profile.for_character(slug).mesh_toggles)

    def default_mesh_visible(self, slug: str, mesh_id: str) -> bool:
        """Compute default visibility of a toggleable built-in mesh under current outfit & accessories."""

        spec = self.active_outfit(slug)
        if any(pat.lower() == mesh_id.lower() for pat in spec.hide_meshes):
            return False
        if mesh_id.lower() == "lt5_crystalwings":
            accs = set(self.active_affection_accessories(slug))
            if accs & {"idol_wings", "angel_wings"}:
                return False
        return True

    def effective_mesh_visible(self, slug: str, mesh_id: str) -> bool:
        """Return current visible state (manual override if set, otherwise smart outfit+wing default)."""

        toggles = self.profile.for_character(slug).mesh_toggles
        if mesh_id in toggles:
            return bool(toggles[mesh_id])
        return self.default_mesh_visible(slug, mesh_id)

    def toggle_character_mesh(
        self, slug: str, mesh_id: str, *, visible: bool | None = None
    ) -> tuple[bool, str]:
        """Manually toggle a character's built-in mesh (e.g. silk shawl) and persist in profile."""

        prog = self.profile.for_character(slug)
        target = (not self.effective_mesh_visible(slug, mesh_id)) if visible is None else bool(visible)
        if target == self.default_mesh_visible(slug, mesh_id):
            prog.mesh_toggles.pop(mesh_id, None)
        else:
            prog.mesh_toggles[mesh_id] = target
        self.save_profile()
        win = self.window_for_slug(slug)
        if win is not None:
            win.update()
        if (
            self._wardrobe_popup is not None
            and self._wardrobe_popup.isVisible()
            and self._wardrobe_popup.slug == slug
        ):
            self._wardrobe_popup.sync_from_profile()
        return True, ("已显示轻纱披帛" if target else "已收起轻纱披帛")

    def set_character_outfit(
        self, slug: str, outfit_id: str, *, animate: bool = True
    ) -> tuple[bool, str]:
        """Switch a character's 3D outfit immediately with a spin transformation motion."""

        cfg = self._character_for_slug(slug)
        spec = outfit_by_id(cfg, outfit_id)
        prog = self.profile.for_character(slug)
        prog.equipped_outfit = spec.id
        # Reset shawl manual override on outfit switch so outfit-specific defaults (e.g. black dress hide) apply cleanly
        prog.mesh_toggles.pop("LT5_CrystalWings", None)
        self.save_profile()
        msg = f"已换装：{spec.label}"
        win = self.window_for_slug(slug)
        if win is not None:
            win.set_outfit(spec.to_payload(), animate=animate)
            if animate:
                win.perform_action("change_outfit", 2.5)
                win._play_sfx("sparkle")
                win.say(f"✨ 换上「{spec.label}」啦！快看看怎么样～", priority=1, duration=3.6, voice_kind="happy")
            win.update()
        if (
            self._wardrobe_popup is not None
            and self._wardrobe_popup.isVisible()
            and self._wardrobe_popup.slug == slug
        ):
            self._wardrobe_popup.sync_from_profile()
        return True, msg

    def toggle_affection_accessory(
        self, slug: str, acc_id: str, *, equipped: bool | None = None
    ) -> tuple[bool, str]:
        """Toggle or explicitly set a universal or exclusive 3D accessory and trigger its dress-up motion."""

        cfg = self._character_for_slug(slug)
        catalog = character_all_accessories(cfg)
        prog = self.profile.for_character(slug)
        was_on = acc_id in prog.active_accessories(catalog_map=catalog)
        if equipped is None:
            ok, msg = prog.toggle_accessory(acc_id, catalog_map=catalog)
        else:
            ok, msg = prog.set_accessory_equipped(acc_id, bool(equipped), catalog_map=catalog)
        if ok:
            if acc_id in {"idol_wings", "angel_wings"}:
                prog.mesh_toggles.pop("LT5_CrystalWings", None)
            self.save_profile()
            now_on = acc_id in prog.active_accessories(catalog_map=catalog)
            win = self.window_for_slug(slug)
            if win is not None:
                item = accessory_by_id(acc_id, cfg)
                if now_on and not was_on and item is not None:
                    slot_action_map = {
                        "headwear": ("equip_headwear", 2.4),
                        "eyewear": ("equip_eyewear", 2.2),
                        "aura": ("equip_aura", 2.6),
                        "back": ("equip_aura", 2.6),
                        "neck": ("equip_headwear", 2.3),
                    }
                    equip_action, dur = slot_action_map.get(item.slot, ("equip_headwear", 2.4))
                    win.perform_action(equip_action, dur)
                    win._spawn_sparkles(7)
                    win._play_sfx("sparkle")
                    win.say(f"✨ {msg}，快看看好不好看～", priority=1, duration=3.4, voice_kind="happy")
                else:
                    win._spawn_sparkles(3)
                    win._play_sfx("pop")
                    win.say(msg, priority=1, duration=2.4, voice=False)
                win.update()
            if (
                self._wardrobe_popup is not None
                and self._wardrobe_popup.isVisible()
                and self._wardrobe_popup.slug == slug
            ):
                self._wardrobe_popup.sync_from_profile()
        return ok, msg

    def set_motion_tuning(
        self,
        *,
        head_track_gain: float | None = None,
        spine_sway_gain: float | None = None,
        wind_strength: float | None = None,
    ) -> None:
        """Update and persist real-time head tracking, spine sway, and hair wind multipliers."""

        if head_track_gain is not None:
            self.settings.head_track_gain = max(0.0, min(2.0, round(float(head_track_gain), 2)))
        if spine_sway_gain is not None:
            self.settings.spine_sway_gain = max(0.0, min(2.0, round(float(spine_sway_gain), 2)))
        if wind_strength is not None:
            self.settings.wind_strength = max(0.0, min(2.5, round(float(wind_strength), 2)))
        self.save_settings()

    def reload_live2d_windows(self) -> None:
        """Reload any active Live2D windows (e.g. right after installing Cubism Core)."""

        from . import live2d

        for w in self._windows:
            if w._web3d is not None and live2d.discover_live2d_model(w.config.folder) is not None:
                w._web3d.set_character_dir(w.config.folder)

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

    def open_wardrobe_popup(self, window: PetWindow | None = None) -> WardrobePopup | None:
        """Open a compact non-modal wardrobe beside the pet for continuous dress-up."""

        if self._closed:
            return None
        target = window or self.active_window
        if target is None or not target.isVisible():
            return None
        if self._wardrobe_popup is not None:
            try:
                if self._wardrobe_popup.pet_window is target and self._wardrobe_popup.isVisible():
                    self._wardrobe_popup.sync_from_profile()
                    self._wardrobe_popup.position_near_pet()
                    self._wardrobe_popup.raise_()
                    self._wardrobe_popup.activateWindow()
                    return self._wardrobe_popup
                self._wardrobe_popup.close()
                self._wardrobe_popup.deleteLater()
            except RuntimeError:
                pass
            self._wardrobe_popup = None

        popup = WardrobePopup(self, target)
        popup.closed.connect(lambda p=popup: self._wardrobe_closed(p))
        self._wardrobe_popup = popup
        popup.position_near_pet()
        popup.show()
        popup.raise_()
        popup.activateWindow()
        return popup

    def _wardrobe_closed(self, popup: WardrobePopup) -> None:
        if self._wardrobe_popup is popup:
            self._wardrobe_popup = None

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

    def _tick_reminders(self) -> None:
        if self._closed or self._in_fullscreen_dnd:
            return
        due, _stale = self.reminders.pop_due()
        for item in due:
            self._fire_reminder_item(item)

    def _fire_reminder_item(self, item: ReminderItem) -> None:
        target = self.window_for_slug(item.slug) if item.slug else None
        if target is None:
            target = self.active_window
        if target is None:
            return
        try:
            if not target.isVisible():
                target.show()
            target.raise_()
            target.perform_action("wave", 2.6)
            target._spawn_confetti(18)
            target._play_sfx("sparkle")
            target.say(f"⏰ 定时提醒：{item.label}", priority=2, duration=6.5, voice_kind="happy")
        except RuntimeError:
            pass

    def add_todo(self, text: str, *, window: PetWindow | None = None) -> bool:
        item = self.todos.add(text)
        if item is None:
            return False
        target = window or self.active_window
        if target is not None and target.isVisible():
            target.say(f"📝 已记下待办：{item.text}", priority=1, duration=3.0)
        return True

    def toggle_todo(self, item_id: str, done: bool, *, window: PetWindow | None = None) -> bool:
        item = self.todos.set_done(item_id, done)
        if item is None:
            return False
        if done:
            target = window or self.active_window
            if target is not None and target.isVisible():
                target.perform_action("jump", 2.2)
                target._spawn_confetti(24)
                target._play_sfx("sparkle")
                target.say(f"🎉 太棒啦！搞定「{item.text}」！", priority=2, duration=4.2, voice_kind="happy")
                self.record_companion_interaction(target, "todo_done", xp=6)
        return True

    def wake_from_second_launch(self) -> None:
        """Bring running pets straight to the foreground when user double-clicks Deskling again."""

        if self._closed:
            return
        self._in_fullscreen_dnd = False
        self._dnd_hidden_windows = []
        if not self._windows:
            self.start()
            return
        self.show_all()
        active = self.active_window
        if active is not None:
            self.activate(active)
            active.perform_action("wave", 2.2)
            active.say("我在这儿呢，已经帮你把大家叫回桌面啦～", priority=2, duration=3.5)

    def execute_chat_command(self, window: PetWindow, cmd: ChatCommand) -> bool:
        """Execute an actionable natural-language command issued via the chat box."""

        self.last_command_feedback = ""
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
        if kind == "memory_add" and cmd.target:
            self.chat_service.add_memory_fact(cmd.target)
            self.last_command_feedback = f"🧠 已写入长期记忆：「{cmd.target}」"
            return True
        if kind == "outfit":
            outfits = character_outfits(window.config)
            if not outfits:
                return False
            cur = self.active_outfit(window.config.slug)
            chosen_outfit = None
            kw = cmd.target.strip().lower()
            if kw:
                for o in outfits:
                    if kw == o.id.lower() or kw in o.label.lower() or kw in o.description.lower():
                        chosen_outfit = o
                        break
            if chosen_outfit is None:
                # Cycle cleanly to the next outfit when user says "换套衣服"!
                ids = [o.id for o in outfits]
                next_idx = (ids.index(cur.id) + 1) % len(outfits) if cur.id in ids else 0
                chosen_outfit = outfits[next_idx]
            ok, msg = self.set_character_outfit(window.config.slug, chosen_outfit.id, animate=True)
            self.last_command_feedback = f"👗 {msg}"
            return ok
        if kind == "accessory" and cmd.target:
            catalog = character_all_accessories(window.config)
            kw = cmd.target.strip().lower()
            chosen_acc = catalog.get(kw)
            if chosen_acc is None:
                for acc in catalog.values():
                    if kw in acc.id.lower() or kw in acc.label.lower():
                        chosen_acc = acc
                        break
            if chosen_acc is None:
                self.last_command_feedback = f"当前角色没有找到名为「{cmd.target}」的 3D 饰品。"
                return False
            ok, msg = self.toggle_affection_accessory(
                window.config.slug, chosen_acc.id, equipped=(cmd.value >= 0.5)
            )
            self.last_command_feedback = f"🎀 {msg}"
            return ok
        if kind == "action" and cmd.target:
            window.perform_action(cmd.target, 3.2)
            return True
        if kind == "remind":
            delay_secs = max(5.0, min(14400.0, float(cmd.value or 60.0)))
            label = cmd.target or "时间到啦！"
            self.reminders.add(label, delay_secs, slug=window.config.slug)
            return True
        if kind == "remind_list":
            items = self.reminders.list_items()
            if not items:
                self.last_command_feedback = "目前没有待触发的定时提醒。"
            else:
                lines = []
                for it in items[:6]:
                    rem = max(0, int(round(it.remaining_seconds())))
                    mins, secs = divmod(rem, 60)
                    when = f"{mins}分{secs:02d}秒后" if mins else f"{secs}秒后"
                    lines.append(f"{when}：{it.label}")
                self.last_command_feedback = "当前提醒：" + " ｜ ".join(lines)
            return True
        if kind == "todo_add" and cmd.target:
            self.todos.add(cmd.target)
            self.last_command_feedback = f"已加入桌面待办：「{cmd.target}」（点击上方「📝 待办」可勾选完成）"
            return True
        if kind == "todo_list":
            pending = self.todos.pending_items()
            if not pending:
                self.last_command_feedback = "待办清单空空如也，全部完成啦！"
            else:
                preview = "、".join(it.text for it in pending[:5])
                self.last_command_feedback = f"还有 {len(pending)} 条未完成待办：{preview}"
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
        self._fullscreen_watcher.stop()
        self._hotkeys.stop()
        self._reminder_timer.stop()
        self._social_timer.stop()
        self._music_monitor.stop()
        self._music_sync_timer.stop()
        self._typing_monitor.stop()
        self._typing_sync_timer.stop()
        self._companion_timer.stop()
        self._mouse_thief.stop()
        self._clear_mischief()
        if self._chat_dialog is not None:
            try:
                self._chat_dialog.close()
            except Exception:
                pass
            self._chat_dialog = None
        if self._wardrobe_popup is not None:
            try:
                self._wardrobe_popup.close()
            except Exception:
                pass
            self._wardrobe_popup = None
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
        self._sync_render_quality()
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
        self._sync_render_quality()
        self._sync_watcher()
        self._update_tray()

    def _dismiss_window(self, window: PetWindow) -> None:
        if window not in self._windows:
            return
        self._windows.remove(window)
        if self._active is window:
            self._active = self._windows[0] if self._windows else None
        self._sync_render_quality()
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
        if self._wardrobe_popup is not None and self._wardrobe_popup.pet_window is window:
            try:
                self._wardrobe_popup.close()
            except Exception:
                pass
            self._wardrobe_popup = None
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
            if self._wardrobe_popup is not None:
                try:
                    self._wardrobe_popup.close()
                except Exception:
                    pass
                self._wardrobe_popup = None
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
        if self._wardrobe_popup is not None:
            try:
                self._wardrobe_popup.close()
            except Exception:
                pass
            self._wardrobe_popup = None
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

    def set_typing_companion_enabled(self, enabled: bool) -> None:
        self.settings.typing_companion_enabled = bool(enabled)
        self._sync_watcher()
        self.save_settings()
        self._update_tray()

    def set_edge_peek_enabled(self, enabled: bool) -> None:
        self.settings.edge_peek_enabled = bool(enabled)
        if not self.settings.edge_peek_enabled:
            for w in self._windows:
                w.clear_edge_peek(hop_in=True)
        self.save_settings()

    def export_share_pack(self, slug: str, out_path: Path) -> tuple[bool, str]:
        character = self.by_slug.get(slug)
        if character is None:
            return False, "没有找到要导出的角色。"
        try:
            saved = export_character_pack(character, Path(out_path))
            return True, f"已导出「{character.name}」安全分享包：{saved.name}"
        except Exception as exc:
            log.warning("导出 .deskling 分享包失败：%s", exc)
            return False, f"导出失败：{exc}"

    def import_share_pack(self, pack_path: Path) -> tuple[bool, str, CharacterConfig | None]:
        try:
            character = import_character_pack(Path(pack_path), self.characters_dir)
        except Exception as exc:
            log.warning("导入 .deskling 分享包失败：%s", exc)
            return False, f"导入分享包失败：{exc}", None
        return self.register_imported_character(character)

    def set_health_reminder_enabled(self, enabled: bool) -> None:
        self.settings.health_reminder_enabled = bool(enabled)
        self._last_health_reminder = time.monotonic()
        self.save_settings()
        self._update_tray()

    def set_health_reminder_minutes(self, minutes: int) -> None:
        self.settings.health_reminder_minutes = max(15, min(180, int(minutes)))
        self.save_settings()

    def set_fullscreen_dnd_enabled(self, enabled: bool) -> None:
        self.settings.fullscreen_dnd_enabled = bool(enabled)
        if not self.settings.fullscreen_dnd_enabled and self._in_fullscreen_dnd:
            self._on_fullscreen_changed(False)
        self._sync_watcher()
        self.save_settings()
        self._update_tray()

    def set_render_quality(self, mode: str) -> None:
        norm = str(mode or "auto").strip().lower()
        if norm not in {"auto", "ultra", "balanced", "eco"}:
            norm = "auto"
        self.settings.render_quality = norm
        self._sync_render_quality()
        self.save_settings()

    def set_global_hotkeys_enabled(self, enabled: bool) -> None:
        self.settings.global_hotkeys_enabled = bool(enabled)
        self._sync_hotkeys()
        self.save_settings()

    def set_use_blender_rig(self, enabled: bool) -> None:
        self.settings.use_blender_rig = bool(enabled)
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
        for i, (text, position) in enumerate(zip(chosen, positions, strict=False)):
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
        prog = self.profile.for_character(window.config.slug)
        header = QAction(
            self.character_icon(window.config),
            f"{window.config.name} · Lv.{prog.level} · 饱腹 {int(window.model.hunger)}% · 电量 {int(window.model.energy)}%",
            menu,
        )
        header.setEnabled(False)
        header.setToolTip(f"{window.config.subtitle}\n{prog.summary_text()} · 打卡 {max(1, prog.streak_days)} 天\n{window.model.stat_line()}")
        menu.addAction(header)
        menu.addSeparator()

        chat_act = menu.addAction(f"💬 和 {window.config.name} 聊天…")
        chat_act.triggered.connect(lambda _=False, w=window: QTimer.singleShot(0, lambda: self.show_chat(w)))

        char_custom = window.config.raw.get("custom_actions")
        if isinstance(char_custom, list) and char_custom:
            exclusive_menu = self._style_menu(menu.addMenu("✨ 专属动作"))
            for entry in char_custom:
                if not isinstance(entry, dict):
                    continue
                act_key = str(entry.get("id") or "").strip()
                act_lbl = str(entry.get("label") or act_key).strip()
                act_dur = float(entry.get("duration") or 4.0)
                if not act_key or not act_lbl:
                    continue
                c_act = exclusive_menu.addAction(act_lbl)
                c_act.triggered.connect(
                    lambda _=False, w=window, k=act_key, d=act_dur: w.perform_action(k, d)
                )

        # Fold all play/actions/sleep/rage into one crisp submenu so top-level stays compact!
        interact_menu = self._style_menu(menu.addMenu("🎭 互动与动作"))
        pat = interact_menu.addAction("✋ 摸摸头（滚轮也能摸）")
        pat.triggered.connect(lambda _=False, w=window: w.pat(force=True))
        interact_menu.addSeparator()

        if isinstance(char_custom, list) and char_custom:
            for entry in char_custom:
                if not isinstance(entry, dict):
                    continue
                act_key = str(entry.get("id") or "").strip()
                act_lbl = str(entry.get("label") or act_key).strip()
                act_dur = float(entry.get("duration") or 4.0)
                if not act_key or not act_lbl:
                    continue
                c_act = interact_menu.addAction(act_lbl)
                c_act.triggered.connect(
                    lambda _=False, w=window, k=act_key, d=act_dur: w.perform_action(k, d)
                )
            interact_menu.addSeparator()

        custom_labels = load_animation_labels(BUNDLED_ANIMATIONS_DIR)
        custom_labels.update(load_animation_labels(USER_ANIMATIONS_DIR))
        for default_label, act_key, dur in (
            ("👋 挥手打招呼", "wave", 2.6),
            ("💃 开心转圈跳舞", "dance", 3.4),
            ("🙆 伸个大懒腰", "stretch", 2.8),
            ("🎉 开心跳跃", "jump", 2.0),
            ("🫶 害羞比心", "shy", 2.8),
            ("🙇 鞠躬致谢", "bow", 2.4),
        ):
            label = custom_labels.get(act_key, default_label)
            act = interact_menu.addAction(label)
            act.triggered.connect(
                lambda _=False, w=window, k=act_key, d=dur: w.perform_action(k, d)
            )
        interact_menu.addSeparator()
        if window.sleeping:
            sleep = interact_menu.addAction("☀️ 叫醒它")
            sleep.triggered.connect(lambda _=False, w=window: w.wake_up(by_user=True))
        else:
            sleep = interact_menu.addAction("🌙 哄它睡觉")
            sleep.triggered.connect(lambda _=False, w=window: w.sleep_now(auto=False))
        rage_label = "💢 让它暴走"
        if window.model.rage_cooldown > 0:
            rage_label = f"还在消气（{int(window.model.rage_cooldown)} 秒）"
        rage = interact_menu.addAction(rage_label)
        rage.setEnabled(window.model.rage_cooldown <= 0 and not window.sleeping)
        rage.triggered.connect(lambda _=False, w=window: w.force_rage(manual=True))

        # Non-modal continuous 3D wardrobe popup (closes main menu, stays open beside pet)
        wardrobe_act = menu.addAction("👗 换装与 3D 饰品")
        if wardrobe_act is not None:
            wardrobe_act.setToolTip("打开紧凑非模态衣柜：连续切服装、多选 3D 饰品且不挡住角色")
            wardrobe_act.triggered.connect(
                lambda _=False, w=window: QTimer.singleShot(0, lambda: self.open_wardrobe_popup(w))
            )

        # Preserve signature showcase / performance actions directly in the context menu
        show_sub = self._style_menu(menu.addMenu("✨ 特色表演动作"))
        for hact in AFFECTION_HIDDEN_ACTIONS:
            act = show_sub.addAction(hact.label)
            if act is not None:
                act.setEnabled(not window.sleeping)
                act.triggered.connect(
                    lambda _=False, w=window, k=hact.id, d=hact.duration: w.perform_action(k, d)
                )

        feed_menu = self._style_menu(menu.addMenu("🍰 投喂"))
        self.add_food_actions(feed_menu, window.feed_item)

        if window.config.has_costumes:
            wardrobe_menu = self._style_menu(menu.addMenu("👗 换装"))
            self.add_wardrobe_actions(wardrobe_menu, window)

        if window.mode == "study":
            rem = int(window.pomodoro_remaining())
            mins, secs = divmod(rem, 60)
            stop_label = (
                f"🍅 结束番茄钟（剩 {mins:02d}:{secs:02d}）"
                if window._study_is_pomodoro
                else "📖 结束陪学"
            )
            study = menu.addAction(stop_label)
            study.triggered.connect(lambda _=False, w=window: w.stop_studying())
        else:
            pomo_today = self.settings.today_pomodoro_count()
            pomo_title = f"🍅 番茄钟陪学（今日 {pomo_today}）" if pomo_today > 0 else "🍅 番茄钟陪学"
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

        menu.addSeparator()

        humans = [c for c in self.characters if not c.is_animal]
        animals = [c for c in self.characters if c.is_animal]

        def _populate_switch_menu(target_menu: QMenu, group: list[CharacterConfig], empty_text: str) -> None:
            if not group:
                empty_act = target_menu.addAction(empty_text)
                if empty_act is not None:
                    empty_act.setEnabled(False)
                return
            for character in group:
                present_here = window.config.slug == character.slug
                action = QAction(
                    self.character_icon(character),
                    f"{character.name} · {character.subtitle}" + ("（当前）" if present_here else ""),
                    target_menu,
                )
                action.setCheckable(True)
                action.setChecked(present_here)
                action.triggered.connect(
                    lambda _=False, slug=character.slug: QTimer.singleShot(
                        40, lambda: self.switch_character(slug)
                    )
                )
                target_menu.addAction(action)

        def _populate_summon_menu(target_menu: QMenu, group: list[CharacterConfig], empty_text: str) -> None:
            if not group:
                empty_act = target_menu.addAction(empty_text)
                if empty_act is not None:
                    empty_act.setEnabled(False)
                return
            for character in group:
                existing = self.window_for_slug(character.slug)
                if existing is not None and existing.isVisible():
                    label = f"收起 {character.name}"
                    action = QAction(self.character_icon(character), label, target_menu)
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
                    action = QAction(self.character_icon(character), label, target_menu)
                    action.setEnabled(not at_limit)
                    action.triggered.connect(
                        lambda _=False, c=character: QTimer.singleShot(
                            0, lambda: self.summon_character(c)
                        )
                    )
                target_menu.addAction(action)

        # Clean 2-level fold: 1 row for 更换模型 (人物/动物), 1 row for 召唤到桌面 (人物/动物)
        switch_root = self._style_menu(menu.addMenu("🔄 更换模型"))
        _populate_switch_menu(self._style_menu(switch_root.addMenu("🧍 人物模型")), humans, "暂无人物模型")
        _populate_switch_menu(self._style_menu(switch_root.addMenu("🐾 动物萌宠")), animals, "暂无动物萌宠，去设置导入")

        summon_root = self._style_menu(menu.addMenu("➕ 召唤到桌面"))
        _populate_summon_menu(self._style_menu(summon_root.addMenu("🧍 召唤人物")), humans, "暂无人物模型")
        _populate_summon_menu(self._style_menu(summon_root.addMenu("🐾 召唤动物")), animals, "暂无动物萌宠，去设置导入")

        menu.addSeparator()
        settings = menu.addAction("⚙️ 偏好设置…")
        settings.triggered.connect(lambda _=False: QTimer.singleShot(0, self.show_settings))
        collapse = menu.addAction("收起至托盘")
        collapse.triggered.connect(lambda _=False, w=window: self.collapse_window(w))
        quit_action = menu.addAction("完全退出程序")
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
