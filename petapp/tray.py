"""System tray icon and its context menu."""

from __future__ import annotations

import logging
from typing import Any, Callable

from PyQt6.QtGui import QAction, QIcon
from PyQt6.QtWidgets import QMenu, QSystemTrayIcon

from . import win32
from .manager import PetManager

log = logging.getLogger(__name__)


class TrayController:
    def __init__(self, manager: PetManager) -> None:
        self.manager = manager
        self.icon = QSystemTrayIcon(manager.common.icon)
        self.icon.setToolTip("桌面宠物 Deskling")
        self.menu = QMenu()
        self.menu.setToolTipsVisible(True)
        self._submenus: list[QMenu] = []
        self.icon.setContextMenu(self.menu)
        self.menu.aboutToShow.connect(self._rebuild_menu)
        self.icon.activated.connect(self._on_activated)
        self._visible = False

    def show(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            log.warning("系统托盘不可用，桌宠仍可通过右键菜单操作")
            return
        self._rebuild_menu()
        self.icon.show()
        self._visible = True
        self.refresh_icon()

    def hide(self) -> None:
        self.icon.hide()
        self._visible = False

    def refresh_icon(self) -> None:
        active = self.manager.active_window
        if active is not None:
            self.icon.setIcon(self.manager.character_icon(active.config))
        else:
            self.icon.setIcon(self.manager.common.icon)
        self.refresh_tooltip()

    def refresh_tooltip(self) -> None:
        self.icon.setToolTip(self.manager.tooltip_text())

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.manager.toggle_visibility()

    # ------------------------------------------------------------------
    # menu construction
    # ------------------------------------------------------------------
    def _action(
        self,
        text: str,
        callback: Callable | None = None,
        *,
        checkable: bool = False,
        checked: bool = False,
        enabled: bool = True,
        icon: QIcon | None = None,
        tooltip: str = "",
        parent: QMenu | None = None,
    ) -> QAction:
        action = QAction(text, parent or self.menu)
        if icon is not None:
            action.setIcon(icon)
        if tooltip:
            action.setToolTip(tooltip)
        if checkable:
            action.setCheckable(True)
            action.setChecked(checked)
        action.setEnabled(enabled)
        if callback is not None:
            if checkable:
                action.toggled.connect(callback)
            else:
                action.triggered.connect(lambda _=False: callback())
        return action

    def _new_submenu(self, title: str) -> QMenu:
        submenu = QMenu(title, self.menu)
        submenu.setToolTipsVisible(True)
        self._submenus.append(submenu)
        return submenu

    def _rebuild_menu(self) -> None:
        for submenu in self._submenus:
            submenu.deleteLater()
        self._submenus.clear()
        self.menu.clear()

        count = len(self.manager.windows)
        header = self._action(f"桌面宠物 · 已召唤 {count} 位")
        header.setEnabled(False)
        self.menu.addAction(header)
        active = self.manager.active_window
        if active is not None:
            status = self._action(f"当前：{active.config.name} · {active.model.mood_label()}")
            status.setEnabled(False)
            self.menu.addAction(status)
        self.menu.addSeparator()

        if count:
            toggle_label = "收起所有桌宠" if self.manager.is_any_visible else "显示所有桌宠"
            self.menu.addAction(self._action(toggle_label, self.manager.toggle_visibility))
        else:
            self.menu.addAction(self._action("召唤一位同学", self.manager.start))
        self.menu.addAction(self._action("⚙️ 偏好设置…", self.manager.show_settings))
        chat = self._action("💬 和当前桌宠聊天…", self.manager.show_chat, enabled=count > 0)
        self.menu.addAction(chat)

        humans = [c for c in self.manager.characters if not c.is_animal]
        animals = [c for c in self.manager.characters if c.is_animal]

        def _fill_summon(target_menu: QMenu, group: list[Any], empty_text: str) -> None:
            if not group:
                empty = target_menu.addAction(empty_text)
                if empty is not None:
                    empty.setEnabled(False)
                return
            at_capacity = count >= self.manager.settings.max_pets
            for character in group:
                window = self.manager.window_for_slug(character.slug)
                if window is not None and window.isVisible():
                    label = f"收起 {character.name}"
                    action = QAction(self.manager.character_icon(character), label, target_menu)
                    action.triggered.connect(
                        lambda _=False, w=window: self.manager.collapse_window(w)
                    )
                else:
                    label = f"显示 {character.name}" if window is not None else f"召唤 {character.name}"
                    action = QAction(self.manager.character_icon(character), label, target_menu)
                    action.setEnabled(window is not None or not at_capacity)
                    if window is None and at_capacity:
                        action.setToolTip(f"最多同时召唤 {self.manager.settings.max_pets} 位")
                    action.triggered.connect(
                        lambda _=False, c=character: self.manager.summon_character(c)
                    )
                target_menu.addAction(action)

        def _fill_switch(target_menu: QMenu, group: list[Any], empty_text: str) -> None:
            if count == 0:
                empty = target_menu.addAction("桌面上还没有桌宠")
                if empty is not None:
                    empty.setEnabled(False)
                return
            if not group:
                empty = target_menu.addAction(empty_text)
                if empty is not None:
                    empty.setEnabled(False)
                return
            current_slug = active.config.slug if active is not None else ""
            present_slugs = {window.config.slug for window in self.manager.windows}
            for character in group:
                suffix = "  · 已在桌面" if character.slug in present_slugs else ""
                action = QAction(
                    self.manager.character_icon(character),
                    f"{character.name}{suffix}",
                    target_menu,
                )
                action.setCheckable(True)
                action.setChecked(character.slug == current_slug)
                action.triggered.connect(
                    lambda _=False, slug=character.slug: self.manager.switch_character(slug)
                )
                target_menu.addAction(action)

        summon_root = self._new_submenu("➕ 召唤到桌面")
        _fill_summon(summon_root.addMenu("🧍 召唤人物"), humans, "没有可用人物")
        _fill_summon(summon_root.addMenu("🐾 召唤动物"), animals, "暂无动物萌宠，去设置导入")
        self.menu.addMenu(summon_root)

        switch_root = self._new_submenu("🔄 切换桌宠")
        _fill_switch(switch_root.addMenu("🧍 人物模型"), humans, "没有可用人物")
        _fill_switch(switch_root.addMenu("🐾 动物萌宠"), animals, "暂无动物萌宠，去设置导入")
        self.menu.addMenu(switch_root)

        self.menu.addSeparator()

        feed_menu = self._new_submenu("全员开饭")
        if self.manager.catalog.foods:
            for food in self.manager.catalog.foods.values():
                action = QAction(self.manager.common.food_icon(food), food.name, feed_menu)
                action.setToolTip(f"{food.description}\n饱腹 +{int(food.hunger)}")
                action.triggered.connect(
                    lambda _=False, f=food: self.manager.feed_all(f)
                )
                feed_menu.addAction(action)
        else:
            action = feed_menu.addAction("没有可投喂的食物")
            action.setEnabled(False)
        self.menu.addMenu(feed_menu)

        pat = self._action("摸摸全员", self.manager.pat_all)
        pat.setEnabled(count > 0)
        self.menu.addAction(pat)
        sleep = self._action("全员睡觉", self.manager.sleep_all)
        sleep.setEnabled(count > 0)
        self.menu.addAction(sleep)
        wake = self._action("叫醒全员", self.manager.wake_all)
        wake.setEnabled(any(window.sleeping for window in self.manager.windows))
        self.menu.addAction(wake)

        pomo_today = self.manager.settings.today_pomodoro_count()
        pomo_title = f"🍅 全员番茄钟（今日 {pomo_today} 个）" if pomo_today > 0 else "🍅 全员番茄钟"
        pomo_menu = self._new_submenu(pomo_title)
        any_studying = any(w.mode == "study" for w in self.manager.windows)
        for label, mins in (
            ("🍅 25 分钟标准番茄钟", 25.0),
            ("⚡ 15 分钟轻专注", 15.0),
            ("🔥 45 分钟深度专注", 45.0),
        ):
            act = QAction(label, pomo_menu)
            act.setEnabled(count > 0)
            act.triggered.connect(lambda _=False, m=mins: self.manager.start_pomodoro_all(m))
            pomo_menu.addAction(act)
        if any_studying:
            pomo_menu.addSeparator()
            stop_act = QAction("结束全员番茄钟", pomo_menu)
            stop_act.triggered.connect(lambda _=False: self.manager.stop_pomodoro_all())
            pomo_menu.addAction(stop_act)
        self.menu.addMenu(pomo_menu)

        self.menu.addSeparator()

        social = self._action(
            "🤝 多宠同屏社交",
            self.manager.set_social_enabled,
            checkable=True,
            checked=self.manager.settings.social_enabled,
            tooltip="两只桌宠在桌面走近时自动互相打招呼、挥手互动。",
        )
        self.menu.addAction(social)
        music = self._action(
            "🎵 听歌律动起舞",
            self.manager.set_music_dance_enabled,
            checkable=True,
            checked=self.manager.settings.music_dance_enabled,
            enabled=win32.IS_WINDOWS,
            tooltip="只读监测系统播放电平，放音乐时桌宠自动踩点点头摇摆。",
        )
        self.menu.addAction(music)
        typing = self._action(
            "⌨️ 打字陪敲伴奏",
            self.manager.set_typing_companion_enabled,
            checkable=True,
            checked=self.manager.settings.typing_companion_enabled,
            enabled=win32.IS_WINDOWS,
            tooltip="仅监测匿名敲击节拍（绝不记录按键内容），写代码打字时桌宠同步陪敲加油。",
        )
        self.menu.addAction(typing)
        health = self._action(
            "💧 喝水 / 久坐提醒",
            self.manager.set_health_reminder_enabled,
            checkable=True,
            checked=self.manager.settings.health_reminder_enabled,
            tooltip="定时伸懒腰并语音提醒喝水、活动肩颈（可在偏好设置调节间隔）。",
        )
        self.menu.addAction(health)
        dnd = self._action(
            "🛡️ 全屏自动免打扰",
            self.manager.set_fullscreen_dnd_enabled,
            checkable=True,
            checked=self.manager.settings.fullscreen_dnd_enabled,
            enabled=win32.IS_WINDOWS,
            tooltip="全屏玩游戏、看电影或共享演示时自动静默隐藏并暂停 3D 渲染，退出全屏立即恢复。",
        )
        self.menu.addAction(dnd)
        tts = self._action(
            "🗣️ 真人语音朗读 (TTS)",
            self.manager.set_tts_enabled,
            checkable=True,
            checked=self.manager.settings.tts_enabled,
            enabled=self.manager.audio.tts_available,
            tooltip="使用微软 Edge 神经真人声线（断网回退本机语音）朗读台词，并实时驱动 3D / 2.5D 口型同步。",
        )
        self.menu.addAction(tts)
        mischief = self._action(
            "恶作剧模式",
            self.manager.set_mischief_enabled,
            checkable=True,
            checked=self.manager.settings.mischief_enabled,
            tooltip="默认关闭。开启后暴走时会触发大头遮挡、便签贴纸条和抢鼠标（最多约 2.5 秒，按 Esc 可立即中止）。",
        )
        self.menu.addAction(mischief)
        watch = self._action(
            "状态监听",
            self.manager.set_auto_watch_enabled,
            checkable=True,
            checked=self.manager.settings.auto_watch,
            enabled=win32.IS_WINDOWS,
            tooltip="只读取前台窗口的程序名和标题，用来说一句“又在摸鱼？”。不会读取内容或上传。",
        )
        self.menu.addAction(watch)
        sound = self._action(
            "音效",
            self.manager.set_sound_enabled,
            checkable=True,
            checked=self.manager.settings.sound_enabled,
        )
        self.menu.addAction(sound)
        self.menu.addSeparator()
        self.menu.addAction(self._action("使用说明", self.manager.show_help))
        self.menu.addAction(self._action("打开角色素材文件夹", self.manager.open_characters_folder))
        self.menu.addAction(self._action("完全退出程序", self.manager.quit_app))
        self.refresh_tooltip()
