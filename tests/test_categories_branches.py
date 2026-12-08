"""カテゴリと枝（カテゴリから枝分かれ、最大4段）・タスクの色、タスク画面の入力欄の整理（日付2行・日常/定期は欄を減らす）、タスク一覧の右クリック。"""
import datetime as dt
import json
import os

import pytest

from worklog_canvas.core import csv_import, plan
from worklog_canvas.core.models import Category, Branch, Task, ValidationError
from worklog_canvas.core.repository import CategoryInUseError, DataFolder

D = dt.date


def _tree(folder):
    """カテゴリの木を {名前: {子…}} の形に（比べやすくするため）。"""
    def node(n):
        return {c.name: node(c) for c in n.children}
    return {c.name: node(c) for c in folder.category_tree()}


# --- データ ---
def test_old_data_becomes_two_level_folders(data_folder):
    """旧形式（カテゴリ＋サブカテゴリ）のデータは2段のカテゴリとして読む。"""
    data_folder.root.mkdir(parents=True, exist_ok=True)
    (data_folder.root / "categories.json").write_text(json.dumps({"version": 1, "categories": [
        {"カテゴリ名": "設計", "色": "#2A78D6", "サブカテゴリ": ["回路", "基板"]},
        {"カテゴリ名": "試験", "色": "#EB6834"}]}, ensure_ascii=False), encoding="utf-8")
    assert _tree(data_folder) == {"設計": {"回路": {}, "基板": {}}, "試験": {}}
    t = Task.from_dict({"id": "T-0001", "タスク名": "x", "カテゴリ": "設計", "サブカテゴリ": "回路"})
    assert t.category_path == ["設計", "回路"]
    assert Task.from_dict({"id": "T-0002", "タスク名": "y"}).category_path == []


def test_new_format_keeps_old_keys_for_old_versions(data_folder):
    data_folder.add_category_path(["製品A"])
    data_folder.add_category_path(["製品A", "回路"])
    data_folder.add_category_path(["製品A", "回路", "評価"])
    raw = json.loads((data_folder.root / "categories.json").read_text("utf-8"))["categories"][0]
    assert raw["サブカテゴリ"] == ["回路"]  # 旧版はここを読む
    assert raw["枝"] == [{"名前": "回路", "枝": [{"名前": "評価", "枝": []}]}]
    t = Task(id="T-1", name="温度保護", category="製品A", branches=["回路", "評価"])
    d = t.to_dict()
    assert (d["カテゴリ"], d["サブカテゴリ"], d["カテゴリ階層"]) == ("製品A", "回路", ["製品A", "回路", "評価"])
    assert Task.from_dict(d).category_path == ["製品A", "回路", "評価"]
    # 旧版がカテゴリを書き換えた（カテゴリの項目が古い）ときは、カテゴリ・サブカテゴリを正とする
    d2 = dict(d, カテゴリ="製品B", サブカテゴリ="")
    assert Task.from_dict(d2).category_path == ["製品B"]
    # 旧版でサブカテゴリだけ追加されたカテゴリ定義も拾う
    raw2 = dict(raw, サブカテゴリ=["回路", "機構"])
    assert [c.name for c in Category.from_dict(raw2).children] == ["回路", "機構"]


def test_folder_rules(data_folder):
    data_folder.add_category_path(["A"])
    assert data_folder.add_category_path(["A", "B"]) is True
    assert data_folder.add_category_path(["A", "B"]) is False  # 同名は増やさない
    data_folder.add_category_path(["A", "B", "C"])
    data_folder.add_category_path(["A", "B", "C", "D"])
    with pytest.raises(ValidationError):
        data_folder.add_category_path(["A", "B", "C", "D", "E"])  # 5段目は不可
    with pytest.raises(ValidationError):
        data_folder.add_category_path(["A", "x/y"])  # 「/」は使えない
    with pytest.raises(KeyError):
        data_folder.add_category_path(["ない", "x"])
    with pytest.raises(ValidationError):
        Task(id="T-1", name="x", branches=["回路"]).validate()  # 一番上なしで下の段は不可
    with pytest.raises(ValidationError):
        Task(id="T-1", name="x", category="A", branches=["B", "C", "D", "E"]).validate()
    Task(id="T-1", name="x", category="A", branches=["B", "C", "D"]).validate()


