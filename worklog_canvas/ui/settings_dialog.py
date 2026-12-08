"""設定画面: 表示名、データフォルダ、タイムラインの表示時間帯（Q-05）、カテゴリの追加・変更・削除（仕様 5.2）。"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QColorDialog, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QInputDialog,
    QLabel, QLineEdit, QMessageBox, QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from .. import __version__
from ..core import timeutil as tu
from ..core.models import MAX_CATEGORY_DEPTH, ValidationError, category_label
from ..core.repository import CategoryInUseError
from .state import AppState
from .task_dialog import BranchDialog
from .widgets import color_icon, error_label, iter_categories, show_error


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
        cl = QVBoxLayout(cat_group)
        self.cat_list = QTreeWidget()  # カテゴリと、そこから枝分かれした枝（最大4段）
        self.cat_list.setHeaderHidden(True)
        self.cat_list.setMinimumHeight(150)  # 窓の高さに合わせて伸びる（狭い画面でもボタンと重ならない）
        cl.addWidget(self.cat_list)
        row = QHBoxLayout()
        self.btn_cat_add = QPushButton("カテゴリを追加…")
        self.btn_cat_add.setToolTip("一番上のカテゴリ（製品など）を追加します")
        self.btn_sub_add = QPushButton("枝を追加…")
        self.btn_sub_add.setToolTip("選んでいるカテゴリ（または枝）から枝分かれさせます")
        self.btn_cat_color = QPushButton("色を変更…")
        self.btn_cat_color.setToolTip("選んでいるカテゴリの色を変える（枝はカテゴリの色になります）")
        self.btn_cat_rename = QPushButton("名前を変更…")
        self.btn_cat_delete = QPushButton("削除")
        for b in (self.btn_cat_add, self.btn_sub_add, self.btn_cat_color, self.btn_cat_rename, self.btn_cat_delete):
            b.setEnabled(editable)
            row.addWidget(b)
        row.addStretch()
        cl.addLayout(row)
        hint = QLabel(f"カテゴリから枝分かれさせて{MAX_CATEGORY_DEPTH}段まで分けられます（例: 製品 → 分野 → 工程）。"
                      "色はカテゴリに付きます。名前の変更と削除は、そのカテゴリ・枝（の先）を使うタスクが"
                      "自分のデータに0件のときだけできます。")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#666;")
        cl.addWidget(hint)
        self.cat_err = error_label()
        cl.addWidget(self.cat_err)
        self.btn_cat_add.clicked.connect(self._add_category)
        self.btn_sub_add.clicked.connect(self._add_branch)
        self.btn_cat_color.clicked.connect(self._change_color)
        self.btn_cat_rename.clicked.connect(self._rename_category)
        self.btn_cat_delete.clicked.connect(self._delete_category)

        self.err = error_label()
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(cat_group)
        lay.addWidget(self.err)
        lay.addWidget(buttons)
        self.setMinimumWidth(660)
        self._fill_categories()

    # --- カテゴリ ---
    def _fill_categories(self, select=None) -> None:
        self.state.reload_categories()
        self.cat_list.clear()
        counts: dict[tuple, int] = {}
        for t in self.state.own_repo.tasks:
            path = tuple(t.category_path)
            for k in range(1, len(path) + 1):
                counts[path[:k]] = counts.get(path[:k], 0) + 1
        items: dict[tuple, QTreeWidgetItem] = {}
        for path, depth in iter_categories(self.state.category_tree):
            n = counts.get(path, 0)
            text = f"{path[-1]}　（自分のタスク {n} 件）" if depth == 0 else f"{path[-1]}　（{n} 件）"
            item = QTreeWidgetItem([text])
            item.setData(0, Qt.UserRole, path)
            if depth == 0:
                item.setIcon(0, color_icon(self.state.category_colors.get(path[0], "#6D4C41")))
                self.cat_list.addTopLevelItem(item)
            else:
                items[path[:-1]].addChild(item)
            items[path] = item
        self.cat_list.expandAll()
        if select is not None and tuple(select) in items:
            self.cat_list.setCurrentItem(items[tuple(select)])

    def _selected(self) -> tuple | None:
        """選んでいるカテゴリのパス。"""
        item = self.cat_list.currentItem()
        return tuple(item.data(0, Qt.UserRole)) if item else None

    def _add_category(self) -> None:
        dlg = BranchDialog(self.state, (), self)
        if dlg.exec():
            self._fill_categories(dlg.created_path)

    def _add_branch(self) -> None:
        sel = self._selected()
        if not sel:
            show_error(self.cat_err, "枝分かれさせるカテゴリ（または枝）を選んでください")
            return
        if len(sel) >= MAX_CATEGORY_DEPTH:
            show_error(self.cat_err, f"枝はカテゴリを含めて{MAX_CATEGORY_DEPTH}段までです")
            return
        dlg = BranchDialog(self.state, sel, self)
        if dlg.exec():
            show_error(self.cat_err, None)
            self._fill_categories(dlg.created_path)

    def _change_color(self) -> None:
        sel = self._selected()
        if not sel:
            show_error(self.cat_err, "色を変えるカテゴリを選んでください")
            return
        name = sel[0]  # 枝を選んでいるときは、そのカテゴリの色
        c = QColorDialog.getColor(QColor(self.state.category_colors.get(name, "#6D4C41")), self,
                                  f"「{name}」の色を選ぶ")
        if not c.isValid():
            return
        try:
            self.state.folder.set_category_color(name, c.name().upper())
        except (ValidationError, KeyError, OSError) as e:
            show_error(self.cat_err, str(e) if not isinstance(e, KeyError) else "カテゴリが見つかりません")
            return
        show_error(self.cat_err, None)
        self._fill_categories(sel)

    def _rename_category(self) -> None:
        sel = self._selected()
        if not sel:
            return
        new, ok = QInputDialog.getText(self, "名前の変更", "新しい名前", text=sel[-1])
        if not ok or new.strip() == sel[-1]:
            return
        try:
            self.state.folder.rename_category_path(list(sel), new.strip(), self.state.own_repo.tasks)
        except (CategoryInUseError, ValidationError, KeyError, OSError) as e:
            show_error(self.cat_err, str(e) if not isinstance(e, KeyError) else "カテゴリが見つかりません")
            return
        show_error(self.cat_err, None)
        self._fill_categories((*sel[:-1], new.strip()))

    def _delete_category(self) -> None:
        sel = self._selected()
        if not sel:
            return
        kind = "カテゴリ" if len(sel) == 1 else "枝"
        if QMessageBox.question(self, f"{kind}の削除",
                                f"{kind}「{category_label(sel)}」を、その先の枝ごと削除しますか？\n"
                                "（他のメンバーのタスクで使われている場合、その人の画面では"
                                "「（未分類）」の色で表示されます）") != QMessageBox.Yes:
            return
        try:
            self.state.folder.delete_category_path(list(sel), self.state.own_repo.tasks)
        except (CategoryInUseError, KeyError, OSError) as e:
            show_error(self.cat_err, str(e) if not isinstance(e, KeyError) else "カテゴリが見つかりません")
            return
        show_error(self.cat_err, None)
        self._fill_categories(sel[:-1] or None)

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
