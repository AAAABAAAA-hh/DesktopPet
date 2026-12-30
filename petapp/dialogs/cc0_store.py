"""Online & curated CC0 3D VRM model browser dialog."""

from __future__ import annotations

import hashlib
import logging
import os
import tempfile
from pathlib import Path

from PyQt6.QtCore import QSize, Qt, QThread, pyqtSignal
from PyQt6.QtGui import QFont, QIcon, QPixmap
from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .. import animal_catalog, cloud_ai, net, paths
from ..theme import font
from .task_runner import TaskManager

log = logging.getLogger(__name__)

_MAX_THUMB_BYTES = 2_500_000


class DiskThumbCache:
    """Bounded, path-safe LRU disk cache for CC0 model store thumbnails."""

    def __init__(
        self,
        cache_dir: Path | None = None,
        *,
        max_files: int = 400,
        max_bytes: int = 64 * 1024 * 1024,
    ) -> None:
        self.cache_dir = Path(cache_dir) if cache_dir is not None else paths.CC0_THUMBS_CACHE_DIR
        self.max_files = max(1, int(max_files))
        self.max_bytes = max(64 * 1024, int(max_bytes))

    def cache_path(self, entry_id: str, url: str = "") -> Path:
        """Build a collision-free, traversal-proof cache file path."""

        prefix = net.sanitize_id(entry_id or "thumb", fallback="thumb")[:32]
        digest = hashlib.sha256(f"{entry_id}\n{url}".encode("utf-8", errors="ignore")).hexdigest()[:16]
        filename = f"{prefix}_{digest}.img"
        root = self.cache_dir.resolve()
        candidate = (root / filename).resolve()
        if not candidate.is_relative_to(root):
            raise ValueError(f"非法的缓存路径：{entry_id}")
        return candidate

    def get_bytes(self, entry_id: str, url: str = "") -> bytes | None:
        if not self.cache_dir.is_dir():
            return None
        try:
            fp = self.cache_path(entry_id, url)
            if not fp.is_file():
                return None
            st = fp.stat()
            if st.st_size <= 0 or st.st_size > _MAX_THUMB_BYTES:
                fp.unlink(missing_ok=True)
                return None
            data = fp.read_bytes()
            try:
                os.utime(fp, None)
            except OSError:
                pass
            return data
        except OSError:
            return None

    def put_bytes(self, entry_id: str, url: str, data: bytes) -> Path | None:
        if not data or len(data) > _MAX_THUMB_BYTES:
            return None
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            target = self.cache_path(entry_id, url)
            fd, tmp_name = tempfile.mkstemp(prefix=".thumb_", suffix=".tmp", dir=str(self.cache_dir))
            tmp_path = Path(tmp_name)
            try:
                with os.fdopen(fd, "wb") as fh:
                    fh.write(data)
                os.replace(str(tmp_path), str(target))
            except Exception:
                tmp_path.unlink(missing_ok=True)
                raise
            self._enforce_limits()
            return target
        except OSError as exc:
            log.debug("写入 CC0 缩略图缓存失败 (%s): %s", entry_id, exc)
            return None

    def _enforce_limits(self) -> None:
        try:
            entries: list[tuple[float, int, Path]] = []
            total_bytes = 0
            for item in self.cache_dir.iterdir():
                if not item.is_file() or item.suffix != ".img":
                    continue
                try:
                    st = item.stat()
                except OSError:
                    continue
                entries.append((st.st_mtime, st.st_size, item))
                total_bytes += st.st_size
            if len(entries) <= self.max_files and total_bytes <= self.max_bytes:
                return
            entries.sort(key=lambda rec: rec[0])
            count = len(entries)
            for _mtime, size, path in entries:
                if count <= self.max_files and total_bytes <= self.max_bytes:
                    break
                try:
                    path.unlink(missing_ok=True)
                    count -= 1
                    total_bytes = max(0, total_bytes - size)
                except OSError:
                    continue
        except OSError:
            return


