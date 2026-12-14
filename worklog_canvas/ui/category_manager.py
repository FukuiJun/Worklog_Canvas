"""カテゴリの管理画面（左にカテゴリと枝の木、右に選んだものの詳細）。

┌ カテゴリの管理 ────────────────────────────────────────────┐
│ [＋カテゴリ] [＋枝] [まとめて追加…] [↑][↓]  │ 選んだもの             │
│ 🔍[名前で絞り込み]                          │ 名前 [回路    ][変更]   │
│ ▼ ● 次世代基板                     3        │ 場所 次世代基板 ＞ 回路 │
│    ▼ 回路                          3        │ 色   ● カテゴリの色      │
│         評価                       2        │ 自分のタスク 3 件        │
└───────────────────────────────────────────────────────────────┘

- 「＋カテゴリ」「＋枝」は木に新しい行を作り、その場で名前を入力する（Enter で確定・Esc で取り消し）。
- 名前はダブルクリック・F2 で木の上でも変えられる。使っているタスクがあるものは変えられない（仕様 5.2）。
- ↑↓ で同じ段の中の順番を変える（プルダウンの並び順になる）。
"""
from __future__ import annotations

from PySide6.QtCore import QItemSelectionModel, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QFont, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemDelegate, QAbstractItemView, QDialog, QDialogButtonBox, QFormLayout, QFrame, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QSplitter, QTreeWidget, QTreeWidgetItem,
    QTreeWidgetItemIterator, QVBoxLayout, QWidget,
)

from ..core.models import MAX_CATEGORY_DEPTH, ValidationError, category_label
from ..core.repository import CategoryInUseError, parse_category_outline
from . import theme
from .state import AppState
from .widgets import ColorPickerDialog, color_icon, error_label, iter_categories, show_error

PATH_ROLE = Qt.UserRole
NEW_ROLE = Qt.UserRole + 1  # 名前を入力中の新しい行（値は親のパス）

LEVEL_NAMES = ("カテゴリ", "枝（2段目）", "枝（3段目）", "枝（4段目）")


def _hint(text: str) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setProperty("role", "hint")
    return label


