"""Modular Qt dialog suite for Deskling."""

from __future__ import annotations

from .about import ABOUT_HTML, AboutDialog
from .cc0_store import CC0ModelStoreDialog
from .chat_dialog import PetChatDialog
from .face_rig_dialog import FaceRigCalibrationDialog
from .import_dialog import (
    CharacterEditDialog,
    CharacterImportDialog,
    CharacterImportInfo,
    EditCharacterDialog,
    ImportCharacterDialog,
)
from .motion_library import ANIMATION_SLOTS, MotionLibraryPage
from .settings import SettingsDialog
from .task_runner import BackgroundTask, TaskManager
from .wardrobe_popup import WardrobePopup
from .welcome_dialog import FirstRunSetupDialog, WelcomeChoices

__all__ = [
    "ABOUT_HTML",
    "ANIMATION_SLOTS",
    "AboutDialog",
    "BackgroundTask",
    "CC0ModelStoreDialog",
    "CharacterEditDialog",
    "CharacterImportDialog",
    "CharacterImportInfo",
    "EditCharacterDialog",
    "FaceRigCalibrationDialog",
    "FirstRunSetupDialog",
    "ImportCharacterDialog",
    "MotionLibraryPage",
    "PetChatDialog",
    "SettingsDialog",
    "TaskManager",
    "WardrobePopup",
    "WelcomeChoices",
]