def test_rename_delete_folder_only_when_unused(data_folder):
    data_folder.add_category(Category("設計", "#2A78D6", [Branch("回路", [Branch("評価")]), "基板"]))
    repo = data_folder.user("fukui")
    repo.add_task(Task(id="", name="温度保護", category="設計", branches=["回路", "評価"]))
    for path in (["設計", "回路"], ["設計", "回路", "評価"]):  # 下の段で使っていても不可
        with pytest.raises(CategoryInUseError):
            data_folder.rename_category_path(path, "電気", repo.tasks)
        with pytest.raises(CategoryInUseError):
            data_folder.delete_category_path(path, repo.tasks)
    data_folder.rename_category_path(["設計", "基板"], "PCB", repo.tasks)
    with pytest.raises(ValidationError):
        data_folder.rename_category_path(["設計", "PCB"], "回路", [])  # 同じ親に同名
    data_folder.delete_category_path(["設計", "PCB"], repo.tasks)
    assert _tree(data_folder) == {"設計": {"回路": {"評価": {}}}}
    # 一番上の名前を変えても下のカテゴリは付いていく
    data_folder.add_category(Category("試験", "#EB6834", ["温度"]))
    data_folder.rename_category_path(["試験"], "評価", [])
    assert _tree(data_folder)["評価"] == {"温度": {}}


def test_csv_category_path_and_old_sub_column(data_folder, tmp_path):
    p = tmp_path / "t.csv"
    p.write_bytes(("タスク名,カテゴリ,サブカテゴリ\n"
                   "温度保護,製品A/回路/評価,\n"
                   "基板図,製品A＞基板,\n"
                   "回路図,設計,回路\n"
                   "メモ,,\n"
                   "深すぎ,a/b/c/d/e,\n").encode("utf-8"))
    r = csv_import.import_csv(p, data_folder, data_folder.user("fukui"))
    assert [t.category_path for t in r.tasks] == [["製品A", "回路", "評価"], ["製品A", "基板"], ["設計", "回路"], []]
    assert [n for n, _ in r.skipped] == [6]  # 5段は取り込まない
    assert _tree(data_folder) == {"製品A": {"回路": {"評価": {}}, "基板": {}}, "設計": {"回路": {}}}
    assert "製品A ＞ 回路 ＞ 評価" in r.message()


def test_task_color_overrides_category_color():
    from worklog_canvas.core.colors import UNCATEGORIZED_COLOR, task_color
    cats = {"設計": "#2A78D6"}
    assert task_color(Task("T-1", "a", category="設計"), cats) == "#2A78D6"
    assert task_color(Task("T-1", "a", category="設計", color="#E34948"), cats) == "#E34948"  # タスクの色が優先
    assert task_color(Task("T-1", "a", color="#008300"), cats) == "#008300"
    assert task_color(Task("T-1", "a"), cats) == UNCATEGORIZED_COLOR
    t = Task.from_dict(Task("T-1", "a", color="#e34948").to_dict())
    assert t.color == "#E34948"
    assert Task.from_dict({"id": "T-2", "タスク名": "b"}).color == ""  # 古いデータ
    with pytest.raises(ValidationError):
        Task("T-1", "a", color="red").validate()


def test_set_category_color(data_folder):
    data_folder.add_category_path(["設計"], "#2A78D6")
    data_folder.set_category_color("設計", "#e34948")
    assert data_folder.category_colors()["設計"] == "#E34948"
    with pytest.raises(KeyError):
        data_folder.set_category_color("ない", "#000000")