class CategoryManagerDialog(QDialog):
    """カテゴリと枝の追加・名前の変更・色・並べ替え・削除。

    pick=True で開くと「このカテゴリを使う」ボタンが出て、押すと chosen_path に選んだパスが入る（タスクの画面から）。
    """

    picked = Signal(tuple)

    def __init__(self, state: AppState, parent=None, select=None, pick: bool = False):
        super().__init__(parent)
        self.setWindowTitle("カテゴリの管理")
        self.state = state
        self.chosen_path: tuple | None = None
        self.readonly = state.own_repo.readonly
        self._counts: dict[tuple, int] = {}
        self._items: dict[tuple, QTreeWidgetItem] = {}
        self._filling = False
        self._retry_item: QTreeWidgetItem | None = None
        self._first_fill = True

        # --- 左: 操作と木 ---
        self.btn_add_cat = QPushButton("＋ カテゴリ")
        self.btn_add_cat.setToolTip("一番上のカテゴリ（製品・プロジェクトなど）を追加します（Ctrl+N）")
        self.btn_add_branch = QPushButton("＋ 枝")
        self.btn_add_bulk = QPushButton("まとめて追加…")
        self.btn_add_bulk.setToolTip("字下げした一覧から、枝をまとめて追加します")
        self.btn_up = QPushButton("↑")
        self.btn_up.setToolTip("同じ段の中で上へ（Alt+↑）")
        self.btn_down = QPushButton("↓")
        self.btn_down.setToolTip("同じ段の中で下へ（Alt+↓）")
        for b in (self.btn_up, self.btn_down):
            b.setFixedWidth(44)
        self.btn_add_cat.setProperty("accent", True)
        top = QHBoxLayout()
        top.setSpacing(6)
        for b in (self.btn_add_cat, self.btn_add_branch, self.btn_add_bulk):
            top.addWidget(b)
        top.addStretch()
        top.addWidget(self.btn_up)
        top.addWidget(self.btn_down)

        self.filter = QLineEdit()
        self.filter.setPlaceholderText("名前で絞り込み")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self._apply_filter)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(2)
        self.tree.setHeaderLabels(["カテゴリ ＞ 枝", "自分のタスク"])
        self.tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.tree.header().setStretchLastSection(False)
        self.tree.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.setUniformRowHeights(True)
        self.tree.setIndentation(22)
        self.tree.setAccessibleName("カテゴリと枝の一覧")
        self.tree.customContextMenuRequested.connect(self._context_menu)
        self.tree.currentItemChanged.connect(lambda *_: self._sync())
        self.tree.itemChanged.connect(self._item_changed)
        self.tree.itemDelegate().closeEditor.connect(self._editor_closed)

        self.empty_hint = _hint("カテゴリがまだありません。「＋ カテゴリ」で製品やプロジェクトの名前を追加してください。")
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(8)
        ll.addLayout(top)
        ll.addWidget(self.filter)
        ll.addWidget(self.tree, 1)
        ll.addWidget(self.empty_hint)
        ll.addWidget(_hint("ダブルクリック・F2 で名前を変更、右クリックでそのほかの操作ができます。"))

        # --- 右: 選んだものの詳細 ---
        self.detail = QFrame()
        theme.card(self.detail)
        dl = QVBoxLayout(self.detail)
        dl.setContentsMargins(18, 16, 18, 16)
        dl.setSpacing(10)
        self.kind_label = QLabel()
        self.kind_label.setProperty("role", "section")
        dl.addWidget(self.kind_label)
        self.none_hint = _hint("左の一覧からカテゴリか枝を選んでください。")
        dl.addWidget(self.none_hint)

        self.fields = QWidget()
        form = QFormLayout(self.fields)
        form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(10)
        form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.name_edit = QLineEdit()
        self.name_edit.setAccessibleName("名前")
        self.btn_rename = QPushButton("変更")
        self.btn_rename.setEnabled(False)
        name_row = QHBoxLayout()
        name_row.setSpacing(6)
        name_row.addWidget(self.name_edit, 1)
        name_row.addWidget(self.btn_rename)
        form.addRow("名前", name_row)
        self.place_label = QLabel()
        self.place_label.setWordWrap(True)
        self.place_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        form.addRow("場所", self.place_label)  # カテゴリからのたどり方
        self.color_swatch = QLabel()
        self.color_text = QLabel()
        self.color_text.setWordWrap(True)
        self.btn_color = QPushButton("色を変更…")
        color_row = QHBoxLayout()
        color_row.setSpacing(8)
        color_row.addWidget(self.color_swatch)
        color_row.addWidget(self.color_text, 1)
        color_row.addWidget(self.btn_color)
        form.addRow("色", color_row)
        self.count_label = QLabel()
        form.addRow("自分のタスク", self.count_label)
        dl.addWidget(self.fields)

        self.btn_child = QPushButton("＋ この下に枝を追加")
        self.btn_child_bulk = QPushButton("この下にまとめて追加…")
        self.btn_delete = QPushButton("削除")
        self.btn_delete.setProperty("danger", True)
        self.btn_use = QPushButton("このカテゴリを使う")
        self.btn_use.setProperty("accent", True)
        self.btn_use.setVisible(pick)
        actions = QVBoxLayout()
        actions.setSpacing(6)
        for b in (self.btn_child, self.btn_child_bulk):
            actions.addWidget(b)
        dl.addLayout(actions)
        self.lock_note = _hint("")
        self.lock_note.setProperty("role", "note")
        dl.addWidget(self.lock_note)
        dl.addStretch()
        bottom = QHBoxLayout()
        bottom.addWidget(self.btn_delete)
        bottom.addStretch()
        dl.addLayout(bottom)
        self.err = error_label()
        dl.addWidget(self.err)

        self.detail.setFixedWidth(340)
        splitter = QSplitter()
        splitter.addWidget(left)
        splitter.addWidget(self.detail)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        splitter.setChildrenCollapsible(False)

        head = _hint(f"カテゴリ（製品・プロジェクトなど）から枝分かれさせて{MAX_CATEGORY_DEPTH}段まで分けられます"
                     "（例: 次世代基板 ＞ 回路 ＞ 評価）。カテゴリは全員共通です。")
        self.readonly_note = _hint("いまは閲覧モードのため、カテゴリを変更できません。")
        self.readonly_note.setVisible(self.readonly)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.button(QDialogButtonBox.Close).setText("閉じる")
        buttons.rejected.connect(self.reject)
        buttons.addButton(self.btn_use, QDialogButtonBox.AcceptRole)
        self.btn_use.clicked.connect(self._use)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)
        lay.setSpacing(10)
        lay.addWidget(head)
        lay.addWidget(self.readonly_note)
        lay.addWidget(splitter, 1)
        lay.addWidget(buttons)
        self.resize(900, 560)
        self.setMinimumSize(760, 460)

        self.btn_add_cat.clicked.connect(lambda: self.start_add(()))
        self.btn_add_branch.clicked.connect(self._add_branch_here)
        self.btn_child.clicked.connect(self._add_branch_here)
        self.btn_add_bulk.clicked.connect(lambda: self.bulk_add(self._bulk_parent()))
        self.btn_child_bulk.clicked.connect(lambda: self.bulk_add(self.selected() or ()))
        self.btn_up.clicked.connect(lambda: self.move(-1))
        self.btn_down.clicked.connect(lambda: self.move(1))
        self.btn_rename.clicked.connect(self._rename_from_field)
        self.name_edit.returnPressed.connect(self._rename_from_field)
        self.name_edit.textChanged.connect(self._sync_rename_button)
        self.btn_color.clicked.connect(self.change_color)
        self.btn_delete.clicked.connect(self.delete_selected)
        for key, fn in ((QKeySequence.Delete, self.delete_selected),
                        (QKeySequence("Ctrl+N"), lambda: self.start_add(())),
                        (QKeySequence("Alt+Up"), lambda: self.move(-1)),
                        (QKeySequence("Alt+Down"), lambda: self.move(1))):
            act = QAction(self)
            act.setShortcut(key)
            act.setShortcutContext(Qt.WidgetWithChildrenShortcut)
            act.triggered.connect(fn)
            self.tree.addAction(act)

        self.fill(select)

    # --- 木を作る ---
    def fill(self, select=None) -> None:
        """categories.json を読み直して木を作り直す（開いている段・選んでいるものはそのまま）。"""
        expanded = {p for p, it in self._items.items() if it.isExpanded()}
        if select is None:
            select = self.selected()
        self.state.reload_categories()
        self._counts = {}
        for t in self.state.own_repo.tasks:
            path = tuple(t.category_path)
            for k in range(1, len(path) + 1):
                self._counts[path[:k]] = self._counts.get(path[:k], 0) + 1
        self._filling = True
        self._clear_tree()
        self._items = {}
        bold = QFont(self.tree.font())
        bold.setBold(True)
        for path, depth in iter_categories(self.state.category_tree):
            item = QTreeWidgetItem([path[-1], self._count_text(path)])
            item.setData(0, PATH_ROLE, path)
            item.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
            item.setForeground(1, Qt.gray if not self._counts.get(path) else self.tree.palette().text())
            flags = item.flags()
            if not self.readonly and not self._counts.get(path):
                flags |= Qt.ItemIsEditable
            item.setFlags(flags)
            if depth == 0:
                item.setIcon(0, color_icon(self.state.category_color(path[0]), 14))
                item.setFont(0, bold)
                self.tree.addTopLevelItem(item)
            else:
                self._items[path[:-1]].addChild(item)
            self._items[path] = item
        for path, item in self._items.items():
            item.setExpanded(self._first_fill or path in expanded)
        self._first_fill = False
        self._filling = False
        self.empty_hint.setVisible(not self._items)
        if select is not None and tuple(select) in self._items:
            target = self._items[tuple(select)]
            parent = target.parent()
            while parent is not None:
                parent.setExpanded(True)
                parent = parent.parent()
            self.tree.setCurrentItem(target)
            self.tree.scrollToItem(target)
        self._apply_filter()
        self._sync()

    def _clear_tree(self) -> None:
        """木を空にする。行を Python 側へ引き取ってから消す（tree.clear() だと、古い行を指す
        Python のオブジェクトが残って、同じ場所に作った新しい行と取り違えることがあるため）。"""
        self._retry_item = None
        while self.tree.topLevelItemCount():
            self.tree.takeTopLevelItem(0)

    def _count_text(self, path) -> str:
        n = self._counts.get(tuple(path), 0)
        return f"{n} 件" if n else "—"

    def _apply_filter(self) -> None:
        word = self.filter.text().strip().lower()
        for path, item in self._items.items():
            item.setHidden(False)
        if not word:
            return
        keep = set()
        for path in self._items:
            if word in path[-1].lower():
                for k in range(1, len(path) + 1):
                    keep.add(path[:k])
        for path, item in self._items.items():
            item.setHidden(path not in keep)
            if path in keep:
                item.setExpanded(True)

    # --- 選んでいるもの ---
    def selected(self) -> tuple | None:
        item = self.tree.currentItem()
        if item is None or item.data(0, NEW_ROLE) is not None:
            return None
        path = item.data(0, PATH_ROLE)
        return tuple(path) if path else None

    def _bulk_parent(self) -> tuple:
        sel = self.selected()
        return sel if sel and len(sel) < MAX_CATEGORY_DEPTH else ()

    def _lock_reason(self, path) -> str:
        n = self._counts.get(tuple(path), 0)
        if self.readonly:
            return "閲覧モードのため変更できません"
        if n:
            return (f"自分のタスク {n} 件で使っているため、名前の変更と削除はできません"
                    "（タスクのカテゴリを変えてから操作してください）")
        return ""

    def _sync(self) -> None:
        """選んでいるものに合わせて、右の詳細とボタンを出し分ける。"""
        sel = self.selected()
        editable = not self.readonly
        has = sel is not None
        self.none_hint.setText("左の一覧からカテゴリか枝を選んでください。")
        self.fields.setVisible(has)
        self.none_hint.setVisible(not has)
        self.kind_label.setText(LEVEL_NAMES[len(sel) - 1] if has else "選んだもの")
        can_branch = has and len(sel) < MAX_CATEGORY_DEPTH and editable
        branch_tip = ("先にカテゴリを選んでください" if not has else
                      f"枝はカテゴリを含めて{MAX_CATEGORY_DEPTH}段までです" if len(sel) >= MAX_CATEGORY_DEPTH else
                      f"「{category_label(sel)}」の下に枝を追加します")
        self.btn_add_cat.setEnabled(editable)
        self.btn_add_bulk.setEnabled(editable)
        for b in (self.btn_add_branch, self.btn_child, self.btn_child_bulk):
            b.setEnabled(can_branch)
            b.setToolTip(branch_tip)
        self.btn_child.setVisible(has)
        self.btn_child_bulk.setVisible(has)
        self.btn_use.setEnabled(has)
        siblings = self._siblings(sel) if has else []
        idx = siblings.index(sel[-1]) if has and sel[-1] in siblings else -1
        self.btn_up.setEnabled(editable and idx > 0)
        self.btn_down.setEnabled(editable and 0 <= idx < len(siblings) - 1)
        reason = self._lock_reason(sel) if has else ""
        self.btn_delete.setVisible(has)
        self.btn_delete.setEnabled(has and not reason)
        self.btn_delete.setToolTip(reason or ("その先の枝ごと削除します" if has else ""))
        self.lock_note.setText(reason)
        self.lock_note.setVisible(bool(reason))
        if not has:
            return
        self.name_edit.blockSignals(True)
        self.name_edit.setText(sel[-1])
        self.name_edit.blockSignals(False)
        self.name_edit.setEnabled(not reason)
        self.name_edit.setToolTip(reason)
        self._sync_rename_button()
        self.place_label.setText(category_label(sel) if len(sel) > 1 else "一番上（カテゴリ）")
        color = self.state.category_color(sel[0])
        self.color_swatch.setPixmap(color_icon(color, 16).pixmap(20, 20))
        if len(sel) == 1:
            self.color_text.setText(self.state.category_colors.get(sel[0], ""))
            self.btn_color.setVisible(True)
            self.btn_color.setEnabled(editable)
        else:
            self.color_text.setText(f"カテゴリ「{sel[0]}」の色を使います")
            self.btn_color.setVisible(False)
        n = self._counts.get(sel, 0)
        self.count_label.setText(f"{n} 件（この下の枝を含む）" if n else "0 件")

    def _sync_rename_button(self) -> None:
        sel = self.selected()
        text = self.name_edit.text().strip()
        self.btn_rename.setEnabled(bool(sel) and self.name_edit.isEnabled() and bool(text) and text != sel[-1])

    def _siblings(self, path) -> list[str]:
        nodes = self.state.category_tree
        for name in path[:-1]:
            node = next((n for n in nodes if n.name == name), None)
            if node is None:
                return []
            nodes = node.children
        return [n.name for n in nodes]

    # --- 追加（木の上で名前を入力） ---
    def _add_branch_here(self) -> None:
        sel = self.selected()
        if sel and len(sel) < MAX_CATEGORY_DEPTH:
            self.start_add(sel)

    def start_add(self, parent_path) -> QTreeWidgetItem | None:
        """parent_path の下に新しい行を作り、名前の入力を始める（() なら一番上のカテゴリ）。"""
        if self.readonly:
            return None
        parent_path = tuple(parent_path)
        self._discard_new()
        show_error(self.err, None)
        self.filter.clear()
        item = QTreeWidgetItem(["", ""])
        item.setData(0, NEW_ROLE, parent_path)
        item.setFlags(item.flags() | Qt.ItemIsEditable)
        self._filling = True
        if parent_path:
            parent = self._items.get(parent_path)
            if parent is None:
                self._filling = False
                return None
            parent.addChild(item)
            parent.setExpanded(True)
        else:
            item.setIcon(0, color_icon("#C9D6E0", 14))
            self.tree.addTopLevelItem(item)
        self._filling = False
        self.tree.setCurrentItem(item, 0, QItemSelectionModel.ClearAndSelect)
        self.tree.scrollToItem(item)
        self.tree.editItem(item, 0)
        what = "カテゴリ" if not parent_path else f"「{category_label(parent_path)}」の下の枝"
        self.kind_label.setText(f"新しい{what}")
        self.none_hint.setText("左の一覧の新しい行に名前を入力して、Enter で追加します（Esc で取り消し）。")
        return item

    def _new_item(self) -> QTreeWidgetItem | None:
        it = QTreeWidgetItemIterator(self.tree)
        while it.value():
            if it.value().data(0, NEW_ROLE) is not None:
                return it.value()
            it += 1
        return None

    def _edit_new(self) -> None:
        item = self._new_item()
        if item is not None:
            self.tree.editItem(item, 0)

    def _discard_new(self) -> None:
        item = self._new_item()
        if item is None:
            return
        self._filling = True
        if self._retry_item is item:
            self._retry_item = None
        parent = item.parent()
        if parent is not None:
            parent.takeChild(parent.indexOfChild(item))
        else:
            self.tree.takeTopLevelItem(self.tree.indexOfTopLevelItem(item))
        self._filling = False

    def _item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if self._filling or column != 0:
            return
        parent_path = item.data(0, NEW_ROLE)
        if parent_path is not None:
            self.commit_new(item, item.text(0))
        else:
            old = item.data(0, PATH_ROLE)
            if old and item.text(0).strip() != old[-1]:
                if not self.rename(tuple(old), item.text(0)):
                    self._filling = True
                    item.setText(0, old[-1])
                    self._filling = False

    def commit_new(self, item: QTreeWidgetItem, name: str) -> bool:
        """新しい行の名前を確定して保存する。だめなときは理由を出して、もう一度入力してもらう。"""
        parent_path = tuple(item.data(0, NEW_ROLE))
        name = name.strip()
        if not name:
            self._retry_item = None  # 空のまま確定したら取り消し
            QTimer.singleShot(0, self._discard_new)
            return False
        path = (*parent_path, name)
        if path in self._items:
            return self._retry(item, f"「{name}」は既にあります。別の名前にしてください")
        try:
            self.state.folder.add_category_path(list(path))
        except ValidationError as e:
            return self._retry(item, str(e))
        except KeyError:
            show_error(self.err, "追加する場所が見つかりません（他の人が削除した可能性があります）")
            QTimer.singleShot(0, lambda: self.fill(parent_path or None))
            return False
        except OSError as e:
            return self._retry(item, f"保存できませんでした: {e}")
        show_error(self.err, None)
        self._retry_item = None
        QTimer.singleShot(0, lambda: self.fill(path))  # 編集を閉じてから作り直す
        return True

    def _retry(self, item: QTreeWidgetItem, message: str) -> bool:
        show_error(self.err, message)
        self._retry_item = item
        return False

    def _editor_closed(self, _editor, hint) -> None:
        """名前の入力を閉じたとき。新しい行が確定していなければ、取り消すかもう一度入力してもらう。"""
        item = self._new_item()
        if item is None:
            return
        if self._retry_item is item and hint != QAbstractItemDelegate.EndEditHint.RevertModelCache:
            self._retry_item = None
            QTimer.singleShot(0, self._edit_new)
            return
        self._retry_item = None
        QTimer.singleShot(0, lambda: (self._discard_new(), self._sync()))

    # --- まとめて追加 ---
    def bulk_add(self, parent_path=()) -> list:
        """字下げした一覧から、parent_path の下にまとめて追加する。追加したもののパスを返す。"""
        if self.readonly:
            return []
        dlg = BulkAddDialog(self.state, tuple(parent_path), self)
        if not dlg.exec():
            return []
        added = dlg.added
        self.fill(tuple(added[0]) if added else (tuple(parent_path) or None))
        return added

    # --- 名前の変更 ---
    def _rename_from_field(self) -> None:
        sel = self.selected()
        if sel and self.btn_rename.isEnabled():
            self.rename(sel, self.name_edit.text())

    def rename(self, path, new: str) -> bool:
        new = new.strip()
        path = tuple(path)
        if not new or new == path[-1]:
            return False
        try:
            self.state.folder.rename_category_path(list(path), new, self.state.own_repo.tasks)
        except (CategoryInUseError, ValidationError, KeyError, OSError) as e:
            show_error(self.err, str(e) if not isinstance(e, KeyError) else "カテゴリが見つかりません")
            return False
        show_error(self.err, None)
        new_path = (*path[:-1], new)
        # 開いていた段の名前も付け替える
        for p in list(self._items):
            if p[:len(path)] == path:
                self._items[(*new_path, *p[len(path):])] = self._items.pop(p)
        QTimer.singleShot(0, lambda: self.fill(new_path))
        return True

    # --- 色 ---
    def change_color(self) -> None:
        sel = self.selected()
        if not sel or self.readonly:
            return
        name = sel[0]
        c = ColorPickerDialog.get_color(self.state.category_colors.get(name), self, f"「{name}」の色を選ぶ")
        if not c:
            return
        try:
            self.state.folder.set_category_color(name, c)
        except (ValidationError, KeyError, OSError) as e:
            show_error(self.err, str(e) if not isinstance(e, KeyError) else "カテゴリが見つかりません")
            return
        show_error(self.err, None)
        self.fill(sel)

    # --- 並べ替え ---
    def move(self, delta: int) -> bool:
        sel = self.selected()
        if not sel or self.readonly:
            return False
        try:
            moved = self.state.folder.move_category_path(list(sel), delta)
        except (KeyError, OSError) as e:
            show_error(self.err, "カテゴリが見つかりません" if isinstance(e, KeyError) else f"保存できませんでした: {e}")
            return False
        if moved:
            self.fill(sel)
        return moved

    # --- 削除 ---
    def delete_selected(self) -> bool:
        sel = self.selected()
        if not sel or self.readonly:
            return False
        reason = self._lock_reason(sel)
        if reason:
            show_error(self.err, reason)
            return False
        kind = "カテゴリ" if len(sel) == 1 else "枝"
        below = sum(1 for p in self._items if len(p) > len(sel) and p[:len(sel)] == sel)
        extra = f"（この下の枝 {below} 個も一緒に削除します）" if below else ""
        if QMessageBox.question(self, f"{kind}の削除",
                                f"{kind}「{category_label(sel)}」を削除しますか？{extra}\n"
                                "（他のメンバーのタスクで使われている場合、その人の画面では"
                                "「（未分類）」の色で表示されます）") != QMessageBox.Yes:
            return False
        try:
            self.state.folder.delete_category_path(list(sel), self.state.own_repo.tasks)
        except (CategoryInUseError, KeyError, OSError) as e:
            show_error(self.err, str(e) if not isinstance(e, KeyError) else "カテゴリが見つかりません")
            return False
        show_error(self.err, None)
        siblings = self._siblings(sel)
        i = siblings.index(sel[-1]) if sel[-1] in siblings else -1
        nxt = siblings[i + 1] if 0 <= i < len(siblings) - 1 else (siblings[i - 1] if i > 0 else None)
        self.fill((*sel[:-1], nxt) if nxt else (sel[:-1] or None))
        if not nxt and len(sel) == 1:
            self.tree.setCurrentItem(None)
        return True

    # --- 右クリック ---
    def build_context_menu(self, item: QTreeWidgetItem | None) -> QMenu:
        menu = QMenu(self)
        editable = not self.readonly
        if item is None or item.data(0, PATH_ROLE) is None:
            a = menu.addAction("カテゴリを追加", lambda: self.start_add(()))
            a.setEnabled(editable)
            a = menu.addAction("まとめて追加…", lambda: self.bulk_add(()))
            a.setEnabled(editable)
            return menu
        path = tuple(item.data(0, PATH_ROLE))
        reason = self._lock_reason(path)
        a = menu.addAction("この下に枝を追加", lambda: self.start_add(path))
        a.setEnabled(editable and len(path) < MAX_CATEGORY_DEPTH)
        a = menu.addAction("この下にまとめて追加…", lambda: self.bulk_add(path))
        a.setEnabled(editable and len(path) < MAX_CATEGORY_DEPTH)
        menu.addSeparator()
        a = menu.addAction("名前を変更\tF2", lambda: self.tree.editItem(item, 0))
        a.setEnabled(not reason)
        if len(path) == 1:
            a = menu.addAction("色を変更…", self.change_color)
            a.setEnabled(editable)
        siblings = self._siblings(path)
        idx = siblings.index(path[-1]) if path[-1] in siblings else -1
        a = menu.addAction("上へ\tAlt+↑", lambda: self.move(-1))
        a.setEnabled(editable and idx > 0)
        a = menu.addAction("下へ\tAlt+↓", lambda: self.move(1))
        a.setEnabled(editable and 0 <= idx < len(siblings) - 1)
        menu.addSeparator()
        a = menu.addAction("削除\tDelete", self.delete_selected)
        a.setEnabled(not reason)
        if reason:
            a.setToolTip(reason)
            menu.setToolTipsVisible(True)
        return menu

    def _context_menu(self, pos) -> None:
        item = self.tree.itemAt(pos)
        if item is not None and item.data(0, NEW_ROLE) is None:
            self.tree.setCurrentItem(item)
        self.build_context_menu(item).exec(self.tree.viewport().mapToGlobal(pos))

    # --- 選んで閉じる ---
    def _use(self) -> None:
        sel = self.selected()
        if sel:
            self.chosen_path = sel
            self.picked.emit(sel)
            self.accept()

    def keyPressEvent(self, ev) -> None:
        # 名前の入力欄での Enter でダイアログが閉じないようにする（ボタンは Space・クリックで押す）
        if ev.key() in (Qt.Key_Return, Qt.Key_Enter):
            ev.accept()
            return
        super().keyPressEvent(ev)


