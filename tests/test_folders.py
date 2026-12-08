"""フォルダ（入れ子の分類、最大4段）、タスク画面の入力欄の整理（日付2行・日常/定期は欄を減らす）、タスク一覧の右クリック。"""
import datetime as dt
import json
import os

import pytest

from worklog_canvas.core import csv_import, plan
from worklog_canvas.core.models import Category, FolderNode, Task, ValidationError
from worklog_canvas.core.repository import CategoryInUseError, DataFolder

D = dt.date


def _tree(folder):
    """フォルダの木を {名前: {子…}} の形に（比べやすくするため）。"""
    def node(n):
        return {c.name: node(c) for c in n.children}
    return {c.name: node(c) for c in folder.folder_tree()}


# --- データ ---
def test_old_data_becomes_two_level_folders(data_folder):
    """旧形式（カテゴリ＋サブカテゴリ）のデータは2段のフォルダとして読む。"""
    data_folder.root.mkdir(parents=True, exist_ok=True)
    (data_folder.root / "categories.json").write_text(json.dumps({"version": 1, "categories": [
        {"カテゴリ名": "設計", "色": "#2A78D6", "サブカテゴリ": ["回路", "基板"]},
        {"カテゴリ名": "試験", "色": "#EB6834"}]}, ensure_ascii=False), encoding="utf-8")
    assert _tree(data_folder) == {"設計": {"回路": {}, "基板": {}}, "試験": {}}
    t = Task.from_dict({"id": "T-0001", "タスク名": "x", "カテゴリ": "設計", "サブカテゴリ": "回路"})
    assert t.folder_path == ["設計", "回路"]
    assert Task.from_dict({"id": "T-0002", "タスク名": "y"}).folder_path == []


def test_new_format_keeps_old_keys_for_old_versions(data_folder):
    data_folder.add_folder(["製品A"])
    data_folder.add_folder(["製品A", "回路"])
    data_folder.add_folder(["製品A", "回路", "評価"])
    raw = json.loads((data_folder.root / "categories.json").read_text("utf-8"))["categories"][0]
    assert raw["サブカテゴリ"] == ["回路"]  # 旧版はここを読む
    assert raw["子フォルダ"] == [{"名前": "回路", "子": [{"名前": "評価", "子": []}]}]
    t = Task(id="T-1", name="温度保護", category="製品A", subfolders=["回路", "評価"])
    d = t.to_dict()
    assert (d["カテゴリ"], d["サブカテゴリ"], d["フォルダ"]) == ("製品A", "回路", ["製品A", "回路", "評価"])
    assert Task.from_dict(d).folder_path == ["製品A", "回路", "評価"]
    # 旧版がカテゴリを書き換えた（フォルダの項目が古い）ときは、カテゴリ・サブカテゴリを正とする
    d2 = dict(d, カテゴリ="製品B", サブカテゴリ="")
    assert Task.from_dict(d2).folder_path == ["製品B"]
    # 旧版でサブカテゴリだけ追加されたフォルダ定義も拾う
    raw2 = dict(raw, サブカテゴリ=["回路", "機構"])
    assert [c.name for c in Category.from_dict(raw2).children] == ["回路", "機構"]


def test_folder_rules(data_folder):
    data_folder.add_folder(["A"])
    assert data_folder.add_folder(["A", "B"]) is True
    assert data_folder.add_folder(["A", "B"]) is False  # 同名は増やさない
    data_folder.add_folder(["A", "B", "C"])
    data_folder.add_folder(["A", "B", "C", "D"])
    with pytest.raises(ValidationError):
        data_folder.add_folder(["A", "B", "C", "D", "E"])  # 5段目は不可
    with pytest.raises(ValidationError):
        data_folder.add_folder(["A", "x/y"])  # 「/」は使えない
    with pytest.raises(KeyError):
        data_folder.add_folder(["ない", "x"])
    with pytest.raises(ValidationError):
        Task(id="T-1", name="x", subfolders=["回路"]).validate()  # 一番上なしで下の段は不可
    with pytest.raises(ValidationError):
        Task(id="T-1", name="x", category="A", subfolders=["B", "C", "D", "E"]).validate()
    Task(id="T-1", name="x", category="A", subfolders=["B", "C", "D"]).validate()


