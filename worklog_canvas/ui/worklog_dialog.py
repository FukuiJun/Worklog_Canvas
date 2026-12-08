"""作業バーの編集ダイアログ（F-02）。"""
from __future__ import annotations

import copy
from dataclasses import replace

from PySide6.QtWidgets import (
    QButtonGroup, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QPlainTextEdit, QRadioButton, QVBoxLayout, QWidget,
)

from ..core import timeline as tl
from ..core.models import KIND_ONEOFF, KIND_TASK, ONEOFF_TITLE_MAX, STATUS_DONE, ValidationError, Worklog
from ..core.overlap import OverlapError
from .state import AppState
from .widgets import ProgressBarInput, TimeCombo, color_icon, error_label, row_label, show_error


def confirm_done(parent, state: AppState, task_id: str) -> None:
    """進捗率を100にしたとき、ステータスを完了にするか確認する（F-03）。"""
    task = state.repo.get_task(task_id)
    if task.needs_done_confirmation():
        ans = QMessageBox.question(parent, "Worklog Canvas",
                                   f"「{task.name}」の進捗率が100%になりました。\nステータスを「完了」にしますか？")
        if ans == QMessageBox.Yes:
            state.repo.set_status(task_id, STATUS_DONE, state.today())


class WorklogDialog(QDialog):
    def __init__(self, state: AppState, worklog: Worklog, parent=None):
        super().__init__(parent)
        self.setWindowTitle("作業バーの編集")
        self.state = state
        self.original = worklog
        tasks_by_id = state.tasks_by_id()
        self._tasks_by_id = tasks_by_id
        # 選べるタスク: 未完了 + 現在使っているタスク（完了済みでも）
        used = worklog.task_ids()
        self._choices = tl.sort_open_tasks(state.repo.tasks) + \
            [t for t in state.repo.tasks if not t.is_open and t.id in used]

        form = QFormLayout()
        # 種別
        kind_box = QWidget()
        kl = QHBoxLayout(kind_box)
        kl.setContentsMargins(0, 0, 0, 0)
        self.rb_task = QRadioButton("タスク")
        self.rb_oneoff = QRadioButton("単発作業")
        grp = QButtonGroup(self)
        grp.addButton(self.rb_task)
        grp.addButton(self.rb_oneoff)
        kl.addWidget(self.rb_task)
        kl.addWidget(self.rb_oneoff)
        kl.addStretch()
        form.addRow("種別", kind_box)
        self.task_combo = self._task_combo()
        form.addRow("タスク", self.task_combo)
        self.title_edit = QLineEdit(worklog.title)
        self.title_edit.setMaxLength(ONEOFF_TITLE_MAX)
        form.addRow("タイトル", self.title_edit)
        # 時刻
        tbox = QWidget()
        tlay = QHBoxLayout(tbox)
        tlay.setContentsMargins(0, 0, 0, 0)
        self.start_combo, self.end_combo = TimeCombo(), TimeCombo()
        self.start_combo.set_minutes(worklog.start)
        self.end_combo.set_minutes(worklog.end)
        tlay.addWidget(self.start_combo)
        tlay.addWidget(QLabel("〜"))
        tlay.addWidget(self.end_combo)
        tlay.addStretch()
        form.addRow(f"時刻（{worklog.date:%Y/%m/%d}）", tbox)
        self.memo = QPlainTextEdit(worklog.memo)
        self.memo.setFixedHeight(60)
        form.addRow("メモ", self.memo)
        self.progress = ProgressBarInput()
        form.addRow(row_label("進捗率（タスク）"), self.progress)

        self.err = error_label()
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(self.err)
        lay.addWidget(buttons)

        if worklog.kind == KIND_TASK:
            self.rb_task.setChecked(True)
            idx = self.task_combo.findData(worklog.task_id)
            self.task_combo.setCurrentIndex(max(idx, 0))
        else:
            self.rb_oneoff.setChecked(True)
        self.rb_task.toggled.connect(self._sync_kind)
        self.task_combo.currentIndexChanged.connect(self._load_progress)
        self._sync_kind()
        self._load_progress()
        self.setMinimumWidth(480)

    def _task_combo(self) -> QComboBox:
        c = QComboBox()
        for t in self._choices:
            c.addItem(color_icon(self.state.task_color(t)), t.name, t.id)
        return c

    # --- 表示の同期 ---
    def _sync_kind(self) -> None:
        is_task = self.rb_task.isChecked()
        self.task_combo.setEnabled(is_task)
        self.title_edit.setEnabled(not is_task)
        self.progress.setEnabled(is_task and self.task_combo.count() > 0)

    def _load_progress(self) -> None:
        tid = self.task_combo.currentData()
        if tid:
            self.progress.setValue(self.state.repo.get_task(tid).progress)

    # --- 保存 ---
    def build(self) -> Worklog:
        if self.rb_task.isChecked():
            kind, task_id, title = KIND_TASK, self.task_combo.currentData(), ""
        else:
            kind, task_id, title = KIND_ONEOFF, None, self.title_edit.text().strip()
        # サブタスクの機能は廃止（v0.17）。以前に記録した分はデータに残すだけで、表示・集計しない。
        # メインと同じタスクになったものだけ外す（データとして矛盾しないように）
        subs = [copy.deepcopy(x) for x in self.original.subs
                if not (kind == KIND_TASK and x.kind == KIND_TASK and x.task_id == task_id)]
        return replace(self.original, kind=kind, task_id=task_id, title=title,
                       start=self.start_combo.minutes(), end=self.end_combo.minutes(),
                       memo=self.memo.toPlainText(), subs=subs)

    def _save(self) -> None:
        new = self.build()
        try:
            if new != self.original:
                self.state.editor.update(new, "編集")
                self.state.worklogs_changed.emit()
            if new.kind == KIND_TASK and self.progress.isEnabled():
                value = self.progress.value5()
                if value != self.state.repo.get_task(new.task_id).progress:
                    self.state.repo.set_progress(new.task_id, value, self.state.today())
                    confirm_done(self, self.state, new.task_id)
                    self.state.tasks_changed.emit()
        except (ValidationError, OverlapError) as e:
            show_error(self.err, str(e))
            return
        except OSError as e:
            show_error(self.err, f"保存できませんでした: {e}")
            return
        self.accept()
