"""タスクの追加・編集ダイアログ（F-01）と、カテゴリの追加。"""
from __future__ import annotations

import copy
from dataclasses import replace

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QColorDialog, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QGroupBox, QHBoxLayout,
    QInputDialog, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget,
)

from ..core.colors import UNCATEGORIZED_COLOR, next_category_color
from ..core.models import (
    KIND_TASK, MAX_CATEGORY_DEPTH, PRIORITIES, STATUS_DONE, STATUSES, TASK_NAME_MAX, TASK_TYPES, TYPE_DAILY,
    TYPE_RECURRING, TYPE_WORK, Task, ValidationError, category_label,
)
from .state import AppState
from .widgets import (
    CategoryPicker, OptionalDateEdit, ProgressBarInput, RadioChoice, color_icon, error_label, iter_categories, row_label,
    show_error,
)
from .worklog_dialog import confirm_done


class BranchDialog(QDialog):
    """カテゴリまたは枝の追加。「追加する場所」（一番上＝新しいカテゴリ、またはあるカテゴリ・枝の下）と名前、カテゴリのときだけ色。"""

    TOP = "（新しいカテゴリ）"

    def __init__(self, state: AppState, parent_path=(), parent=None):
        super().__init__(parent)
        self.setWindowTitle("カテゴリの追加" if not parent_path else "枝の追加")
        self.state = state
        self.created_path: tuple | None = None
        self.place = QComboBox()
        self.place.addItem(self.TOP, ())
        for path, depth in iter_categories(state.category_tree):
            if len(path) < MAX_CATEGORY_DEPTH:  # 4段目の下には作れない
                label = path[0] if depth == 0 else "　" * depth + "└ " + path[-1]
                icon = color_icon(state.category_colors.get(path[0], UNCATEGORIZED_COLOR))
                self.place.addItem(icon, label, path)
        idx = next((k for k in range(self.place.count()) if self.place.itemData(k) == tuple(parent_path)), 0)
        self.place.setCurrentIndex(idx)
        self.name = QLineEdit()
        self.name.setPlaceholderText("例: 次世代基板（カテゴリ）／回路・評価（枝）")
        self.color = next_category_color(set(state.category_colors.values()))
        self.color_btn = QPushButton()
        self.color_btn.clicked.connect(self._pick)
        self._show_color()
        self.err = error_label()
        form = QFormLayout()
        self.form = form
        form.addRow("追加する場所", self.place)
        form.addRow("名前", self.name)
        form.addRow("色", self.color_btn)
        hint = QLabel(f"カテゴリから枝分かれさせて、{MAX_CATEGORY_DEPTH}段まで分けられます（例: 製品 → 分野 → 工程）。"
                      "色はカテゴリに付きます。細かい作業の内容はタスク名にしてください。")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #5B6B7B;")
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(hint)
        lay.addWidget(self.err)
        lay.addWidget(buttons)
        self.setMinimumWidth(460)
        self.place.currentIndexChanged.connect(self._sync)
        self._sync()

    def _sync(self) -> None:
        self.form.setRowVisible(self.color_btn, not self.place.currentData())

    def _show_color(self) -> None:
        self.color_btn.setIcon(color_icon(self.color, 16))
        self.color_btn.setText(self.color)

    def _pick(self) -> None:
        c = QColorDialog.getColor(QColor(self.color), self, "色を選ぶ")
        if c.isValid():
            self.color = c.name().upper()
            self._show_color()

    def _save(self) -> None:
        parent_path = tuple(self.place.currentData() or ())
        path = (*parent_path, self.name.text().strip())
        try:
            self.state.folder.add_category_path(list(path), self.color if not parent_path else None)
        except ValidationError as e:
            show_error(self.err, str(e))
            return
        except KeyError:
            show_error(self.err, "追加する場所のフォルダが見つかりません（他の人が削除した可能性があります）")
            return
        except OSError as e:
            show_error(self.err, f"保存できませんでした: {e}")
            return
        self.created_path = path  # 既にある場合も、そのフォルダを選ぶ
        self.state.reload_categories()
        self.accept()