def test_rename_delete_folder_only_when_unused(data_folder):
    data_folder.add_category(Category("設計", "#2A78D6", [FolderNode("回路", [FolderNode("評価")]), "基板"]))
    repo = data_folder.user("fukui")
    repo.add_task(Task(id="", name="温度保護", category="設計", subfolders=["回路", "評価"]))
    for path in (["設計", "回路"], ["設計", "回路", "評価"]):  # 下の段で使っていても不可
        with pytest.raises(CategoryInUseError):
            data_folder.rename_folder(path, "電気", repo.tasks)
        with pytest.raises(CategoryInUseError):
            data_folder.delete_folder(path, repo.tasks)
    data_folder.rename_folder(["設計", "基板"], "PCB", repo.tasks)
    with pytest.raises(ValidationError):
        data_folder.rename_folder(["設計", "PCB"], "回路", [])  # 同じ親に同名
    data_folder.delete_folder(["設計", "PCB"], repo.tasks)
    assert _tree(data_folder) == {"設計": {"回路": {"評価": {}}}}
    # 一番上の名前を変えても下のフォルダは付いていく
    data_folder.add_category(Category("試験", "#EB6834", ["温度"]))
    data_folder.rename_folder(["試験"], "評価", [])
    assert _tree(data_folder)["評価"] == {"温度": {}}


def test_csv_folder_column_and_old_columns(data_folder, tmp_path):
    p = tmp_path / "t.csv"
    p.write_bytes(("タスク名,フォルダ,カテゴリ,サブカテゴリ\n"
                   "温度保護,製品A/回路/評価,,\n"
                   "基板図,製品A＞基板,,\n"
                   "回路図,,設計,回路\n"
                   "メモ,,,\n"
                   "深すぎ,a/b/c/d/e,,\n").encode("utf-8"))
    r = csv_import.import_csv(p, data_folder, data_folder.user("fukui"))
    assert [t.folder_path for t in r.tasks] == [["製品A", "回路", "評価"], ["製品A", "基板"], ["設計", "回路"], []]
    assert [n for n, _ in r.skipped] == [6]  # 5段は取り込まない
    assert _tree(data_folder) == {"製品A": {"回路": {"評価": {}}, "基板": {}}, "設計": {"回路": {}}}
    assert "製品A ＞ 回路 ＞ 評価" in r.message()


def test_plan_groups_nested_folders():
    from types import SimpleNamespace
    ts = [Task("T-0001", "温度保護", category="製品A", subfolders=["回路", "評価"], status="進行中",
               start_date=D(2026, 12, 1), planned_end=D(2026, 12, 10)),
          Task("T-0002", "回路図", category="製品A", subfolders=["回路"], status="進行中",
               start_date=D(2026, 12, 2), planned_end=D(2026, 12, 5)),
          Task("T-0003", "筐体", category="製品A", subfolders=["機構"], status="進行中",
               start_date=D(2026, 12, 8), planned_end=D(2026, 12, 20)),
          Task("T-0004", "その他", status="進行中", start_date=D(2026, 12, 1), planned_end=D(2026, 12, 2))]
    m = [SimpleNamespace(username="u", display_name="U", ok=True, repo=SimpleNamespace(tasks=ts))]
    groups, _ = plan.build_plan(m, D(2026, 12, 8))
    a = groups[0]
    assert [g.name for g in groups] == ["製品A", plan.UNCATEGORIZED]
    assert [c.name for c in a.children] == ["回路", "機構"]
    circuit = a.children[0]
    assert [t.task.name for t in circuit.tasks] == ["回路図"] and circuit.children[0].key == "製品A/回路/評価"
    assert [t.task.name for t in circuit.children[0].tasks] == ["温度保護"]
    assert len(a.all_tasks()) == 3
    g, _ = plan.build_plan(m, D(2026, 12, 8), folder=("製品A", "回路"))
    assert sorted(t.task.name for t in g[0].all_tasks()) == ["回路図", "温度保護"]
    g, _ = plan.build_plan(m, D(2026, 12, 8), folder=(plan.UNCATEGORIZED,))
    assert [t.task.name for x in g for t in x.all_tasks()] == ["その他"]


def test_daily_task_has_no_status_priority_dates():
    t = Task(id="T-1", name="メール", task_type="日常", status="完了", priority="高",
             start_date=D(2026, 11, 1), done_date=D(2026, 11, 2))
    assert t.is_open  # 日常・定期タスクは完了させない
    t.clear_work_fields()
    assert (t.status, t.priority, t.start_date, t.done_date) == ("進行中", "中", None, None)


# --- 画面 ---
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
    data_folder.add_category(Category("設計", "#2A78D6", [FolderNode("回路", [FolderNode("評価")]), "基板"]))
    data_folder.add_category(Category("試験", "#EB6834"))
    repo = data_folder.user("fukui")
    repo.add_task(Task(id="", name="回路図", category="設計", subfolders=["回路"], status="進行中"))
    repo.add_task(Task(id="", name="基板図", category="設計", subfolders=["基板"]))
    repo.add_task(Task(id="", name="温度試験", category="試験"))
    w = MainWindow(AppState(data_folder, repo, Settings(), today=lambda: D(2026, 11, 18)))
    w.show()
    yield w
    w.close()


