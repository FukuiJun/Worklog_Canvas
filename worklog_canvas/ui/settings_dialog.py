"""設定画面: 表示名、データフォルダ、タイムラインの表示時間帯（Q-05）、カテゴリの管理画面への入口（仕様 5.2）。"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QVBoxLayout, QWidget,
)

from .. import __version__
from ..core import timeutil as tu
from ..core.models import ValidationError
from .category_manager import CategoryManagerDialog
from .state import AppState
from .widgets import error_label, iter_categories, show_error


class SettingsDialog(QDialog):
    def __init__(self, state: AppState, parent=None):
        super().__init__(parent)
        self.setWindowTitle("設定")
        self.state = state
        own = state.own_repo
        editable = not own.readonly

        form = QFormLayout()
        self.display_name = QLineEdit(own.profile.display_name)
        self.display_name.setMaxLength(20)
        self.display_name.setEnabled(editable)
        form.addRow("表示名", self.display_name)
        form.addRow("ユーザー名", QLabel(f"{own.username}（Windowsのユーザー名）"))
        form.addRow("バージョン", QLabel(__version__))

        folder_box = QWidget()
        fl = QHBoxLayout(folder_box)
        fl.setContentsMargins(0, 0, 0, 0)
        self.category_label = QLabel(str(state.folder.root))
        self.category_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.category_label.setWordWrap(True)
        btn_folder = QPushButton("変更…")
        btn_folder.clicked.connect(self._change_folder)
        fl.addWidget(self.category_label, 1)
        fl.addWidget(btn_folder)
        form.addRow("データフォルダ", folder_box)

        range_box = QWidget()
        rl = QHBoxLayout(range_box)
        rl.setContentsMargins(0, 0, 0, 0)
        self.start_hour, self.end_hour = QComboBox(), QComboBox()
        for h in range(0, 24):
            self.start_hour.addItem(f"{h}:00", h * 60)
        for h in range(1, 25):
            self.end_hour.addItem(f"{h}:00", h * 60)
        s, e = state.settings.view_range
        self.start_hour.setCurrentIndex(self.start_hour.findData(s))
        self.end_hour.setCurrentIndex(self.end_hour.findData(e))
        rl.addWidget(self.start_hour)
        rl.addWidget(QLabel("〜"))
        rl.addWidget(self.end_hour)
        rl.addStretch()
        form.addRow("タイムラインの表示時間帯", range_box)

        cat_group = QGroupBox("カテゴリ（全員共通）")
        cl = QHBoxLayout(cat_group)
        self.cat_summary = QLabel()
        self.cat_summary.setWordWrap(True)
        self.btn_categories = QPushButton("カテゴリの管理…")
        self.btn_categories.setProperty("accent", True)
        self.btn_categories.setToolTip("カテゴリと枝の追加・名前の変更・色・並べ替え・削除")
        self.btn_categories.clicked.connect(self.open_category_manager)
        cl.addWidget(self.cat_summary, 1)
        cl.addWidget(self.btn_categories)

        self.err = error_label()
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(cat_group)
        lay.addStretch()
        lay.addWidget(self.err)
        lay.addWidget(buttons)
        self.setMinimumWidth(620)
        self._show_category_summary()

    # --- カテゴリ ---
    def _show_category_summary(self) -> None:
        nodes = list(iter_categories(self.state.category_tree))
        cats = sum(1 for _p, d in nodes if d == 0)
        self.cat_summary.setText(f"カテゴリ {cats} 個・枝 {len(nodes) - cats} 個\n"
                                 "カテゴリから枝分かれさせて、タスクを製品・分野・工程などで分けられます。")

    def open_category_manager(self) -> None:
        CategoryManagerDialog(self.state, self).exec()
        self.state.reload_categories()
        self._show_category_summary()

    # --- データフォルダ ---
    def _change_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "データフォルダを選ぶ", str(self.state.folder.root))
        if not path or path == str(self.state.folder.root):
            return
        self.state.settings.data_folder = path
        try:
            self.state.settings.save()
        except OSError as e:
            show_error(self.err, f"設定を保存できませんでした: {e}")
            return
        self.category_label.setText(f"{path}\n（次回の起動から使います。今のデータはコピーされません）")

    # --- 保存 ---
    def _save(self) -> None:
        start, end = self.start_hour.currentData(), self.end_hour.currentData()
        if end <= start:
            show_error(self.err, "表示時間帯は、終わりを始まりより後にしてください")
            return
        own = self.state.own_repo
        name = self.display_name.text().strip()
        if not own.readonly and name != own.profile.display_name:
            try:
                own.set_display_name(name)
            except ValidationError as e:
                show_error(self.err, str(e))
                return
        st = self.state.settings
        st.view_start, st.view_end = tu.format_hhmm(start), tu.format_hhmm(end)
        try:
            st.save()
        except OSError:
            pass
        self.state.settings_changed.emit()
        self.accept()