class TaskDialog(QDialog):
    """task が None なら新規。duplicate_of を渡すと複製として新規作成。"""

    TYPE_LABELS = {TYPE_WORK: "業務タスク", TYPE_DAILY: "日常タスク", TYPE_RECURRING: "定期タスク"}

    def __init__(self, state: AppState, task: Task | None = None, parent=None, initial: Task | None = None,
                 task_type: str | None = None):
        super().__init__(parent)
        self.state = state
        self.original = task
        base = copy.deepcopy(task or initial or Task(id="", name=""))
        if task is None and task_type:
            base.task_type = task_type
        if task is None and not base.is_work and base.status == "未着手":
            base.status = "進行中"  # 日常・定期タスクは使い始めの状態で作る
        label = self.TYPE_LABELS.get(base.task_type, "タスク")
        self.setWindowTitle(f"{label}の編集" if task else f"{label}の追加")

        self.name = QLineEdit(base.name)
        self.name.setMaxLength(TASK_NAME_MAX)
        self.name_err = error_label()
        name_box = QWidget()
        nl = QVBoxLayout(name_box)
        nl.setContentsMargins(0, 0, 0, 0)
        nl.addWidget(self.name)
        nl.addWidget(self.name_err)

        # カテゴリ（選ぶと、その下の枝のプルダウンが横に出る）
        self.category_picker = CategoryPicker(state)
        self.category_picker.set_path(base.category_path)
        cat_box = QWidget()
        cl = QVBoxLayout(cat_box)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(4)
        cl.addWidget(self.category_picker)
        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(0, 0, 0, 0)
        self.btn_new_category = QPushButton("新しいカテゴリ…")
        self.btn_new_category.setToolTip("一番上のカテゴリ（製品など）を追加")
        self.btn_new_category.clicked.connect(self._new_category)
        self.btn_branch = QPushButton("＋枝を追加…")
        self.btn_branch.clicked.connect(self._new_branch)
        btn_row.addWidget(self.btn_new_category)
        btn_row.addWidget(self.btn_branch)
        btn_row.addStretch()
        cl.addLayout(btn_row)
        self.category_picker.changed.connect(self._sync_branch_button)
        self._sync_branch_button()

        # 色（タスクごとに選べる。選ばなければカテゴリの色。両方あればタスクの色が優先）
        self.task_color = base.color
        color_box = QWidget()
        col = QHBoxLayout(color_box)
        col.setContentsMargins(0, 0, 0, 0)
        self.color_btn = QPushButton()
        self.color_btn.setToolTip("このタスクの色を選ぶ（作業バー・全体予定などの色になります）")
        self.color_btn.clicked.connect(self._pick_task_color)
        self.color_clear = QPushButton("カテゴリの色に戻す")
        self.color_clear.clicked.connect(self._clear_task_color)
        col.addWidget(self.color_btn)
        col.addWidget(self.color_clear)
        col.addStretch()
        self.category_picker.changed.connect(self._show_task_color)
        self._show_task_color()

        self.status = RadioChoice(STATUSES)
        self.status.setCurrentText(base.status)
        self.priority = RadioChoice(PRIORITIES)
        self.priority.setCurrentText(base.priority)
        self.start_date, self.planned_end, self.deadline, self.done_date = (
            OptionalDateEdit(today=state.today) for _ in range(4))
        self.start_date.set_date(base.start_date)
        self.planned_end.set_date(base.planned_end)
        self.deadline.set_date(base.deadline)
        self.done_date.set_date(base.done_date)
        self.progress = ProgressBarInput()
        self.progress.setValue(base.progress)
        self.memo = QPlainTextEdit(base.memo)
        self.memo.setFixedHeight(80)
        self.task_type = QComboBox()
        for t in TASK_TYPES:
            self.task_type.addItem(self.TYPE_LABELS[t], t)
        self.task_type.setCurrentIndex(self.task_type.findData(base.task_type))
        self.type_hint = QLabel()
        self.type_hint.setWordWrap(True)
        self.type_hint.setStyleSheet("color: #5B6B7B;")
        type_box = QWidget()
        tl_ = QVBoxLayout(type_box)
        tl_.setContentsMargins(0, 0, 0, 0)
        tl_.addWidget(self.task_type)
        tl_.addWidget(self.type_hint)
        # 定期タスクの繰り返しの時間帯（タスクをメインにした定期の時間帯。1つ目を編集する）
        from .recurring_dialog import RecurrenceFields, default_recurrence
        linked = state.repo.recurring_of(task.id) if task else []
        self._recurrence_base = copy.deepcopy(linked[0]) if linked else default_recurrence(state)
        self.recurrence = RecurrenceFields(state, self._recurrence_base)
        self.recurrence_box = QGroupBox("繰り返しの時間帯（タイムラインに「定期の予定」として出ます）")
        rl = QVBoxLayout(self.recurrence_box)
        rl.addWidget(self.recurrence)

        form = QFormLayout()
        self.form = form
        form.addRow("種類", type_box)
        form.addRow("タスク名 *", name_box)
        form.addRow("カテゴリ", cat_box)
        form.addRow("色", color_box)
        form.addRow(row_label("ステータス"), self.status)
        form.addRow(row_label("優先度"), self.priority)
        # 日付4項目は2行にまとめる（開始日・完了予定日 / 期限・完了日）
        self.dates_row1 = self._date_pair(self.start_date, "完了予定日", self.planned_end)
        self.dates_row2 = self._date_pair(self.deadline, "完了日", self.done_date)
        form.addRow("開始日", self.dates_row1)
        form.addRow("期限", self.dates_row2)
        form.addRow(row_label("進捗率"), self.progress)
        form.addRow("メモ", self.memo)
        self.err = error_label()
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(self.recurrence_box)
        lay.addWidget(self.err)
        lay.addWidget(buttons)
        self.status.currentTextChanged.connect(self._status_changed)
        self.task_type.currentIndexChanged.connect(self._type_changed)
        self.setMinimumWidth(680)
        self.saved: Task | None = None
        self._type_changed()

    def current_type(self) -> str:
        return self.task_type.currentData()

    @staticmethod
    def _date_pair(left: QWidget, right_label: str, right: QWidget) -> QWidget:
        box = QWidget()
        lay = QHBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(left, 1)
        label = QLabel(right_label)
        label.setFixedWidth(84)  # 「完了予定日」「完了日」の左端と、その右の欄の左端をそろえる
        label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        lay.addSpacing(12)
        lay.addWidget(label)
        lay.addWidget(right, 1)
        return box

    def _type_changed(self) -> None:
        """種類に合わせて入力欄を出し分ける。

        日常・定期タスクはステータス・優先度・日付・進捗率を持たない。
        """
        kind = self.current_type()
        is_work = kind == TYPE_WORK
        for w in (self.status, self.priority, self.dates_row1, self.dates_row2, self.progress):
            self.form.setRowVisible(w, is_work)
        self.recurrence_box.setVisible(kind == TYPE_RECURRING)
        self.type_hint.setText({
            TYPE_WORK: "進捗率・完了予定日・期限を管理し、完了させるタスク",
            TYPE_DAILY: "メール対応・雑務など終わりのない日々の作業（進捗率・期限なし）",
            TYPE_RECURRING: "朝会など決まった時間に繰り返す作業（進捗率・期限なし）",
        }[kind])
        self.adjustSize()

    def _category_color(self) -> str:
        path = self.category_picker.path()
        return self.state.category_colors.get(path[0], UNCATEGORIZED_COLOR) if path else UNCATEGORIZED_COLOR

    def _show_task_color(self) -> None:
        if self.task_color:
            self.color_btn.setIcon(color_icon(self.task_color, 16))
            self.color_btn.setText(f"タスクの色 {self.task_color}")
        else:
            self.color_btn.setIcon(color_icon(self._category_color(), 16))
            self.color_btn.setText("カテゴリの色（色を選ぶ…）")
        self.color_clear.setVisible(bool(self.task_color))

    def _pick_task_color(self) -> None:
        c = QColorDialog.getColor(QColor(self.task_color or self._category_color()), self, "タスクの色を選ぶ")
        if c.isValid():
            self.task_color = c.name().upper()
            self._show_task_color()

    def _clear_task_color(self) -> None:
        self.task_color = ""
        self._show_task_color()

    def _sync_branch_button(self) -> None:
        path = self.category_picker.path()
        ok = bool(path) and len(path) < MAX_CATEGORY_DEPTH
        self.btn_branch.setEnabled(ok)
        self.btn_branch.setToolTip(
            f"「{category_label(path)}」の下に枝を追加" if ok else
            ("先にカテゴリを選んでください" if not path else f"枝はカテゴリを含めて{MAX_CATEGORY_DEPTH}段までです"))

    def _new_category(self) -> None:
        dlg = BranchDialog(self.state, (), self)
        if dlg.exec() and dlg.created_path:
            self.category_picker.set_path(dlg.created_path)

    def _new_branch(self) -> None:
        """いま選んでいる一番下の段の下に枝を追加して選ぶ。"""
        path = self.category_picker.path()
        if not path or len(path) >= MAX_CATEGORY_DEPTH:
            return
        name, ok = QInputDialog.getText(self, "枝の追加", f"「{category_label(path)}」の下に追加する枝の名前")
        if not ok or not name.strip():
            return
        try:
            self.state.folder.add_category_path([*path, name.strip()])
        except (ValidationError, KeyError, OSError) as e:
            msg = "カテゴリが見つかりません（他の人が削除した可能性があります）" if isinstance(e, KeyError) else str(e)
            QMessageBox.warning(self, "枝の追加", f"追加できませんでした: {msg}")
            return
        self.state.reload_categories()
        self.category_picker.set_path((*path, name.strip()))

    def _status_changed(self, status: str) -> None:
        """完了にしたら完了日に今日を自動入力、完了以外に戻したら空にする。"""
        if status == STATUS_DONE and self.done_date.date() is None:
            self.done_date.set_date(self.state.today())
        elif status != STATUS_DONE:
            self.done_date.set_date(None)

    def build(self) -> Task:
        base = copy.deepcopy(self.original) if self.original else Task(id="", name="")
        return replace(
            base,
            name=self.name.text().strip(),
            category=(self.category_picker.path() or ("",))[0],
            branches=list((self.category_picker.path() or ())[1:]),
            status=self.status.currentText(),
            priority=self.priority.currentText(),
            start_date=self.start_date.date(),
            planned_end=self.planned_end.date(),
            deadline=self.deadline.date(),
            done_date=self.done_date.date(),
            memo=self.memo.toPlainText(),
            task_type=self.current_type(),
            color=self.task_color,
        )

    def _save(self) -> None:
        show_error(self.name_err, None)
        show_error(self.err, None)
        task = self.build()
        if not task.is_work:
            task.clear_work_fields()
        new_progress = self.progress.value5() if task.is_work else task.progress
        today = self.state.today()
        recurrence = None
        if task.task_type == TYPE_RECURRING:
            recurrence = self.recurrence.apply(self._recurrence_base)
            recurrence.kind, recurrence.title = KIND_TASK, ""
            try:  # タスクを保存する前に、繰り返しの入力を確かめる
                recurrence.task_id = "（確認用）"
                recurrence.validate()
            except ValidationError as e:
                show_error(self.err, str(e))
                return
        try:
            if self.original is None:
                task.validate()
                task = self.state.repo.add_task(task)
            else:
                self.state.repo.update_task(task)
            if new_progress != task.progress:
                self.state.repo.set_progress(task.id, new_progress, today)
            repo = self.state.repo
            if recurrence is not None:
                recurrence.task_id = task.id
                if recurrence.id:
                    repo.update_recurring(recurrence)
                else:
                    repo.add_recurring(recurrence)
            elif self.original is not None:
                for r in repo.recurring_of(task.id):  # 定期タスクでなくなったら、繰り返しの時間帯も消す
                    repo.delete_recurring(r.id)
        except ValidationError as e:
            show_error(self.name_err if e.field == "タスク名" else self.err, str(e))
            return
        except OSError as e:
            show_error(self.err, f"保存できませんでした: {e}")
            return
        confirm_done(self, self.state, task.id)
        self.saved = self.state.repo.get_task(task.id)
        self.state.tasks_changed.emit()
        self.state.worklogs_changed.emit()  # 定期の予定を描き直す
        self.accept()
