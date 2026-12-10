"""Compatibility facade re-exporting Deskling dialogs from ``petapp.dialogs``."""

from __future__ import annotations

from .dialogs import (
    ABOUT_HTML,
    AboutDialog,
    CC0ModelStoreDialog,
    CharacterEditDialog,
    CharacterImportDialog,
    CharacterImportInfo,
    EditCharacterDialog,
    ImportCharacterDialog,
    SettingsDialog,
)

__all__ = [
    "ABOUT_HTML",
    "AboutDialog",
    "CC0ModelStoreDialog",
    "CharacterEditDialog",
    "CharacterImportDialog",
    "CharacterImportInfo",
    "EditCharacterDialog",
    "ImportCharacterDialog",
    "SettingsDialog",
]
