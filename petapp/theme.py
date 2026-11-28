"""Shared visual language: fonts, colours and modern QSS."""

from __future__ import annotations

from PyQt6.QtGui import QColor, QFont, QFontDatabase
from PyQt6.QtWidgets import QApplication

INK = "#1E2235"
MUTED = "#6E7691"
PAPER = "#FFFFFF"
CREAM = "#F3F5FC"
LINE = "#E3E7F4"
ACCENT = "#6D5DF6"
ACCENT_HOVER = "#7E70FF"
ACCENT_SOFT = "#F0EEFF"
WARM = "#FFB86B"
DANGER = "#E5485D"
FONT_STACK = ["Microsoft YaHei UI", "Microsoft YaHei", "PingFang SC", "Segoe UI", "sans-serif"]
EMOJI_STACK = ["Segoe UI Emoji", "Apple Color Emoji", "Noto Color Emoji", "Segoe UI Symbol"]


def pick_font_family() -> str:
    available = set(QFontDatabase.families())
    for family in FONT_STACK:
        if family in available:
            return family
    return QApplication.font().family()


def pick_emoji_family() -> str:
    available = set(QFontDatabase.families())
    for family in EMOJI_STACK:
        if family in available:
            return family
    return pick_font_family()


def font(size: float = 10.0, weight: QFont.Weight = QFont.Weight.Normal, italic: bool = False) -> QFont:
    f = QFont(pick_font_family(), int(size))
    f.setWeight(weight)
    f.setItalic(italic)
    f.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    return f


def emoji_font(pixel_size: int) -> QFont:
    """A font with colour emoji support, sized in device-independent pixels."""

    f = QFont(pick_emoji_family())
    f.setPixelSize(max(8, int(pixel_size)))
    f.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    return f


def color(value: str, alpha: int | None = None) -> QColor:
    c = QColor(value)
    if alpha is not None:
        c.setAlpha(alpha)
    return c