def _dialog(win, kind="業務", task=None):
    from worklog_canvas.ui.task_dialog import TaskDialog
    return TaskDialog(win.state, task, win, task_type=kind)


def _items(combo):
    return [combo.itemText(i) for i in range(combo.count())]


def test_dialog_folder_combo(win):
    dlg = _dialog(win)
    assert _items(dlg.folder_combo) == ["（なし）", "設計", "　└ 回路", "　　└ 評価", "　└ 基板", "試験"]
    assert dlg.folder_combo.path() == ()
    dlg.folder_combo.set_path(("設計", "回路", "評価"))
    dlg.name.setText("温度保護")
    dlg._save()
    t = win.state.repo.tasks[-1]
    assert t.folder_path == ["設計", "回路", "評価"]
    dlg2 = _dialog(win, task=t)  # 編集で開くと選ばれている
    assert dlg2.folder_combo.path() == ("設計", "回路", "評価")
    assert dlg2.folder_combo.currentText().endswith("評価")
    assert dlg2.folder_combo.display_text() == "設計 ＞ 回路 ＞ 評価"  # 閉じているときはパス全体
    dlg2.folder_combo.set_path(("消えた", "フォルダ"))  # 木にないパスも選べる（他の人が消した場合）
    assert dlg2.folder_combo.display_text() == "消えた ＞ フォルダ"


def test_dialog_new_folder(win, monkeypatch):
    from worklog_canvas.ui import task_dialog

    def fake_exec(self):
        assert self.place.currentData() == ("試験",)  # 選んでいるフォルダの下が初期値
        assert not self.form.isRowVisible(self.color_btn)  # 下の段には色がない
        self.name.setText("部品選定")
        self._save()
        return 1
    monkeypatch.setattr(task_dialog.FolderDialog, "exec", fake_exec)
    dlg = _dialog(win)
    dlg.folder_combo.set_path(("試験",))
    dlg._new_folder()
    assert dlg.folder_combo.path() == ("試験", "部品選定")
    assert _tree(win.state.folder)["試験"] == {"部品選定": {}}


def test_folder_dialog_top_level_has_color(win):
    from worklog_canvas.ui.task_dialog import FolderDialog
    dlg = FolderDialog(win.state, (), win)
    assert dlg.form.isRowVisible(dlg.color_btn)
    places = [dlg.place.itemData(i) for i in range(dlg.place.count())]
    assert ("設計", "回路", "評価") in places
    dlg.name.setText("製品B")
    dlg._save()
    assert dlg.created_path == ("製品B",) and "製品B" in win.state.category_colors


def test_dates_in_two_rows_and_hidden_for_daily(win):
    from PySide6.QtWidgets import QLabel
    work = _dialog(win, "業務")
    assert work.dates_row1.isAncestorOf(work.start_date) and work.dates_row1.isAncestorOf(work.planned_end)
    assert work.dates_row2.isAncestorOf(work.deadline) and work.dates_row2.isAncestorOf(work.done_date)
    assert [lb.text() for lb in work.dates_row1.findChildren(QLabel)] == ["完了予定日"]
    assert work.form.labelForField(work.dates_row1).text() == "開始日"
    assert work.form.labelForField(work.dates_row2).text() == "期限"
    for w in (work.status, work.priority, work.dates_row1, work.dates_row2):
        assert work.form.isRowVisible(w)
    for kind in ("日常", "定期"):
        dlg = _dialog(win, kind)
        for w in (dlg.status, dlg.priority, dlg.dates_row1, dlg.dates_row2, dlg.progress):
            assert not dlg.form.isRowVisible(w), kind
        assert dlg.form.isRowVisible(dlg.folder_combo.parentWidget())


def test_save_daily_task_drops_status_priority_dates(win):
    dlg = _dialog(win, "日常")
    dlg.name.setText("メール対応")
    dlg.priority.setCurrentText("高")
    dlg.start_date.set_date(D(2026, 11, 1))
    dlg._save()
    t = win.state.repo.tasks[-1]
    assert (t.status, t.priority, t.start_date, t.done_date) == ("進行中", "中", None, None)
    tab = win.task_list
    tab.select_task(t.id)
    from worklog_canvas.ui.task_list_tab import COLUMNS
    row = tab.table.currentRow()
    assert tab.table.item(row, COLUMNS.index("ステータス")).text() == "—"
    assert tab.table.item(row, COLUMNS.index("優先度")).text() == "—"


