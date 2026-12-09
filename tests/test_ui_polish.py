"""画面の見直し: タスクの画面のまとまり・種類のボタン・Ctrl+Enter、タイムラインのショートカット・絞り込み・案内。"""
import datetime as dt
import os

import pytest

from worklog_canvas.core.models import Branch, Category, Task

D = dt.date
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture
def win(data_folder, tmp_path, monkeypatch):
    pytest.importorskip("PySide6.QtWidgets")
    from PySide6.QtWidgets import QApplication
    from worklog_canvas.core.settings import Settings
    from worklog_canvas.ui.app import MainWindow
    from worklog_canvas.ui.state import AppState
    QApplication.instance() or QApplication([])
    monkeypatch.setenv("WORKLOG_CANVAS_HOME", str(tmp_path / "home"))
    data_folder.add_category(Category("設計", "#2A78D6", [Branch("回路")]))
    repo = data_folder.user("fukui")
    repo.add_task(Task(id="", name="回路図", category="設計", branches=["回路"], status="進行中"))
    repo.add_task(Task(id="", name="基板図", category="設計"))
    repo.add_task(Task(id="", name="メール", task_type="日常", status="進行中"))
    w = MainWindow(AppState(data_folder, repo, Settings(), today=lambda: D(2026, 11, 18)))
    w.show()
    w.activateWindow()  # ショートカットは前面の画面でだけ効く
    from PySide6.QtTest import QTest
    QTest.qWaitForWindowActive(w, 1000)
    yield w
    w.close()


def _key(widget, key, mod=None):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    QTest.keyClick(widget, key, mod or Qt.NoModifier)


# --- タスクの画面 ---
def test_task_dialog_sections_and_type_buttons(win):
    from worklog_canvas.ui.task_dialog import TaskDialog
    dlg = TaskDialog(win.state, None, win, task_type="業務")
    assert [b.text() for b in dlg.task_type.buttons] == ["業務タスク", "日常タスク", "定期タスク"]
    assert dlg.basic_box.isAncestorOf(dlg.name) and dlg.basic_box.isAncestorOf(dlg.category_picker)
    assert dlg.status_box.isAncestorOf(dlg.progress) and dlg.memo_box.isAncestorOf(dlg.memo)
    assert dlg.windowTitle() == "業務タスクの追加" and "完了させる" in dlg.type_hint.text()
    dlg.task_type.buttons[1].click()  # 日常に切り替えると予定・状況のまとまりが消える
    assert dlg.current_type() == "日常" and dlg.windowTitle() == "日常タスクの追加"
    assert dlg.schedule_box.isHidden() and dlg.status_box.isHidden() and not dlg.memo_box.isHidden()
    dlg.task_type.buttons[2].click()
    assert not dlg.recurrence_box.isHidden()
    assert dlg.btn_manage.text() == "管理…"


def test_task_dialog_ctrl_enter_saves_and_marks_missing_name(win):
    from PySide6.QtGui import QKeySequence, QShortcut
    from worklog_canvas.ui.task_dialog import TaskDialog
    dlg = TaskDialog(win.state, None, win, task_type="業務")
    shortcuts = [sc for sc in dlg.findChildren(QShortcut) if sc.key() == QKeySequence("Ctrl+Return")]
    assert len(shortcuts) == 1
    shortcuts[0].activated.emit()
    assert dlg.saved is None and dlg.name.property("invalid") is True  # 名前がないと赤枠
    dlg.name.setText("新しい作業")
    dlg.name.textEdited.emit("新しい作業")
    assert dlg.name.property("invalid") is False
    shortcuts[0].activated.emit()
    assert dlg.saved is not None and dlg.saved.name == "新しい作業"


# --- タイムライン ---
def test_timeline_shortcuts(win):
    from PySide6.QtCore import Qt
    tab = win.timeline
    tab.set_mode("week")
    tab.canvas.setFocus()
    start = tab.visible_dates()[0]
    _key(tab.canvas, Qt.Key_Right)
    assert tab.visible_dates()[0] == start + dt.timedelta(days=7)
    _key(tab.canvas, Qt.Key_Left)
    _key(tab.canvas, Qt.Key_Left)
    assert tab.visible_dates()[0] == start - dt.timedelta(days=7)
    _key(tab.canvas, Qt.Key_T)
    assert tab.visible_dates()[0] == start
    _key(tab.canvas, Qt.Key_D)
    assert tab.mode == "day" and tab.btn_day.isChecked()
    _key(tab.canvas, Qt.Key_M)
    assert tab.mode == "month"
    _key(tab.month_view, Qt.Key_W)
    assert tab.mode == "week"
    assert "（←）" in tab.btn_prev.toolTip() and "（T）" in tab.btn_today.toolTip()
    # 文字の入力欄では効かない
    tab.panel_filter.setFocus()
    _key(tab.panel_filter, Qt.Key_D)
    assert tab.mode == "week" and tab.panel_filter.text() == "d"


def test_task_panel_filter_and_empty(win):
    tab = win.timeline

    def shown():
        return [tab.panel.item(i).text() for i in range(tab.panel.count()) if not tab.panel.item(i).isHidden()]
    assert shown() == ["回路図", "基板図", "メール"] or sorted(shown()) == sorted(["回路図", "基板図", "メール"])
    tab.panel_filter.setText("回路")  # カテゴリ（枝）の名前でも絞れる
    assert shown() == ["回路図"]
    tab.panel_filter.setText("設計")
    assert sorted(shown()) == ["回路図", "基板図"]
    tab.panel_filter.setText("ない")
    assert shown() == [] and not tab.panel_empty.isHidden() and "合うタスク" in tab.panel_empty.text()
    tab.panel_filter.clear()
    assert tab.panel_empty.isHidden()


def test_empty_timeline_hint(win):
    c = win.timeline.canvas
    painted = []
    orig = c._paint_empty_hint
    c._paint_empty_hint = lambda p: painted.append(True) or orig(p)
    c.grab()
    assert painted  # 記録がない週には案内を出す
    from worklog_canvas.core.models import Worklog
    win.state.repo.add_worklog(Worklog("", D(2026, 11, 18), 540, 600, task_id="T-0001"))
    painted.clear()
    c.grab()
    assert not painted


# --- 共通 ---
def test_top_bar_and_tab_shortcuts(win, monkeypatch):
    from PySide6.QtCore import Qt
    from worklog_canvas.ui import category_manager as cm
    opened = []
    monkeypatch.setattr(cm.CategoryManagerDialog, "exec", lambda self: opened.append(True) or 0)
    win.btn_categories.click()
    assert opened
    _key(win, Qt.Key_3, Qt.ControlModifier)
    assert win.tabs.currentIndex() == 2
    _key(win, Qt.Key_1, Qt.ControlModifier)
    assert win.tabs.currentIndex() == 0


def test_japanese_standard_buttons():
    pytest.importorskip("PySide6.QtWidgets")
    from PySide6.QtWidgets import QApplication, QDialogButtonBox
    from worklog_canvas.ui.app import install_japanese
    app = QApplication.instance() or QApplication([])
    if not install_japanese(app):
        pytest.skip("Qt の日本語訳がない環境")
    try:
        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        assert box.button(QDialogButtonBox.Cancel).text() != "Cancel"
    finally:
        from PySide6.QtCore import QTranslator
        for tr in app.findChildren(QTranslator):
            app.removeTranslator(tr)