def test_plan_groups_nested_folders():
    from types import SimpleNamespace
    ts = [Task("T-0001", "温度保護", category="製品A", branches=["回路", "評価"], status="進行中",
               start_date=D(2026, 12, 1), planned_end=D(2026, 12, 10)),
          Task("T-0002", "回路図", category="製品A", branches=["回路"], status="進行中",
               start_date=D(2026, 12, 2), planned_end=D(2026, 12, 5)),
          Task("T-0003", "筐体", category="製品A", branches=["機構"], status="進行中",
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
    g, _ = plan.build_plan(m, D(2026, 12, 8), category=("製品A", "回路"))
    assert sorted(t.task.name for t in g[0].all_tasks()) == ["回路図", "温度保護"]
    g, _ = plan.build_plan(m, D(2026, 12, 8), category=(plan.UNCATEGORIZED,))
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
    data_folder.add_category(Category("設計", "#2A78D6", [Branch("回路", [Branch("評価")]), "基板"]))
    data_folder.add_category(Category("試験", "#EB6834"))
    repo = data_folder.user("fukui")
    repo.add_task(Task(id="", name="回路図", category="設計", branches=["回路"], status="進行中"))
    repo.add_task(Task(id="", name="基板図", category="設計", branches=["基板"]))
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


def _levels(picker):
    """見えている段ごとの (選んでいる名前, 項目) 。"""
    return [(c.currentText(), [c.itemText(i) for i in range(c.count())])
            for c in picker.combos if not c.isHidden()]


def test_category_picker_branches_out(win):
    dlg = _dialog(win)
    p = dlg.category_picker
    assert _levels(p) == [("（なし）", ["（なし）", "設計", "試験"])]  # 最初はカテゴリだけ
    assert not dlg.btn_branch.isEnabled()  # カテゴリを選ぶまで枝は足せない
    p.combos[0].setCurrentIndex(p.combos[0].findData("設計"))
    assert _levels(p) == [("設計", ["（なし）", "設計", "試験"]), ("（枝なし）", ["（枝なし）", "回路", "基板"])]
    p.combos[1].setCurrentIndex(p.combos[1].findData("回路"))
    assert len(_levels(p)) == 3 and _levels(p)[2][1] == ["（枝なし）", "評価"]  # 枝の先にも枝が出る
    p.combos[2].setCurrentIndex(p.combos[2].findData("評価"))
    assert p.path() == ("設計", "回路", "評価") and len(_levels(p)) == 3  # 評価の先に枝はない
    p.combos[1].setCurrentIndex(p.combos[1].findData("基板"))  # 上の段を変えると下は選び直し
    assert p.path() == ("設計", "基板") and len(_levels(p)) == 2
    p.combos[0].setCurrentIndex(p.combos[0].findData("試験"))  # 枝のないカテゴリ
    assert p.path() == ("試験",) and len(_levels(p)) == 1
    p.set_path(("設計", "回路", "評価"))
    dlg.name.setText("温度保護")
    dlg._save()
    t = win.state.repo.tasks[-1]
    assert t.category_path == ["設計", "回路", "評価"]
    dlg2 = _dialog(win, task=t)  # 編集で開くと各段が選ばれている
    assert [x[0] for x in _levels(dlg2.category_picker)] == ["設計", "回路", "評価"]
    assert dlg2.category_picker.display_text() == "設計 ＞ 回路 ＞ 評価"
    dlg2.category_picker.set_path(("消えた", "枝"))  # 木にないパスも表示できる（他の人が消した場合）
    assert dlg2.category_picker.path() == ("消えた", "枝")


def test_add_branch_from_task_dialog(win, monkeypatch):
    from PySide6.QtWidgets import QInputDialog
    asked = []
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: asked.append(a[2]) or ("部品選定", True))
    dlg = _dialog(win)
    dlg.category_picker.set_path(("試験",))
    assert dlg.btn_branch.isEnabled()
    dlg._new_branch()
    assert "「試験」の下" in asked[0]
    assert dlg.category_picker.path() == ("試験", "部品選定")
    assert _tree(win.state.folder)["試験"] == {"部品選定": {}}
    win.state.folder.add_category_path(["設計", "回路", "評価", "温度"])
    win.state.reload_categories()
    dlg.category_picker.set_path(("設計", "回路", "評価", "温度"))
    assert not dlg.btn_branch.isEnabled()  # 4段目の先には足せない


def test_new_category_from_task_dialog(win, monkeypatch):
    from worklog_canvas.ui import task_dialog

    def fake_exec(self):
        assert self.windowTitle() == "カテゴリの追加" and self.form.isRowVisible(self.color_btn)
        self.name.setText("製品B")
        self._save()
        return 1
    monkeypatch.setattr(task_dialog.BranchDialog, "exec", fake_exec)
    dlg = _dialog(win)
    dlg._new_category()
    assert dlg.category_picker.path() == ("製品B",)


def test_task_color_in_dialog(win, monkeypatch):
    from PySide6.QtGui import QColor
    from worklog_canvas.ui.widgets import ColorPickerDialog
    dlg = _dialog(win)
    dlg.category_picker.set_path(("設計",))
    assert dlg.color_btn.text().startswith("カテゴリの色") and dlg.color_clear.isHidden()
    monkeypatch.setattr(ColorPickerDialog, "get_color", staticmethod(lambda *a, **k: "#E34948"))
    dlg._pick_task_color()
    assert dlg.task_color == "#E34948" and not dlg.color_clear.isHidden()
    dlg.name.setText("色つき")
    dlg._save()
    t = win.state.repo.tasks[-1]
    assert t.color == "#E34948" and win.state.task_color(t) == "#E34948"
    dlg2 = _dialog(win, task=t)
    dlg2._clear_task_color()
    dlg2._save()
    assert win.state.repo.get_task(t.id).color == ""
    assert win.state.task_color(win.state.repo.get_task(t.id)) == "#2A78D6"  # カテゴリの色に戻る


def test_folder_dialog_top_level_has_color(win):
    from worklog_canvas.ui.task_dialog import BranchDialog
    dlg = BranchDialog(win.state, (), win)
    assert dlg.windowTitle() == "カテゴリの追加"
    assert BranchDialog(win.state, ("設計",), win).windowTitle() == "枝の追加"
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
        assert dlg.form.isRowVisible(dlg.category_picker.parentWidget())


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
    assert tab.table.item(tab.table.currentRow(), COLUMNS.index("カテゴリ")).text() == "設計 ＞ 回路"
    assert "サブカテゴリ" not in COLUMNS
    assert _items(tab.f_category) == ["すべて", "設計", "　└ 回路", "　　└ 評価", "　└ 基板", "試験", "（未分類）"]
    tab.f_category.setCurrentText("設計")
    assert [t.id for t in tab.filtered_tasks()] == ["T-0001", "T-0002"]  # 下のカテゴリも含む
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


def test_settings_tree_shows_and_edits_categories(win, monkeypatch):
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
    monkeypatch.setattr(task_dialog.BranchDialog, "exec", fake_exec)
    dlg._add_branch()
    assert _tree(win.state.folder)["試験"] == {"温度": {}}
    assert dlg._selected() == ("試験", "温度")
    # 使っていないカテゴリは名前の変更・削除ができる
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("湿度", True))
    dlg._rename_category()
    assert _tree(win.state.folder)["試験"] == {"湿度": {}}
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    dlg._delete_category()
    assert _tree(win.state.folder)["試験"] == {}
    # 使っているカテゴリ（の上）は削除できない
    dlg._fill_categories(("設計", "回路"))
    dlg._delete_category()
    assert "使われているため" in dlg.cat_err.text()
    # 4段目の下には追加できない
    win.state.folder.add_category_path(["設計", "回路", "評価", "温度"])
    dlg._fill_categories(("設計", "回路", "評価", "温度"))
    dlg._add_branch()
    assert "4段まで" in dlg.cat_err.text()
    # カテゴリの色を変える（枝を選んでいてもそのカテゴリの色）
    from PySide6.QtGui import QColor
    from worklog_canvas.ui.widgets import ColorPickerDialog
    monkeypatch.setattr(ColorPickerDialog, "get_color", staticmethod(lambda *a, **k: "#008300"))
    dlg._change_color()
    assert win.state.category_colors["設計"] == "#008300"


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