def test_task_list_folder_column_and_filter(win):
    from worklog_canvas.ui.task_list_tab import COLUMNS
    tab = win.task_list
    tab.select_task("T-0001")
    assert tab.table.item(tab.table.currentRow(), COLUMNS.index("フォルダ")).text() == "設計 ＞ 回路"
    assert "サブカテゴリ" not in COLUMNS
    assert _items(tab.f_category) == ["すべて", "設計", "　└ 回路", "　　└ 評価", "　└ 基板", "試験", "（未分類）"]
    tab.f_category.setCurrentText("設計")
    assert [t.id for t in tab.filtered_tasks()] == ["T-0001", "T-0002"]  # 下のフォルダも含む
    tab.f_category.setCurrentText("　└ 基板")
    assert [t.id for t in tab.filtered_tasks()] == ["T-0002"]
    win.state.reload_categories()  # 作り直しても選択は残る
    assert tab.f_category.currentText() == "　└ 基板"


def _row_pos(tab, task_id):
    tab.select_task(task_id)
    r = tab.table.currentRow()
    return tab.table.visualItemRect(tab.table.item(r, 1)).center()


def test_task_list_right_click_menu(win, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from worklog_canvas.ui import task_list_tab as tlt
    tab = win.task_list
    tab.table.clearSelection()
    menu = tab.build_context_menu(_row_pos(tab, "T-0003"))
    assert [a.objectName() for a in menu.actions() if a.objectName()] == ["edit", "duplicate", "delete"]
    assert tab.selected_task_id() == "T-0003"  # 右クリックした行が選ばれる
    opened = []

    class FakeDialog:
        def __init__(self, state, task, parent=None, initial=None, task_type=None):
            opened.append((task.id if task else None, initial.name if initial else None))
            self.saved = None

        def exec(self):
            return 0

        def setWindowTitle(self, _t):
            pass

    monkeypatch.setattr(tlt, "TaskDialog", FakeDialog)
    actions = {a.objectName(): a for a in menu.actions()}
    actions["edit"].trigger()
    actions["duplicate"].trigger()
    assert opened == [("T-0003", None), (None, "温度試験（コピー）")]
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    actions["delete"].trigger()
    assert "T-0003" not in {t.id for t in win.state.repo.tasks}
    # 行のないところでは出さない
    assert tab.build_context_menu(tab.table.viewport().rect().bottomRight()) is None


def test_settings_tree_shows_and_edits_folders(win, monkeypatch):
    from PySide6.QtWidgets import QInputDialog, QMessageBox
    from worklog_canvas.ui import task_dialog
    from worklog_canvas.ui.settings_dialog import SettingsDialog
    dlg = SettingsDialog(win.state, win)
    design = next(dlg.cat_list.topLevelItem(i) for i in range(dlg.cat_list.topLevelItemCount())
                  if dlg.cat_list.topLevelItem(i).data(0, 0x0100) == ("設計",))
    assert [design.child(i).text(0) for i in range(design.childCount())] == ["回路　（1 件）", "基板　（1 件）"]
    assert design.child(0).child(0).text(0) == "評価　（0 件）"  # 3段目も出る
    # 試験の下に追加
    dlg._fill_categories(("試験",))

    def fake_exec(self):
        self.name.setText("温度")
        self._save()
        return 1
    monkeypatch.setattr(task_dialog.FolderDialog, "exec", fake_exec)
    dlg._add_subfolder()
    assert _tree(win.state.folder)["試験"] == {"温度": {}}
    assert dlg._selected() == ("試験", "温度")
    # 使っていないフォルダは名前の変更・削除ができる
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("湿度", True))
    dlg._rename_folder()
    assert _tree(win.state.folder)["試験"] == {"湿度": {}}
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    dlg._delete_folder()
    assert _tree(win.state.folder)["試験"] == {}
    # 使っているフォルダ（の上）は削除できない
    dlg._fill_categories(("設計", "回路"))
    dlg._delete_folder()
    assert "使われているため" in dlg.cat_err.text()
    # 4段目の下には追加できない
    win.state.folder.add_folder(["設計", "回路", "評価", "温度"])
    dlg._fill_categories(("設計", "回路", "評価", "温度"))
    dlg._add_subfolder()
    assert "4段まで" in dlg.cat_err.text()


