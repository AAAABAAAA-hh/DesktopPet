"""Compact non-modal continuous dress-up & 3D accessory wardrobe popup."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PyQt6.QtCore import QEvent, QObject, QPoint, QRect, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QCursor, QFont, QGuiApplication, QKeyEvent, QMouseEvent
from PyQt6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..profile import (
    AFFECTION_ACCESSORIES,
    AffectionAccessory,
    MeshToggleSpec,
    OutfitSpec,
    character_all_accessories,
    character_exclusive_accessories,
    character_mesh_toggles,
    character_outfits,
)
from ..theme import ACCENT, ACCENT_SOFT, INK, LINE, MUTED, PAPER, font

if TYPE_CHECKING:
    from ..manager import PetManager
    from ..window import PetWindow

_SLOT_LABELS: dict[str, str] = {
    "headwear": "头饰",
    "eyewear": "眼镜",
    "aura": "光环",
    "back": "背饰",
    "neck": "颈饰",
}


def compute_pet_visual_rect(window: QWidget) -> QRect:
    """Return the pet's visible body bounding rect in global coordinates (excluding transparent padding)."""

    frame = window.frameGeometry()
    side = int(getattr(window, "_side", 0) or 0)
    top_space = int(getattr(window, "_top_space", 0) or 0)
    bottom_space = int(getattr(window, "_bottom_space", 0) or 0)
    pet_w = int(getattr(window, "_pet_w", 0) or 0)
    pet_h = int(getattr(window, "_pet_h", 0) or 0)

    if pet_w > 0 and pet_h > 0 and side + pet_w <= frame.width() and top_space + pet_h <= frame.height():
        return QRect(frame.left() + side, frame.top() + top_space, pet_w, pet_h)
    if (side > 0 or top_space > 0 or bottom_space > 0) and frame.width() > side * 2 + 24 and frame.height() > top_space + bottom_space + 24:
        return frame.adjusted(side, top_space, -side, -bottom_space)
    return frame