class BulkAddDialog(QDialog):
    """字下げした一覧（1行1つ）から、まとめて追加する。右に、できあがる木を見せる。"""

    def __init__(self, state: AppState, parent_path=(), parent=None):
        super().__init__(parent)
        self.state = state
        self.parent_path = tuple(parent_path)
        self.added: list = []
        where = category_label(self.parent_path) if self.parent_path else "一番上（新しいカテゴリ）"
        self.setWindowTitle("まとめて追加")
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText("回路\n  設計\n  評価\n基板\n  試作")
        self.text.setTabChangesFocus(False)
        self.preview = QTreeWidget()
        self.preview.setHeaderLabels(["できあがり"])
        self.preview.setRootIsDecorated(True)
        self.err = error_label()
        intro = _hint(f"追加する場所: {where}\n1行に1つずつ名前を書きます。行の頭を字下げ（スペース2つ・全角スペース・"
                      "タブ）すると、上の行の下の枝になります。既にあるものはそのまま使います。")
        body = QHBoxLayout()
        body.addWidget(self.text, 1)
        body.addWidget(self.preview, 1)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Ok).setText("追加")
        self.buttons.button(QDialogButtonBox.Cancel).setText("キャンセル")
        self.buttons.accepted.connect(self._save)
        self.buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(intro)
        lay.addLayout(body, 1)
        lay.addWidget(self.err)
        lay.addWidget(self.buttons)
        self.resize(640, 400)
        self.text.textChanged.connect(self._update_preview)
        self._update_preview()

    def _paths(self) -> list:
        paths = parse_category_outline(self.text.toPlainText(), self.parent_path)
        for p in paths:
            if len(p) > MAX_CATEGORY_DEPTH:
                raise ValidationError("カテゴリ", f"「{p[-1]}」: 枝はカテゴリを含めて{MAX_CATEGORY_DEPTH}段までです")
        return paths

    def _update_preview(self) -> None:
        self.preview.clear()
        ok = self.buttons.button(QDialogButtonBox.Ok)
        if not self.text.toPlainText().strip():
            show_error(self.err, None)
            ok.setEnabled(False)
            return
        try:
            paths = self._paths()
        except ValidationError as e:
            show_error(self.err, str(e))
            ok.setEnabled(False)
            return
        show_error(self.err, None)
        items: dict[tuple, QTreeWidgetItem] = {}
        base = len(self.parent_path)
        existing = {p for p, _ in iter_categories(self.state.category_tree)}
        new = 0
        for p in paths:
            p = tuple(p)
            is_new = p not in existing
            new += is_new
            item = QTreeWidgetItem([p[-1] + ("" if is_new else "（既にあります）")])
            if not is_new:
                item.setForeground(0, Qt.gray)
            parent = items.get(p[:-1])
            if parent is None or len(p) == base + 1:
                self.preview.addTopLevelItem(item)
            else:
                parent.addChild(item)
            items[p] = item
        self.preview.expandAll()
        ok.setEnabled(new > 0)
        ok.setText(f"{new} 個を追加" if new else "追加")

    def _save(self) -> None:
        try:
            self.added = self.state.folder.add_category_outline(self.parent_path, self.text.toPlainText())
        except ValidationError as e:
            show_error(self.err, str(e))
            return
        except KeyError:
            show_error(self.err, "追加する場所が見つかりません（他の人が削除した可能性があります）")
            return
        except OSError as e:
            show_error(self.err, f"保存できませんでした: {e}")
            return
        self.accept()