def test_no_estimate_field_and_actual_hours_in_task_list(win):
    """予定工数は廃止。タスク一覧には、かかった時間（メイン時間の累計）を「実績時間」として出す。"""
    from worklog_canvas.core.models import Worklog
    from worklog_canvas.ui.task_list_tab import COLUMNS
    assert "予定工数" not in COLUMNS
    dlg = _dialog(win)
    assert not hasattr(dlg, "estimate")
    repo = win.state.repo
    repo.add_worklog(Worklog("", D(2026, 11, 16), 540, 630, task_id="T-0001"))
    repo.add_worklog(Worklog("", D(2026, 11, 17), 600, 645, task_id="T-0001"))
    win.state.tasks_changed.emit()
    tab = win.task_list
    col = COLUMNS.index("実績時間")
    tab.select_task("T-0001")
    assert tab.table.item(tab.table.currentRow(), col).text() == "2.25h"
    tab.select_task("T-0003")
    assert tab.table.item(tab.table.currentRow(), col).text() == ""


def test_priority_highest(win):
    from worklog_canvas.core import timeline as tl
    dlg = _dialog(win)
    assert list(dlg.priority.buttons) == ["最高", "高", "中", "低"]
    dlg.name.setText("至急")
    dlg.priority.setCurrentText("最高")
    dlg._save()
    t = win.state.repo.tasks[-1]
    assert t.priority == "最高"
    assert DataFolder(win.state.folder.root).user("fukui").get_task(t.id).priority == "最高"
    assert [x.id for x in tl.sort_open_tasks([Task("A", "a", priority="高"), Task("B", "b", priority="最高")])] == ["B", "A"]


def test_progress_bar_and_number_are_linked(win):
    p = _dialog(win).progress
    p.setValue(40)
    assert (p.slider.value(), p.spin.value()) == (8, 40)
    p.slider.setValue(13)
    assert p.spin.value() == 65 and p.value5() == 65
    p.spin.setValue(72)  # 数値で入力（5の倍数でなくても打てる）
    assert p.slider.value() == 14 and p.value5() == 70
    p.spin.editingFinished.emit()
    assert p.spin.value() == 70


def test_progress_typed_number_is_saved(win):
    t = win.state.repo.get_task("T-0001")
    dlg = _dialog(win, task=t)
    dlg.progress.spin.setValue(35)
    dlg._save()
    assert win.state.repo.get_task("T-0001").progress == 35


def test_calendar_hover_marks_the_day_under_mouse(win):
    """カレンダーでマウスを置いた日を淡く色づける。週の始まり（日曜・月曜）はPCの設定によらず正しく日付を求める。"""
    from PySide6.QtCore import QDate, QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication, QCalendarWidget
    from worklog_canvas.ui.widgets import _CalendarHover
    dlg = _dialog(win)
    popup_cal = dlg.start_date.edit.calendarWidget()
    assert any(isinstance(c, _CalendarHover) for c in popup_cal.children())  # 日付欄のカレンダーに付いている
    for first_day in (Qt.Sunday, Qt.Monday):
        cal = QCalendarWidget()
        cal.setFirstDayOfWeek(first_day)
        hover = _CalendarHover(cal)
        cal.setCurrentPage(2026, 11)
        cal.resize(360, 260)
        cal.show()
        QApplication.processEvents()
        view = hover.view
        days = []
        pos_of = {}
        for r in range(view.model().rowCount()):
            for c in range(view.model().columnCount()):
                pos = view.visualRect(view.model().index(r, c)).center()
                d = hover.date_at(pos)
                if d is not None:
                    days.append(d)
                    pos_of[d.toString("yyyy-MM-dd")] = pos
        # 42日が1日ずつ続き、前の月の末と次の月の初めも正しい日付になる
        assert len(days) == 42 and all(days[k].addDays(1) == days[k + 1] for k in range(41)), first_day
        assert {"2026-10-31", "2026-11-01", "2026-11-30", "2026-12-01"} <= set(pos_of)
        pos = pos_of["2026-11-12"]
        ev = QMouseEvent(QEvent.MouseMove, QPointF(pos), QPointF(view.viewport().mapToGlobal(pos)),
                         Qt.NoButton, Qt.NoButton, Qt.NoModifier)
        QApplication.sendEvent(view.viewport(), ev)
        assert hover.hovered == QDate(2026, 11, 12)
        assert cal.dateTextFormat(QDate(2026, 11, 12)).background().color().name().upper() == "#E3F2FB"
        QApplication.sendEvent(view.viewport(), QEvent(QEvent.Leave))
        assert hover.hovered is None and cal.dateTextFormat(QDate(2026, 11, 12)).background().style() == Qt.NoBrush
        cal.close()
        cal.deleteLater()
    QApplication.processEvents()
