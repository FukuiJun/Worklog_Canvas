"""タスクの追加・編集ダイアログ（F-01）。"""
from __future__ import annotations

import copy
from dataclasses import replace

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFormLayout, QFrame, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit,
    QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from ..core.colors import UNCATEGORIZED_COLOR
from ..core.models import (
    KIND_TASK, PRIORITIES, STATUS_DONE, STATUSES, TASK_NAME_MAX, TASK_TYPES, TYPE_DAILY, TYPE_RECURRING, TYPE_WORK,
    Task, ValidationError,
)
from . import theme
from .state import AppState
from .widgets import (
    CategoryPicker, ColorPickerDialog, OptionalDateEdit, ProgressBarInput, RadioChoice, SegmentedChoice, color_icon,
    error_label, row_label, show_error,
)

LABEL_WIDTH = 92  # 見出しの列の幅（まとまりをまたいで左端をそろえる）


def _section(title: str) -> tuple[QFrame, QFormLayout]:
    """見出し付きの白いまとまり（カード）と、その中の入力欄の並び。"""
    box = QFrame()
    theme.card(box)
    box.setProperty("compact", True)
    lay = QVBoxLayout(box)
    lay.setContentsMargins(18, 12, 18, 14)
    lay.setSpacing(8)
    head = QLabel(title)
    head.setProperty("role", "sectionTitle")
    lay.addWidget(head)
    form = QFormLayout()
    form.setContentsMargins(0, 0, 0, 0)
    form.setHorizontalSpacing(14)
    form.setVerticalSpacing(8)
    form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
    lay.addLayout(form)
    return box, form


def _label(text: str) -> QLabel:
    label = row_label(text)
    label.setFixedWidth(LABEL_WIDTH)
    return label
from .worklog_dialog import confirm_done