def compute_wardrobe_geometry(
    pet_rect: QRect,
    popup_size: QSize,
    screen_avail: QRect,
    *,
    gap: int = 14,
    margin: int = 8,
) -> QPoint:
    """Place a non-modal wardrobe beside ``pet_rect`` without blocking the pet or clipping off-screen.

    Placement priority:
    1. Right of the pet (if it fits inside ``screen_avail``).
    2. Left of the pet (if it fits inside ``screen_avail``).
    3. Above or below the pet if neither side has enough width (never overlapping when vertical space allows).
    4. Fallback to whichever side has larger clearance, strictly clamped into ``screen_avail``.
    """

    w = max(1, popup_size.width())
    h = max(1, popup_size.height())

    min_x = screen_avail.left() + margin
    max_x = max(min_x, screen_avail.right() - w - margin + 1)
    min_y = screen_avail.top() + margin
    max_y = max(min_y, screen_avail.bottom() - h - margin + 1)

    def _clamp_x(val: int) -> int:
        return max(min_x, min(max_x, val))

    def _clamp_y(val: int) -> int:
        return max(min_y, min(max_y, val))

    aligned_y = _clamp_y(pet_rect.center().y() - h // 2)

    # 1. Right of pet
    right_x = pet_rect.right() + gap
    if right_x + w <= screen_avail.right() - margin + 1:
        return QPoint(right_x, aligned_y)

    # 2. Left of pet
    left_x = pet_rect.left() - gap - w
    if left_x >= screen_avail.left() + margin:
        return QPoint(left_x, aligned_y)

    # 3. Above or below pet (narrow screen / pet near center of small display)
    centered_x = _clamp_x(pet_rect.center().x() - w // 2)
    above_y = pet_rect.top() - gap - h
    if above_y >= screen_avail.top() + margin:
        return QPoint(centered_x, above_y)

    below_y = pet_rect.bottom() + gap
    if below_y + h <= screen_avail.bottom() - margin + 1:
        return QPoint(centered_x, below_y)

    # 4. Tight viewport fallback: pick side with more space and clamp strictly within screen bounds
    space_right = screen_avail.right() - pet_rect.right()
    space_left = pet_rect.left() - screen_avail.left()
    preferred_x = right_x if space_right >= space_left else left_x
    return QPoint(_clamp_x(preferred_x), aligned_y)


class _WardrobeItemButton(QPushButton):
    """Compact checkable row button with explicit checkmark indicator and zero layout jump."""

    def __init__(
        self,
        title: str,
        *,
        mode: str = "check",
        badge_text: str = "",
        tooltip: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._mode = mode  # "radio" | "check"
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        if tooltip:
            self.setToolTip(tooltip)

        self.setMinimumHeight(34)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 6, 10, 6)
        layout.setSpacing(8)

        self._mark_lbl = QLabel()
        self._mark_lbl.setFixedSize(18, 18)
        self._mark_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._mark_lbl.setFont(font(8.8, QFont.Weight.Bold))
        self._mark_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout.addWidget(self._mark_lbl)

        self._title_lbl = QLabel(title)
        self._title_lbl.setFont(font(9.2, QFont.Weight.Medium))
        self._title_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout.addWidget(self._title_lbl, 1)

        self._badge_lbl: QLabel | None = None
        if badge_text:
            badge = QLabel(badge_text)
            badge.setFont(font(7.6, QFont.Weight.DemiBold))
            badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            badge.setStyleSheet(
                f"color: {MUTED}; background: #EFF1F9; border-radius: 6px; padding: 1px 6px;"
            )
            layout.addWidget(badge)
            self._badge_lbl = badge

        self.setObjectName("wardrobeItem")
        self.sync_visual(False)

    def sync_visual(self, checked: bool) -> None:
        self.blockSignals(True)
        self.setChecked(bool(checked))
        self.blockSignals(False)
        if checked:
            self._mark_lbl.setText("✓")
            radius = "9px" if self._mode == "radio" else "5px"
            self._mark_lbl.setStyleSheet(
                f"color: #FFFFFF; background: {ACCENT}; border: 1px solid {ACCENT}; border-radius: {radius};"
            )
            self._title_lbl.setStyleSheet(f"color: {INK}; font-weight: 600; background: transparent;")
        else:
            self._mark_lbl.setText("")
            radius = "9px" if self._mode == "radio" else "5px"
            self._mark_lbl.setStyleSheet(
                f"color: transparent; background: {PAPER}; border: 1.5px solid #C4CBE2; border-radius: {radius};"
            )
            self._title_lbl.setStyleSheet(f"color: {INK}; font-weight: 500; background: transparent;")


class WardrobePopup(QFrame):
    """Compact non-modal wardrobe anchored near a pet for continuous outfit & accessory switching.

    - Stays open across continuous outfit switches (single-select) and accessory toggles (multi-select).
    - Previews immediately on the live pet and auto-persists to the profile.
    - Preserves scroll position across clicks and profile refreshes.
    - Closes only on clicking ``完成``, pressing ``Esc``, or clicking outside the panel.
    """

    closed = pyqtSignal()

    def __init__(
        self,
        manager: "PetManager",
        window: "PetWindow",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.manager = manager
        self.pet_window = window
        self.slug = window.config.slug

        self._suppress_outside_close = False
        self._app_filter_installed = False
        self._was_activated = False

        self.outfit_buttons: dict[str, _WardrobeItemButton] = {}
        self.accessory_buttons: dict[str, _WardrobeItemButton] = {}
        self.mesh_toggle_buttons: dict[str, _WardrobeItemButton] = {}
        self.legacy_costume_buttons: dict[str, _WardrobeItemButton] = {}

        self.setObjectName("wardrobeCard")
        self.setWindowTitle(f"👗 {window.config.name} 的快速衣柜")
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        self.setFixedWidth(316)

        self._apply_styles()
        self._build_ui()
        self.sync_from_profile()
        self._fit_height_to_screen()
        self.position_near_pet()

    # ------------------------------------------------------------------
    # styling & construction
    # ------------------------------------------------------------------
    def _apply_styles(self) -> None:
        self.setStyleSheet(
            f"""
            QFrame#wardrobeCard {{
                background: {PAPER};
                border: 1.5px solid #D5DCF0;
                border-radius: 14px;
            }}
            QLabel#wardrobeSection {{
                color: {MUTED};
                padding: 4px 2px 2px 2px;
                background: transparent;
            }}
            QPushButton#wardrobeItem {{
                background: #F8F9FE;
                border: 1px solid #E5E9F6;
                border-radius: 9px;
                text-align: left;
                padding: 0px;
            }}
            QPushButton#wardrobeItem:hover {{
                background: #F1EFFF;
                border-color: #B9B0FA;
            }}
            QPushButton#wardrobeItem:checked {{
                background: {ACCENT_SOFT};
                border: 1.5px solid {ACCENT};
            }}
            QPushButton#wardrobeDone {{
                background: {ACCENT};
                color: #FFFFFF;
                border: none;
                border-radius: 8px;
                padding: 5px 13px;
                font-weight: 600;
            }}
            QPushButton#wardrobeDone:hover {{
                background: #7E70FF;
            }}
            QPushButton#wardrobeClear {{
                background: transparent;
                color: {MUTED};
                border: 1px solid {LINE};
                border-radius: 7px;
                padding: 3px 9px;
            }}
            QPushButton#wardrobeClear:hover:enabled {{
                color: {ACCENT};
                border-color: {ACCENT};
                background: {ACCENT_SOFT};
            }}
            QPushButton#wardrobeClear:disabled {{
                color: #B6BDCE;
                border-color: #ECEFF7;
            }}
            QScrollArea#wardrobeScroll {{
                background: transparent;
                border: none;
            }}
            QScrollBar:vertical {{
                width: 7px;
                background: transparent;
                margin: 2px 0px;
            }}
            QScrollBar::handle:vertical {{
                background: #CFD6EA;
                border-radius: 3px;
                min-height: 24px;
            }}
            QScrollBar::handle:vertical:hover {{
                background: #A7B2D3;
            }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
                height: 0px;
            }}
            """
        )

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 11, 12, 10)
        root.setSpacing(8)

        # Compact header
        header = QHBoxLayout()
        header.setSpacing(8)

        avatar = QLabel()
        avatar.setPixmap(self.manager.character_icon(self.pet_window.config).pixmap(32, 32))
        avatar.setFixedSize(34, 34)
        header.addWidget(avatar)

        title_col = QVBoxLayout()
        title_col.setContentsMargins(0, 1, 0, 1)
        title_col.setSpacing(3)
        title_lbl = QLabel(f"👗 {self.pet_window.config.name} · 换装衣柜")
        title_lbl.setFont(font(9.8, QFont.Weight.Bold))
        title_lbl.setStyleSheet(f"color: {INK}; background: transparent;")
        title_col.addWidget(title_lbl)

        self._summary_lbl = QLabel("")
        self._summary_lbl.setFont(font(8.2))
        self._summary_lbl.setStyleSheet(f"color: {MUTED}; background: transparent;")
        title_col.addWidget(self._summary_lbl)
        header.addLayout(title_col, 1)

        self.done_btn = QPushButton("完成")
        self.done_btn.setObjectName("wardrobeDone")
        self.done_btn.setFont(font(8.8, QFont.Weight.DemiBold))
        self.done_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.done_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.done_btn.clicked.connect(self.close)
        header.addWidget(self.done_btn)
        root.addLayout(header)

        # Divider
        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.HLine)
        sep.setStyleSheet(f"background: {LINE}; max-height: 1px; border: none;")
        root.addWidget(sep)

        # Live layering & slot-exclusivity notice bar (keeps user informed without closing panel!)
        self.conflict_hint_lbl = QLabel("✨ 同槽位饰品自动互斥替换 · 不同槽位自动分层叠戴")
        self.conflict_hint_lbl.setWordWrap(True)
        self.conflict_hint_lbl.setFont(font(7.8, QFont.Weight.Medium))
        self.conflict_hint_lbl.setStyleSheet(
            "color: #46527A; background: #F0F3FC; border: 1px solid #DCE3F7; "
            "border-radius: 7px; padding: 4px 8px;"
        )
        root.addWidget(self.conflict_hint_lbl)

        # Scrollable sections
        self.scroll_area = QScrollArea()
        self.scroll_area.setObjectName("wardrobeScroll")
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)

        body = QWidget()
        body.setStyleSheet("background: transparent;")
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 4, 2)
        body_layout.setSpacing(6)

        # 1. Single-select 3D outfits
        outfits_list: tuple[OutfitSpec, ...] = character_outfits(self.pet_window.config)
        if outfits_list:
            body_layout.addWidget(self._make_section_label("👗 服装方案（单选 · 即点即换）"))
            for outfit in outfits_list:
                btn = _WardrobeItemButton(
                    outfit.label,
                    mode="radio",
                    tooltip=outfit.description,
                )
                btn.clicked.connect(
                    lambda _checked=False, oid=outfit.id: self._on_outfit_clicked(oid)
                )
                self.outfit_buttons[outfit.id] = btn
                body_layout.addWidget(btn)

        # 2. Optional built-in character mesh switches (e.g. silk shawl toggle)
        mesh_toggles: tuple[MeshToggleSpec, ...] = character_mesh_toggles(self.pet_window.config)
        if mesh_toggles:
            body_layout.addWidget(self._make_section_label("✨ 造型部件开关（可手动开关）"))
            for mt in mesh_toggles:
                btn = _WardrobeItemButton(
                    mt.label,
                    mode="check",
                    badge_text="披帛",
                    tooltip=mt.description,
                )
                btn.clicked.connect(
                    lambda _checked=False, mid=mt.id: self._on_mesh_toggle_clicked(mid)
                )
                self.mesh_toggle_buttons[mt.id] = btn
                body_layout.addWidget(btn)

        # 3. Exclusive 3D accessories (multi-select)
        exclusives: tuple[AffectionAccessory, ...] = character_exclusive_accessories(
            self.pet_window.config
        )
        if exclusives:
            body_layout.addWidget(
                self._make_section_label(f"🌟 {self.pet_window.config.name}专属 3D 饰品（多选）")
            )
            for acc in exclusives:
                btn = _WardrobeItemButton(
                    acc.label,
                    mode="check",
                    badge_text=_SLOT_LABELS.get(acc.slot, acc.slot),
                    tooltip=acc.description,
                )
                btn.clicked.connect(
                    lambda _checked=False, aid=acc.id: self._on_accessory_clicked(aid)
                )
                self.accessory_buttons[acc.id] = btn
                body_layout.addWidget(btn)

        # 3. Universal 3D accessories (multi-select)
        body_layout.addWidget(self._make_section_label("🎀 通用 3D 精雕饰品（多选）"))
        for acc in AFFECTION_ACCESSORIES:
            btn = _WardrobeItemButton(
                acc.label,
                mode="check",
                badge_text=_SLOT_LABELS.get(acc.slot, acc.slot),
                tooltip=acc.description,
            )
            btn.clicked.connect(
                lambda _checked=False, aid=acc.id: self._on_accessory_clicked(aid)
            )
            self.accessory_buttons[acc.id] = btn
            body_layout.addWidget(btn)

        # 4. Legacy 2D costumes (if character uses 2D sprite wardrobe)
        if self.pet_window.config.has_costumes and self.manager.catalog.items:
            legacy_items = [it for it in self.manager.catalog.items.values() if it.is_accessory]
            if legacy_items:
                body_layout.addWidget(self._make_section_label("🎭 经典 2D 装扮（多选）"))
                for item in legacy_items:
                    btn = _WardrobeItemButton(
                        item.name,
                        mode="check",
                        badge_text=item.slot,
                        tooltip=item.description,
                    )
                    btn.clicked.connect(
                        lambda _checked=False, witem=item: self._on_legacy_costume_clicked(witem)
                    )
                    self.legacy_costume_buttons[item.id] = btn
                    body_layout.addWidget(btn)

        body_layout.addStretch(1)
        self.scroll_area.setWidget(body)
        root.addWidget(self.scroll_area, 1)

        # Compact footer
        footer = QHBoxLayout()
        footer.setSpacing(6)
        self.clear_acc_btn = QPushButton("卸下全部饰品")
        self.clear_acc_btn.setObjectName("wardrobeClear")
        self.clear_acc_btn.setFont(font(8.1))
        self.clear_acc_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clear_acc_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.clear_acc_btn.clicked.connect(self._on_clear_accessories)
        footer.addWidget(self.clear_acc_btn)

        footer.addStretch(1)
        hint_lbl = QLabel("Esc / 点外部关闭")
        hint_lbl.setFont(font(7.8))
        hint_lbl.setStyleSheet(f"color: {MUTED}; background: transparent;")
        footer.addWidget(hint_lbl)
        root.addLayout(footer)

    def _make_section_label(self, text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setObjectName("wardrobeSection")
        lbl.setFont(font(8.2, QFont.Weight.DemiBold))
        return lbl

    # ------------------------------------------------------------------
    # state synchronization & continuous interaction
    # ------------------------------------------------------------------
    def sync_from_profile(self) -> None:
        """Refresh checkmarks & summary from profile/window in-place without resetting scroll."""

        sb = self.scroll_area.verticalScrollBar()
        saved_scroll = sb.value() if sb is not None else 0

        cur_outfit = self.manager.active_outfit(self.slug)
        for oid, btn in self.outfit_buttons.items():
            btn.sync_visual(oid == cur_outfit.id)

        prog = self.manager.profile.for_character(self.slug)
        catalog = character_all_accessories(self.pet_window.config)
        equipped = set(prog.active_accessories(catalog_map=catalog))
        for aid, btn in self.accessory_buttons.items():
            btn.sync_visual(aid in equipped)

        for mid, btn in self.mesh_toggle_buttons.items():
            btn.sync_visual(self.manager.effective_mesh_visible(self.slug, mid))

        worn_2d = tuple(getattr(self.pet_window, "_accessories", ()))
        if self.legacy_costume_buttons:
            worn_2d_set = set(worn_2d)
            for cid, btn in self.legacy_costume_buttons.items():
                btn.sync_visual(cid in worn_2d_set)

        acc_count = len(equipped)
        self.clear_acc_btn.setEnabled(acc_count > 0 or bool(worn_2d))
        summary_parts = [cur_outfit.label]
        summary_parts.append(f"已戴 {acc_count} 件饰品" if acc_count else "未佩戴饰品")
        self._summary_lbl.setText(" · ".join(summary_parts))

        # Update layering summary if no recent replacement message is overriding it
        if not getattr(self, "_recent_conflict_msg", ""):
            if acc_count >= 2:
                slot_names = [
                    _SLOT_LABELS.get(catalog[aid].slot, catalog[aid].slot)
                    for aid in prog.active_accessories(catalog_map=catalog)
                    if aid in catalog
                ]
                self.conflict_hint_lbl.setText(
                    f"✨ 已分层叠戴（{' + '.join(slot_names)}）· 顶层光环自动避让头饰"
                )
            else:
                self.conflict_hint_lbl.setText(
                    "✨ 同槽位饰品（如猫耳/皇冠/饭碗）互斥替换 · 不同槽位自动分层叠戴"
                )

        if sb is not None:
            sb.setValue(min(saved_scroll, sb.maximum()))

    def _on_outfit_clicked(self, outfit_id: str) -> None:
        sb = self.scroll_area.verticalScrollBar()
        saved_scroll = sb.value() if sb is not None else 0
        self._suppress_outside_close = True
        try:
            self.manager.set_character_outfit(self.slug, outfit_id, animate=True)
            self.sync_from_profile()
        finally:
            self._suppress_outside_close = False
            if sb is not None:
                sb.setValue(min(saved_scroll, sb.maximum()))

    def _on_accessory_clicked(self, acc_id: str) -> None:
        sb = self.scroll_area.verticalScrollBar()
        saved_scroll = sb.value() if sb is not None else 0
        self._suppress_outside_close = True
        try:
            catalog = character_all_accessories(self.pet_window.config)
            prog = self.manager.profile.for_character(self.slug)
            before = list(prog.active_accessories(catalog_map=catalog))
            target_item = catalog.get(acc_id)
            replaced_labels: list[str] = []
            if target_item is not None and acc_id not in before:
                for prev_id in before:
                    prev_item = catalog.get(prev_id)
                    if prev_item is not None and prev_item.slot == target_item.slot:
                        replaced_labels.append(prev_item.label)
            self.manager.toggle_affection_accessory(self.slug, acc_id)
            if replaced_labels and target_item is not None:
                slot_cn = _SLOT_LABELS.get(target_item.slot, target_item.slot)
                msg = f"↔ 「{target_item.label}」已替换同槽位「{replaced_labels[0]}」（{slot_cn}互斥）"
                self._recent_conflict_msg = msg
                self.conflict_hint_lbl.setText(msg)
            else:
                self._recent_conflict_msg = ""
            self.sync_from_profile()
        finally:
            self._suppress_outside_close = False
            if sb is not None:
                sb.setValue(min(saved_scroll, sb.maximum()))

    def _on_mesh_toggle_clicked(self, mesh_id: str) -> None:
        sb = self.scroll_area.verticalScrollBar()
        saved_scroll = sb.value() if sb is not None else 0
        self._suppress_outside_close = True
        try:
            self.manager.toggle_character_mesh(self.slug, mesh_id)
            self.sync_from_profile()
        finally:
            self._suppress_outside_close = False
            if sb is not None:
                sb.setValue(min(saved_scroll, sb.maximum()))

    def _on_legacy_costume_clicked(self, item: object) -> None:
        sb = self.scroll_area.verticalScrollBar()
        saved_scroll = sb.value() if sb is not None else 0
        self._suppress_outside_close = True
        try:
            self.pet_window.toggle_wardrobe(item)  # type: ignore[arg-type]
            self.sync_from_profile()
        finally:
            self._suppress_outside_close = False
            if sb is not None:
                sb.setValue(min(saved_scroll, sb.maximum()))

    def _on_clear_accessories(self) -> None:
        sb = self.scroll_area.verticalScrollBar()
        saved_scroll = sb.value() if sb is not None else 0
        self._suppress_outside_close = True
        try:
            prog = self.manager.profile.for_character(self.slug)
            catalog = character_all_accessories(self.pet_window.config)
            for aid in list(prog.active_accessories(catalog_map=catalog)):
                self.manager.toggle_affection_accessory(self.slug, aid, equipped=False)
            if getattr(self.pet_window, "_accessories", ()):
                self.pet_window.clear_wardrobe()
            self.sync_from_profile()
        finally:
            self._suppress_outside_close = False
            if sb is not None:
                sb.setValue(min(saved_scroll, sb.maximum()))

    # ------------------------------------------------------------------
    # multi-monitor smart positioning
    # ------------------------------------------------------------------
    def _target_screen_avail(self) -> QRect:
        pet_rect = compute_pet_visual_rect(self.pet_window)
        screen = QGuiApplication.screenAt(pet_rect.center())
        if screen is None:
            screen = self.pet_window.screen()
        if screen is None:
            screen = QGuiApplication.primaryScreen()
        if screen is None:
            return QRect(0, 0, 1280, 720)
        return screen.availableGeometry()

    def _fit_height_to_screen(self) -> None:
        avail = self._target_screen_avail()
        max_h = max(240, min(468, avail.height() - 28))
        content_w = self.scroll_area.widget()
        hint_h = 360
        if content_w is not None:
            hint_h = content_w.sizeHint().height() + 106
        target_h = max(220, min(max_h, hint_h))
        self.resize(self.width(), target_h)

    def position_near_pet(self) -> None:
        pet_rect = compute_pet_visual_rect(self.pet_window)
        avail = self._target_screen_avail()
        pos = compute_wardrobe_geometry(pet_rect, self.size(), avail, gap=14, margin=8)
        self.move(pos)

    # ------------------------------------------------------------------
    # dismiss behavior: 完成 / Esc / outside click ONLY
    # ------------------------------------------------------------------
    def _install_outside_filter(self) -> None:
        app = QApplication.instance()
        if app is not None and not self._app_filter_installed:
            app.installEventFilter(self)
            self._app_filter_installed = True

    def _remove_outside_filter(self) -> None:
        app = QApplication.instance()
        if app is not None and self._app_filter_installed:
            app.removeEventFilter(self)
            self._app_filter_installed = False

    def showEvent(self, event) -> None:  # noqa: N802, ANN001
        super().showEvent(event)
        self._install_outside_filter()

    def hideEvent(self, event) -> None:  # noqa: N802, ANN001
        self._remove_outside_filter()
        super().hideEvent(event)

    def closeEvent(self, event) -> None:  # noqa: N802, ANN001
        self._remove_outside_filter()
        super().closeEvent(event)
        self.closed.emit()

    def keyPressEvent(self, event: QKeyEvent | None) -> None:  # noqa: N802
        if event is not None and event.key() == Qt.Key.Key_Escape:
            event.accept()
            self.close()
            return
        super().keyPressEvent(event)

    def changeEvent(self, event: QEvent | None) -> None:  # noqa: N802
        if event is not None:
            etype = event.type()
            if etype == QEvent.Type.WindowActivate:
                self._was_activated = True
            elif (
                etype == QEvent.Type.WindowDeactivate
                and self._was_activated
                and self.isVisible()
                and not self._suppress_outside_close
            ):
                # Close only when focus genuinely moved outside the app and cursor is outside this panel
                if QApplication.activeWindow() is None and not self.frameGeometry().contains(
                    QCursor.pos()
                ):
                    self.close()
        super().changeEvent(event)

    def eventFilter(self, watched: QObject | None, event: QEvent | None) -> bool:  # noqa: N802
        if (
            event is not None
            and event.type() == QEvent.Type.MouseButtonPress
            and self.isVisible()
            and not self._suppress_outside_close
        ):
            if isinstance(watched, QWidget) and (watched is self or self.isAncestorOf(watched)):
                return False
            if isinstance(event, QMouseEvent):
                gpos = event.globalPosition().toPoint()
            else:
                gpos = QCursor.pos()
            if not self.frameGeometry().contains(gpos):
                self.close()
        return False