APP_QSS = f"""
QMenu {{
    background: {PAPER};
    border: 1px solid {LINE};
    border-radius: 14px;
    padding: 8px;
    color: {INK};
}}
QMenu::item {{
    padding: 7px 26px 7px 28px;
    border-radius: 8px;
    min-width: 176px;
}}
QMenu::item:selected {{
    background: {ACCENT_SOFT};
    color: {ACCENT};
}}
QMenu::item:disabled {{
    color: {MUTED};
    background: transparent;
}}
QMenu::separator {{
    height: 1px;
    background: {LINE};
    margin: 6px 10px;
}}
QMenu::icon {{
    padding-left: 8px;
}}
QMenu::indicator {{
    width: 14px;
    height: 14px;
    border-radius: 4px;
    border: 1.5px solid #C8CFE5;
    background: #FFFFFF;
    margin-left: 8px;
}}
QMenu::indicator:checked {{
    background: {ACCENT};
    border: 1.5px solid {ACCENT};
}}

QDialog {{
    background: {CREAM};
}}
QToolTip {{
    background: #23273A;
    color: #F8FAFF;
    border: 1px solid #353B56;
    border-radius: 8px;
    padding: 6px 10px;
}}
QPushButton {{
    background: {PAPER};
    color: {INK};
    border: 1px solid {LINE};
    border-radius: 10px;
    padding: 8px 16px;
    font-weight: 500;
}}
QPushButton:hover {{
    background: #F8F9FF;
    border-color: #C7CEEA;
}}
QPushButton:pressed {{
    background: #EEF1FB;
}}
QPushButton#primary {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #6D5DF6, stop:1 #8B6BF7);
    color: #FFFFFF;
    border: none;
    border-radius: 10px;
    padding: 9px 22px;
    font-weight: 600;
}}
QPushButton#primary:hover {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #7B6CFF, stop:1 #9A7CFF);
}}
QPushButton#primary:pressed {{
    background: #5C4CE4;
}}
QPushButton#primary:disabled {{
    background: #C9CDE0;
    color: #F4F6FC;
}}

QLineEdit, QComboBox, QSpinBox {{
    background: #F9FAFE;
    color: {INK};
    border: 1.5px solid #DCE1F2;
    border-radius: 10px;
    padding: 7px 12px;
    min-height: 20px;
}}
QLineEdit:hover, QComboBox:hover, QSpinBox:hover {{
    border-color: #BCC4E4;
    background: #FFFFFF;
}}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus {{
    border-color: {ACCENT};
    background: #FFFFFF;
}}
QComboBox::drop-down {{
    border: none;
    width: 28px;
}}
QComboBox QAbstractItemView {{
    background: #FFFFFF;
    color: {INK};
    border: 1px solid {LINE};
    border-radius: 10px;
    padding: 4px;
    selection-background-color: {ACCENT_SOFT};
    selection-color: {ACCENT};
    outline: 0;
}}

QLabel {{
    color: {INK};
}}
QScrollArea {{
    border: none;
    background: transparent;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 8px;
    margin: 4px 2px;
}}
QScrollBar::handle:vertical {{
    background: #CFD5EA;
    border-radius: 4px;
    min-height: 28px;
}}
QScrollBar::handle:vertical:hover {{
    background: #B4BCDC;
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}
QScrollBar:horizontal {{
    background: transparent;
    height: 8px;
    margin: 2px 4px;
}}
QScrollBar::handle:horizontal {{
    background: #CFD5EA;
    border-radius: 4px;
    min-width: 30px;
}}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
    width: 0px;
}}

QFrame#settingsHeaderCard {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #FFFFFF, stop:1 #F8F6FF);
    border: 1px solid #E3E6F5;
    border-radius: 18px;
}}
QLabel#headerAvatarFrame {{
    background: #F2F0FF;
    border: 2px solid #DED8FF;
    border-radius: 18px;
}}
QLabel#versionBadge {{
    background: #F0EEFF;
    color: {ACCENT};
    border-radius: 10px;
    padding: 3px 10px;
    font-weight: 600;
}}
QLabel#statusPill {{
    background: #F4F6FC;
    color: {MUTED};
    border: 1px solid #E5E9F6;
    border-radius: 9px;
    padding: 3px 10px;
}}

QFrame#settingsSidebar {{
    background: {PAPER};
    border: 1px solid #E4E8F5;
    border-radius: 18px;
}}
QFrame#settingsSection {{
    background: {PAPER};
    border: 1px solid #E4E8F5;
    border-radius: 18px;
}}
QFrame#importFormCard {{
    background: {PAPER};
    border: 1px solid #E4E8F5;
    border-radius: 16px;
}}
QLabel#importPreviewFrame {{
    background: #F3F1FF;
    border: 2px solid #DCD6FF;
    border-radius: 18px;
}}
QLabel#importTipBanner {{
    background: #F4F2FF;
    color: #5446B8;
    border: 1px solid #E2DCFF;
    border-radius: 10px;
    padding: 8px 12px;
}}

QScrollArea#cardScroll, QWidget#cardsHost, QScrollArea#settingsPage, QWidget#settingsPageBody {{
    border: none;
    background: transparent;
}}

QListWidget#settingsNav {{
    background: transparent;
    border: none;
    outline: 0;
    padding: 6px;
}}
QListWidget#settingsNav::item {{
    height: 44px;
    padding-left: 14px;
    margin: 3px 2px;
    border-radius: 12px;
    color: #5C6480;
    font-weight: 500;
}}
QListWidget#settingsNav::item:hover {{
    background: #F5F6FC;
    color: {INK};
}}
QListWidget#settingsNav::item:selected {{
    background: {ACCENT_SOFT};
    color: {ACCENT};
    font-weight: 700;
}}

QFrame#settingsDivider {{
    color: #EBEEF8;
    background: #EBEEF8;
    border: none;
    max-height: 1px;
}}

QToolButton#characterCard {{
    background: #FAFBFD;
    border: 1.5px solid #E6EAF6;
    border-radius: 16px;
    padding: 10px 8px 8px 8px;
    color: #363C54;
}}
QToolButton#characterCard:hover {{
    background: #F5F4FF;
    border-color: #C7BFFB;
}}
QToolButton#characterCard:checked {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #F4F1FF, stop:1 #ECE8FF);
    border: 2px solid {ACCENT};
    color: {INK};
}}

QToolButton#deleteCharacterCard {{
    background: rgba(255, 255, 255, 0.85);
    border: 1px solid #E5E8F4;
    border-radius: 10px;
    color: #939BB5;
    font-size: 10px;
    padding: 0px;
}}
QToolButton#deleteCharacterCard:hover {{
    background: #FFE8EC;
    border-color: #FBC4CE;
    color: {DANGER};
}}
QToolButton#deleteCharacterCard:disabled {{
    color: #B4BBD0;
    background: transparent;
    border: none;
}}

QToolButton#importCard {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #FAF8FF, stop:1 #F2EEFF);
    border: 1.5px dashed #B4A8FB;
    border-radius: 16px;
    color: {ACCENT};
    padding: 8px;
}}
QToolButton#importCard:hover {{
    background: #ECE7FF;
    border: 1.5px solid {ACCENT};
}}

QCheckBox {{
    color: {INK};
    spacing: 10px;
    font-weight: 500;
}}
QCheckBox::indicator {{
    width: 18px;
    height: 18px;
    border-radius: 6px;
    border: 1.5px solid #C6CEE4;
    background: #FFFFFF;
}}
QCheckBox::indicator:hover {{
    border-color: {ACCENT};
}}
QCheckBox::indicator:checked {{
    background: {ACCENT};
    border: 1.5px solid {ACCENT};
}}

QSlider::groove:horizontal {{
    height: 7px;
    background: #E6E9F6;
    border-radius: 3.5px;
}}
QSlider::sub-page:horizontal {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #6D5DF6, stop:1 #9A7BFF);
    border-radius: 3.5px;
}}
QSlider::handle:horizontal {{
    background: #FFFFFF;
    border: 2.5px solid {ACCENT};
    width: 16px;
    height: 16px;
    margin: -6px 0;
    border-radius: 10px;
}}
QSlider::handle:horizontal:hover {{
    background: {ACCENT_SOFT};
}}
QSlider:disabled {{
    color: #C9BFB4;
}}
QLabel#muted {{
    color: {MUTED};
}}
QLabel#settingsTitle {{
    color: {INK};
}}
"""


def apply_app_style(app: QApplication) -> None:
    app.setStyleSheet(APP_QSS)
    app.setFont(font(10))