class TaskDialog(QDialog):
    """task が None なら新規。duplicate_of を渡すと複製として新規作成。

    ┌ 業務タスクの追加 ─────────────────────────────┐
    │ [業務タスク|日常タスク|定期タスク]  説明1行          │
    │ ┌ 基本 ────────────────────────────┐ │
    │ │ タスク名 * [                    ]   │ │
    │ │ カテゴリ   [製品▾]→[回路▾] [管理…]   │ │
    │ │ 色         ● カテゴリの色（色を選ぶ…）  │ │
    │ └──────────────────────────────┘ │
    │ ┌ 予定 ┐ 開始日・完了予定日 / 期限・完了日（業務のみ） │
    │ ┌ 状況 ┐ ステータス・優先度・進捗率（業務のみ）        │
    │ ┌ メモ ┐                                          │
    │                          [キャンセル] [保存 Ctrl+Enter] │
    └─────────────────────────────────────┘
    """

    TYPE_LABELS = {TYPE_WORK: "業務タスク", TYPE_DAILY: "日常タスク", TYPE_RECURRING: "定期タスク"}
    TYPE_HINTS = {
        TYPE_WORK: "進捗率・完了予定日・期限を管理して、完了させるタスクです。",
        TYPE_DAILY: "メール対応・雑務など、終わりのない日々の作業です（進捗率・期限なし）。",
        TYPE_RECURRING: "朝会など、決まった時間に繰り返す作業です（進捗率・期限なし）。",
    }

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
        self._is_edit = task is not None

        # --- 種類 ---
        self.task_type = SegmentedChoice([(self.TYPE_LABELS[t], t) for t in TASK_TYPES])
        self.task_type.setAccessibleName("種類")
        self.task_type.setCurrentIndex(self.task_type.findData(base.task_type))
        self.type_hint = QLabel()
        self.type_hint.setWordWrap(True)
        self.type_hint.setProperty("role", "hint")
        type_row = QHBoxLayout()
        type_row.setSpacing(14)
        type_row.addWidget(self.task_type)
        type_row.addWidget(self.type_hint, 1)

        # --- 基本 ---
        self.basic_box, basic = _section("基本")
        self.name = QLineEdit(base.name)
        self.name.setMaxLength(TASK_NAME_MAX)
        self.name.setPlaceholderText("例: 温度保護回路の評価")
        self.name.setAccessibleName("タスク名")
        self.name_err = error_label()
        name_box = QWidget()
        nl = QVBoxLayout(name_box)
        nl.setContentsMargins(0, 0, 0, 0)
        nl.setSpacing(2)
        nl.addWidget(self.name)
        nl.addWidget(self.name_err)
        self.name.textEdited.connect(lambda _t: self._mark_name(False))
        basic.addRow(_label("タスク名 *"), name_box)

        # カテゴリ（選ぶと、その下の枝のプルダウンが横に出る）。増やす・直すのは「カテゴリの管理」で
        self.category_picker = CategoryPicker(state)
        self.category_picker.set_path(base.category_path)
        self.btn_manage = QPushButton("管理…")
        self.btn_manage.setToolTip("カテゴリと枝を追加・変更する画面を開きます（選んだものをこのタスクに使えます）")
        self.btn_manage.clicked.connect(self.open_category_manager)
        cat_box = QWidget()
        cl = QHBoxLayout(cat_box)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(8)
        cl.addWidget(self.category_picker, 1)
        cl.addWidget(self.btn_manage, 0, Qt.AlignTop)
        basic.addRow(_label("カテゴリ"), cat_box)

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
        basic.addRow(_label("色"), color_box)

        # --- 定期タスクの繰り返しの時間帯（タスクをメインにした定期の時間帯。1つ目を編集する） ---
        from .recurring_dialog import RecurrenceFields, default_recurrence
        linked = state.repo.recurring_of(task.id) if task else []
        self._recurrence_base = copy.deepcopy(linked[0]) if linked else default_recurrence(state)
        self.recurrence = RecurrenceFields(state, self._recurrence_base)
        self.recurrence_box = QGroupBox("繰り返しの時間帯（タイムラインに「定期の予定」として出ます）")
        rl = QVBoxLayout(self.recurrence_box)
        rl.addWidget(self.recurrence)

        # --- 予定（業務のみ） ---
        self.schedule_box, schedule = _section("予定")
        self.start_date, self.planned_end, self.deadline, self.done_date = (
            OptionalDateEdit(today=state.today) for _ in range(4))
        self.start_date.set_date(base.start_date)
        self.planned_end.set_date(base.planned_end)
        self.deadline.set_date(base.deadline)
        self.done_date.set_date(base.done_date)
        # 日付4項目は2行にまとめる（開始日・完了予定日 / 期限・完了日）
        self.dates_row1 = self._date_pair(self.start_date, "完了予定日", self.planned_end)
        self.dates_row2 = self._date_pair(self.deadline, "完了日", self.done_date)
        schedule.addRow(_label("開始日"), self.dates_row1)
        schedule.addRow(_label("期限"), self.dates_row2)

        # --- 状況（業務のみ） ---
        self.status_box, status_form = _section("状況")
        self.status = RadioChoice(STATUSES)
        self.status.setCurrentText(base.status)
        self.priority = RadioChoice(PRIORITIES)
        self.priority.setCurrentText(base.priority)
        self.progress = ProgressBarInput()
        self.progress.setValue(base.progress)
        status_form.addRow(_label("ステータス"), self.status)
        status_form.addRow(_label("優先度"), self.priority)
        status_form.addRow(_label("進捗率"), self.progress)

        # --- メモ ---
        self.memo_box, memo_form = _section("メモ")
        self.memo = QPlainTextEdit(base.memo)
        self.memo.setFixedHeight(72)
        self.memo.setPlaceholderText("手順・関係者・参考資料の場所など（週報には出ません）")
        memo_form.addRow(self.memo)

        self.err = error_label()
        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Cancel).setText("キャンセル")
        self.btn_save = QPushButton("保存")
        self.btn_save.setProperty("accent", True)
        self.btn_save.setDefault(True)
        self.btn_save.setToolTip("保存して閉じる（Ctrl+Enter）")
        buttons.addButton(self.btn_save, QDialogButtonBox.AcceptRole)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        for key in ("Ctrl+Return", "Ctrl+Enter"):
            QShortcut(QKeySequence(key), self, activated=self._save)

        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(0, 0, 4, 0)
        bl.setSpacing(10)
        for w in (self.basic_box, self.recurrence_box, self.schedule_box, self.status_box, self.memo_box):
            bl.addWidget(w)
        bl.addStretch()
        scroll = QScrollArea()  # 画面が低いPCでも、ボタンが隠れないように中身だけスクロールする
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(body)
        self.scroll = scroll

        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)
        lay.setSpacing(10)
        lay.addLayout(type_row)
        lay.addWidget(scroll, 1)
        lay.addWidget(self.err)
        lay.addWidget(buttons)
        self.status.currentTextChanged.connect(self._status_changed)
        self.task_type.currentIndexChanged.connect(self._type_changed)
        self.setMinimumWidth(720)
        self.saved: Task | None = None
        self._type_changed()
        self.name.setFocus()

    def current_type(self) -> str:
        return self.task_type.currentData()

    def field_visible(self, w: QWidget) -> bool:
        """入力欄が（種類に合わせて）出ているか。"""
        return w.isVisibleTo(self)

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
        self.schedule_box.setVisible(is_work)
        self.status_box.setVisible(is_work)
        self.recurrence_box.setVisible(kind == TYPE_RECURRING)
        self.type_hint.setText(self.TYPE_HINTS[kind])
        label = self.TYPE_LABELS.get(kind, "タスク")
        self.setWindowTitle(f"{label}の編集" if self._is_edit else f"{label}の追加")
        self._fit_height()

    def _fit_height(self) -> None:
        """中身に合わせて高さを決める（画面に収まらないときはスクロールする）。"""
        body = self.scroll.widget()
        body.adjustSize()
        want = body.sizeHint().height() + 140
        screen = self.screen().availableGeometry().height() if self.screen() else 900
        self.resize(max(self.width(), 720), min(want, int(screen * 0.9)))

    def _mark_name(self, invalid: bool) -> None:
        self.name.setProperty("invalid", invalid)
        self.name.style().unpolish(self.name)
        self.name.style().polish(self.name)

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
        c = ColorPickerDialog.get_color(self.task_color or self._category_color(), self, "タスクの色を選ぶ")
        if c:
            self.task_color = c
            self._show_task_color()

    def _clear_task_color(self) -> None:
        self.task_color = ""
        self._show_task_color()

    def open_category_manager(self) -> None:
        """カテゴリの管理を開く。「このカテゴリを使う」で閉じたら、それを選ぶ。閉じただけなら今の選択のまま。"""
        from .category_manager import CategoryManagerDialog
        current = self.category_picker.path()
        dlg = CategoryManagerDialog(self.state, self, select=current or None, pick=True)
        dlg.exec()
        self.category_picker.set_path(dlg.chosen_path if dlg.chosen_path else current)
        self._show_task_color()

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
            if e.field == "タスク名":
                self._mark_name(True)
                self.name.setFocus()
            return
        except OSError as e:
            show_error(self.err, f"保存できませんでした: {e}")
            return
        confirm_done(self, self.state, task.id)
        self.saved = self.state.repo.get_task(task.id)
        self.state.tasks_changed.emit()
        self.state.worklogs_changed.emit()  # 定期の予定を描き直す
        self.accept()