class _ThumbWorker(QThread):
    loaded = pyqtSignal(int, str, str, bytes)

    def __init__(self, jobs: list[tuple[int, str, str]]) -> None:
        super().__init__(None)
        self._jobs = list(jobs)

    def run(self) -> None:
        for row_idx, eid, url in self._jobs:
            if self.isInterruptionRequested():
                return
            try:
                data = net.fetch_bytes(url, timeout=12.0, max_bytes=_MAX_THUMB_BYTES)
                if data and not self.isInterruptionRequested():
                    self.loaded.emit(row_idx, eid, url, data)
            except Exception:
                continue


class CC0ModelStoreDialog(QDialog):
    """Browse curated + 300+ online CC0 open-source 3D VRM models on demand."""

    PAGE_SIZE = 24

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        thumb_cache_dir: Path | None = None,
        initial_source: str = "curated",
    ) -> None:
        super().__init__(parent)
        self._curated: list[dict[str, str]] = [dict(x) for x in cloud_ai.CC0_VRM_CATALOG]
        self._animals: list[dict[str, str]] = animal_catalog.list_cc0_animal_store_entries()
        self._online: list[dict[str, str]] = []
        self._mint_chars: list[dict[str, str]] = []
        self._online_loaded = False
        self._online_attempted = False
        self._online_fetching = False
        self._mint_chars_loaded = False
        self._mint_chars_fetching = False
        self._filtered: list[dict[str, str]] = list(self._curated)
        self._page = 0
        self._preview_dir = paths.ASSETS_DIR / "cc0_previews"
        self._disk_cache = DiskThumbCache(thumb_cache_dir)
        self._thumb_cache: dict[str, QPixmap] = {}
        self._tasks = TaskManager()
        self._active_thumb_worker: _ThumbWorker | None = None

        self.setWindowTitle("桌面宠物 · 在线免费 CC0 3D 模型库（免版权直搜直添）")
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self.setMinimumSize(860, 620)
        self.setStyleSheet("QLabel { background: transparent; }")

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 16)
        root.setSpacing(10)

        top_row = QHBoxLayout()
        title = QLabel("🌐 在线搜索免费 CC0 3D 模型（免版权 · 一键直添）")
        title.setFont(font(14.5, QFont.Weight.Black))
        title.setStyleSheet("color:#1E2235;")
        top_row.addWidget(title)
        top_row.addStretch(1)
        self._load_online_btn = QPushButton("🌐 联网加载全部 300+ VRM")
        self._load_online_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._load_online_btn.clicked.connect(self._on_fetch_online)
        top_row.addWidget(self._load_online_btn)
        root.addLayout(top_row)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self._source_combo = QComboBox()
        self._source_combo.addItem(f"✨ 精选二次元 VRM（{len(self._curated)} 个）", "curated")
        self._source_combo.addItem("🌐 全部开源 VRM 人物（含联网 300+）", "all")
        self._source_combo.addItem(f"🐾 3D 动物/海洋/恐龙（{len(self._animals)} 个 CC0）", "animals")
        self._source_combo.addItem("🎭 联网 1,550+ CC0 3D 角色", "mint_chars")
        self._source_combo.setFont(font(9.2))
        self._source_combo.currentIndexChanged.connect(self._apply_filter)
        bar.addWidget(self._source_combo)

        self._search_edit = QLineEdit()
        self._search_edit.setPlaceholderText("中英文直搜：柯基 / 水豚 / 企鹅 / 海豚 / 霸王龙 / 猫头鹰 / 少女 / 骑士…")
        self._search_edit.setFont(font(9.5))
        self._search_edit.textChanged.connect(self._apply_filter)
        bar.addWidget(self._search_edit, 1)

        self._net_status = QLabel("严格限定 CC0 开源免版权 · 按需拉取")
        self._net_status.setObjectName("muted")
        self._net_status.setFont(font(8.8))
        bar.addWidget(self._net_status)
        root.addLayout(bar)

        body = QHBoxLayout()
        body.setSpacing(14)

        left_col = QVBoxLayout()
        left_col.setSpacing(8)
        self._list = QListWidget()
        self._list.setViewMode(QListWidget.ViewMode.IconMode)
        self._list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self._list.setMovement(QListWidget.Movement.Static)
        self._list.setWrapping(True)
        self._list.setWordWrap(True)
        self._list.setIconSize(QSize(100, 100))
        self._list.setGridSize(QSize(130, 146))
        self._list.setSpacing(8)
        self._list.setFont(font(9.0, QFont.Weight.DemiBold))
        left_col.addWidget(self._list, 1)

        pager = QHBoxLayout()
        self._prev_btn = QPushButton("◀ 上一页")
        self._prev_btn.clicked.connect(lambda: self._goto_page(self._page - 1))
        self._page_label = QLabel("第 1 / 1 页")
        self._page_label.setObjectName("muted")
        self._page_label.setFont(font(9))
        self._next_btn = QPushButton("下一页 ▶")
        self._next_btn.clicked.connect(lambda: self._goto_page(self._page + 1))
        pager.addWidget(self._prev_btn)
        pager.addStretch(1)
        pager.addWidget(self._page_label)
        pager.addStretch(1)
        pager.addWidget(self._next_btn)
        left_col.addLayout(pager)
        body.addLayout(left_col, 3)

        detail_card = QFrame()
        detail_card.setObjectName("importFormCard")
        detail_card.setFixedWidth(250)
        detail = QVBoxLayout(detail_card)
        detail.setContentsMargins(16, 16, 16, 16)
        detail.setSpacing(10)

        self._big_preview = QLabel()
        self._big_preview.setObjectName("importPreviewFrame")
        self._big_preview.setFixedSize(214, 214)
        self._big_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        detail.addWidget(self._big_preview, 0, Qt.AlignmentFlag.AlignHCenter)

        self._style_label = QLabel("")
        self._style_label.setObjectName("muted")
        self._style_label.setFont(font(8.8))
        self._style_label.setWordWrap(True)
        detail.addWidget(self._style_label)

        name_lbl = QLabel("角色名称")
        name_lbl.setFont(font(9.2, QFont.Weight.DemiBold))
        self._name_edit = QLineEdit()
        self._name_edit.setMaxLength(24)
        self._name_edit.setFont(font(9.8))
        detail.addWidget(name_lbl)
        detail.addWidget(self._name_edit)

        sub_lbl = QLabel("头衔 / 简介")
        sub_lbl.setFont(font(9.2, QFont.Weight.DemiBold))
        self._sub_edit = QLineEdit()
        self._sub_edit.setMaxLength(60)
        self._sub_edit.setFont(font(9.8))
        detail.addWidget(sub_lbl)
        detail.addWidget(self._sub_edit)
        detail.addStretch(1)
        body.addWidget(detail_card, 0)

        root.addLayout(body, 1)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        self._ok_btn = QPushButton("✨ 一键添加到桌面（免手动下载）")
        self._ok_btn.setObjectName("primary")
        self._ok_btn.setDefault(True)
        self._ok_btn.clicked.connect(self._submit)
        buttons.addWidget(cancel)
        buttons.addWidget(self._ok_btn)
        root.addLayout(buttons)

        self._list.currentRowChanged.connect(self._sync_selection)
        self._name_edit.textChanged.connect(
            lambda text: self._ok_btn.setEnabled(bool(text.strip()) and self._current_entry() is not None)
        )
        init_idx = self._source_combo.findData(initial_source)
        if init_idx >= 0:
            self._source_combo.blockSignals(True)
            self._source_combo.setCurrentIndex(init_idx)
            self._source_combo.blockSignals(False)
        self._apply_filter()

    def _current_page_items(self) -> list[dict[str, str]]:
        start = self._page * self.PAGE_SIZE
        return self._filtered[start : start + self.PAGE_SIZE]

    def _current_entry(self) -> dict[str, str] | None:
        items = self._current_page_items()
        row = self._list.currentRow()
        if 0 <= row < len(items):
            return items[row]
        return None

    def _local_pixmap(self, entry: dict[str, str]) -> QPixmap:
        eid = entry["id"]
        if eid in self._thumb_cache:
            return self._thumb_cache[eid]
        preview_path = self._preview_dir / f"{eid}.png"
        if preview_path.is_file():
            pix = QPixmap(str(preview_path))
            if not pix.isNull():
                self._thumb_cache[eid] = pix
                return pix
        thumb_url = entry.get("thumbnail_url", "")
        cached_bytes = self._disk_cache.get_bytes(eid, thumb_url)
        if cached_bytes:
            pix = QPixmap()
            if pix.loadFromData(cached_bytes):
                self._thumb_cache[eid] = pix
                return pix
        return QPixmap()

    def _apply_filter(self) -> None:
        src = self._source_combo.currentData()
        if src == "all" and not self._online_loaded and not self._online_attempted and not self._online_fetching:
            self._on_fetch_online()
            return
        if src == "mint_chars" and not self._mint_chars_loaded and not self._mint_chars_fetching:
            self._on_fetch_mint_chars()
            return
        if src == "animals":
            pool = self._animals
        elif src == "mint_chars":
            pool = self._mint_chars
        elif src == "all":
            pool = self._curated + self._online
        else:
            pool = self._curated
        q = self._search_edit.text().strip().lower()
        if q:
            terms = animal_catalog.expand_bilingual_query(q)
            matched: list[dict[str, str]] = []
            for it in pool:
                hay = (
                    f"{it.get('name', '')} {it.get('style', '')} "
                    f"{it.get('subtitle', '')} {it.get('search_tags', '')}"
                ).lower()
                if q in hay or any(tok in hay for tok in terms):
                    matched.append(it)
            self._filtered = matched
        else:
            self._filtered = list(pool)
        self._page = 0
        self._render_page()

    def _goto_page(self, page: int) -> None:
        total_pages = max(1, (len(self._filtered) + self.PAGE_SIZE - 1) // self.PAGE_SIZE)
        self._page = max(0, min(total_pages - 1, page))
        self._render_page()

    def _render_page(self) -> None:
        self._list.clear()
        page_items = self._current_page_items()
        need_thumbs: list[tuple[int, str, str]] = []
        for idx, item in enumerate(page_items):
            pix = self._local_pixmap(item)
            icon = QIcon(pix) if not pix.isNull() else QIcon()
            entry_item = QListWidgetItem(icon, f"{item['name']}\n{item['size']}")
            entry_item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
            entry_item.setToolTip(f"{item['name']} · {item['style']} ({item['license']})")
            self._list.addItem(entry_item)
            if pix.isNull() and item.get("thumbnail_url"):
                need_thumbs.append((idx, item["id"], item["thumbnail_url"]))

        total_pages = max(1, (len(self._filtered) + self.PAGE_SIZE - 1) // self.PAGE_SIZE)
        self._page_label.setText(f"第 {self._page + 1} / {total_pages} 页（共 {len(self._filtered)} 个）")
        self._prev_btn.setEnabled(self._page > 0)
        self._next_btn.setEnabled(self._page + 1 < total_pages)
        if page_items:
            self._list.setCurrentRow(0)
            self._sync_selection(0)
        else:
            self._big_preview.setPixmap(QPixmap())
            self._big_preview.setText("无匹配结果")
            self._style_label.setText("")
            self._ok_btn.setEnabled(False)

        if need_thumbs:
            self._load_thumbs_async(need_thumbs)

    def _load_thumbs_async(self, jobs: list[tuple[int, str, str]]) -> None:
        page_token = (self._page, len(self._filtered), self._search_edit.text())

        if self._active_thumb_worker is not None:
            self._tasks.cancel(self._active_thumb_worker)
            self._active_thumb_worker = None

        worker = _ThumbWorker(jobs)
        self._tasks.register(worker)
        self._active_thumb_worker = worker

        def _on_thumb(row_idx: int, eid: str, url: str, data: bytes) -> None:
            if self._tasks.cancelled:
                return
            pix = QPixmap()
            if not pix.loadFromData(data):
                return
            self._thumb_cache[eid] = pix
            self._disk_cache.put_bytes(eid, url, data)
            if (self._page, len(self._filtered), self._search_edit.text()) != page_token:
                return
            item = self._list.item(row_idx)
            if item is not None:
                item.setIcon(QIcon(pix))
            # Only refresh preview image — never overwrite user's edited name/subtitle!
            if row_idx == self._list.currentRow():
                entry = self._current_entry()
                if entry is not None and entry.get("id") == eid:
                    self._update_big_preview(entry)

        def _clear_ref(w: _ThumbWorker = worker) -> None:
            if self._active_thumb_worker is w:
                self._active_thumb_worker = None

        worker.loaded.connect(_on_thumb)
        worker.finished.connect(_clear_ref)
        worker.start()

    def _on_fetch_online(self) -> None:
        if self._online_fetching:
            return
        self._online_fetching = True
        self._online_attempted = True
        self._load_online_btn.setEnabled(False)
        self._net_status.setText("正在联网拉取 300+ 开源模型列表…")

        def _work(_progress, _is_cancelled) -> list[dict[str, str]]:
            return cloud_ai.fetch_online_cc0_catalog()

        def _on_done(ok: bool, items: object, err: str) -> None:
            self._online_fetching = False
            self._load_online_btn.setEnabled(True)
            if ok and isinstance(items, list):
                self._online = items
                self._online_loaded = True
                if items:
                    self._net_status.setText(f"已联网加载 {len(items)} 个开源 CC0 模型")
                else:
                    self._net_status.setText("在线目录暂无新增条目（显示本地精选）")
                self._source_combo.blockSignals(True)
                all_idx = self._source_combo.findData("all")
                if all_idx >= 0:
                    self._source_combo.setCurrentIndex(all_idx)
                self._source_combo.blockSignals(False)
                self._apply_filter()
            else:
                self._net_status.setText("联网失败（可继续用本地精选或点右上角重试）")
                QMessageBox.warning(self, "联网加载失败", err)

        self._tasks.run(_work, on_done=_on_done)

    def _on_fetch_mint_chars(self) -> None:
        if self._mint_chars_fetching:
            return
        self._mint_chars_fetching = True
        self._net_status.setText("正在联网加载 1,550+ CC0 3D 角色目录…")

        def _work(_progress, _is_cancelled) -> list[dict[str, str]]:
            return animal_catalog.fetch_online_cc0_characters_catalog()

        def _on_done(ok: bool, items: object, err: str) -> None:
            self._mint_chars_fetching = False
            if ok and isinstance(items, list):
                self._mint_chars = items
                self._mint_chars_loaded = True
                self._net_status.setText(f"已加载 {len(items)} 个 CC0 免版权 3D 角色")
                self._apply_filter()
            else:
                self._net_status.setText("加载在线角色目录失败（可切换其他分类或重试）")
                QMessageBox.warning(self, "联网加载失败", err)

        self._tasks.run(_work, on_done=_on_done)

    def done(self, result: int) -> None:
        self._tasks.cancel_all(wait_ms=1500)
        self._active_thumb_worker = None
        super().done(result)

    def closeEvent(self, event) -> None:  # noqa: N802, ANN001
        self._tasks.cancel_all(wait_ms=1500)
        self._active_thumb_worker = None
        super().closeEvent(event)

    def _update_big_preview(self, entry: dict[str, str]) -> None:
        pix = self._local_pixmap(entry)
        if not pix.isNull():
            self._big_preview.setPixmap(
                pix.scaled(
                    204,
                    204,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
        else:
            self._big_preview.setPixmap(QPixmap())
            self._big_preview.setText(f"{entry['name']}\n(预览图加载中…)")

    def _sync_selection(self, row: int) -> None:
        _ = row
        entry = self._current_entry()
        if entry is None:
            return
        self._name_edit.setText(entry["name"])
        self._sub_edit.setText(entry["subtitle"])
        self._style_label.setText(f"{entry['style']}\n协议：{entry['license']} 开源免费 · {entry['size']}")
        self._update_big_preview(entry)
        self._ok_btn.setEnabled(bool(self._name_edit.text().strip()))

    def _submit(self) -> None:
        if not self._name_edit.text().strip() or self._current_entry() is None:
            self._name_edit.setFocus()
            return
        self.accept()

    def selected_entry(self) -> dict[str, str] | None:
        """Return full metadata of the selected CC0 model (VRM or GLB) with user edits."""

        entry = self._current_entry()
        if entry is None:
            return None
        out = dict(entry)
        out["name"] = self._name_edit.text().strip() or entry["name"]
        out["subtitle"] = self._sub_edit.text().strip() or entry["subtitle"]
        out.setdefault("format", "vrm")
        out.setdefault("category", "human")
        return out

    def selected_choice(self) -> tuple[str, str, str, str] | None:
        entry = self.selected_entry()
        if entry is None:
            return None
        return entry["id"], entry["url"], entry["name"], entry["subtitle"]
