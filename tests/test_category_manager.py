"""カテゴリの管理画面（左に木、右に詳細。木の上で名前を入力・右クリック・並べ替え・まとめて追加）。"""
import datetime as dt
import os

import pytest

from worklog_canvas.core.models import Branch, Category, Task, ValidationError
from worklog_canvas.core.repository import parse_category_outline

D = dt.date
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _tree(folder):
    def node(n):
        return {c.name: node(c) for c in n.children}
    return {c.name: node(c) for c in folder.category_tree()}


def _order(folder, path=()):
    nodes = folder.category_tree()
    for name in path:
        nodes = next(n for n in nodes if n.name == name).children
    return [n.name for n in nodes]


# --- コア ---
def test_move_category_path(data_folder):
    for p in (["A"], ["B"], ["C"], ["A", "x"], ["A", "y"], ["A", "z"]):
        data_folder.add_category_path(p)
    assert data_folder.move_category_path(["C"], -1) is True
    assert _order(data_folder) == ["A", "C", "B"]
    assert data_folder.move_category_path(["A"], -1) is False  # 先頭より上へは動かない
    assert data_folder.move_category_path(["A", "x"], 1) is True
    assert _order(data_folder, ["A"]) == ["y", "x", "z"]
    assert data_folder.move_category_path(["A", "z"], 5) is False
    with pytest.raises(KeyError):
        data_folder.move_category_path(["A", "ない"], 1)


def test_parse_outline():
    text = "回路\n  設計\n  評価\n　　温度\n基板\n\t試作\n- 機構\n"
    assert parse_category_outline(text, ["製品A"]) == [
        ["製品A", "回路"], ["製品A", "回路", "設計"], ["製品A", "回路", "評価"], ["製品A", "回路", "評価", "温度"],
        ["製品A", "基板"], ["製品A", "基板", "試作"], ["製品A", "機構"]]
    # 深すぎる字下げは1段深いものとして扱う
    assert parse_category_outline("A\n      B") == [["A"], ["A", "B"]]
    with pytest.raises(ValidationError):
        parse_category_outline("  A")  # 1行目の字下げ
    with pytest.raises(ValidationError):
        parse_category_outline("A/B")
    with pytest.raises(ValidationError):
        parse_category_outline("\n  \n")


def test_add_category_outline(data_folder):
    data_folder.add_category_path(["製品A"])
    data_folder.add_category_path(["製品A", "回路"])
    added = data_folder.add_category_outline(["製品A"], "回路\n  設計\n基板")
    assert added == [["製品A", "回路", "設計"], ["製品A", "基板"]]  # 既にある「回路」はそのまま
    assert _tree(data_folder) == {"製品A": {"回路": {"設計": {}}, "基板": {}}}
    with pytest.raises(ValidationError):  # 段が多すぎるときは何も追加しない
        data_folder.add_category_outline(["製品A", "回路"], "X\n  Y\n    Z")
    assert "X" not in _tree(data_folder)["製品A"]["回路"]
    data_folder.add_category_outline([], "製品B\n  回路")  # 一番上にも作れる（色は自動）
    assert "製品B" in data_folder.category_colors()


# --- 画面 ---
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
    w = MainWindow(AppState(data_folder, repo, Settings(), today=lambda: D(2026, 11, 18)))
    w.show()
    yield w
    w.close()


@pytest.fixture
def mgr(win):
    from worklog_canvas.ui.category_manager import CategoryManagerDialog
    dlg = CategoryManagerDialog(win.state, win)
    dlg.show()
    yield dlg
    dlg.close()


def _process():
    from PySide6.QtWidgets import QApplication
    for _ in range(3):
        QApplication.processEvents()


def _rows(dlg):
    """木の見えている行を (字下げ付きの名前, 件数) で。"""
    from PySide6.QtWidgets import QTreeWidgetItemIterator
    out = []
    it = QTreeWidgetItemIterator(dlg.tree)
    while it.value():
        item = it.value()
        depth = 0
        p = item.parent()
        while p is not None:
            depth += 1
            p = p.parent()
        if not item.isHidden():
            out.append(("  " * depth + item.text(0), item.text(1)))
        it += 1
    return out


def test_tree_shows_categories_with_counts(mgr):
    assert _rows(mgr) == [("設計", "1 件"), ("  回路", "1 件"), ("    評価", "—"), ("  基板", "—"), ("試験", "—")]
    assert mgr.selected() is None and not mgr.fields.isVisibleTo(mgr)
    assert not mgr.btn_add_branch.isEnabled()  # 選ぶまで枝は足せない


def test_detail_panel(mgr):
    mgr.fill(("設計", "回路"))
    assert mgr.selected() == ("設計", "回路")
    assert mgr.kind_label.text() == "枝（2段目）"
    assert mgr.name_edit.text() == "回路" and not mgr.name_edit.isEnabled()  # 使っているので変えられない
    assert "使っているため" in mgr.lock_note.text() and not mgr.btn_delete.isEnabled()
    assert mgr.place_label.text() == "設計 ＞ 回路"
    assert "カテゴリ「設計」の色" in mgr.color_text.text() and mgr.btn_color.isHidden()
    assert mgr.btn_add_branch.isEnabled() and mgr.btn_child.isEnabled()
    mgr.fill(("試験",))
    assert mgr.kind_label.text() == "カテゴリ" and mgr.name_edit.isEnabled() and mgr.btn_delete.isEnabled()
    assert not mgr.btn_color.isHidden() and mgr.color_text.text() == "#EB6834"
    win_items = mgr._items
    assert win_items[("設計",)].isExpanded()


def test_add_category_inline(mgr, win):
    item = mgr.start_add(())
    assert item is not None and mgr.tree.currentItem() is item
    assert mgr.kind_label.text() == "新しいカテゴリ"
    item.setText(0, "製品B")  # 木の上で名前を入れて確定したのと同じ
    _process()
    assert "製品B" in _tree(win.state.folder) and mgr.selected() == ("製品B",)
    assert "製品B" in win.state.category_colors  # 色は空いている色が付く


def test_add_branch_inline_and_errors(mgr, win):
    mgr.fill(("試験",))
    item = mgr.start_add(("試験",))
    item.setText(0, "a/b")
    assert "使えません" in mgr.err.text() and mgr._new_item() is item  # 入力し直してもらう
    item.setText(0, "温度")
    _process()
    assert _tree(win.state.folder)["試験"] == {"温度": {}} and mgr.selected() == ("試験", "温度")
    item = mgr.start_add(("試験",))
    item.setText(0, "温度")
    assert "既にあります" in mgr.err.text()
    mgr._discard_new()
    assert mgr._new_item() is None
    # 4段目の下には足せない
    win.state.folder.add_category_path(["設計", "回路", "評価", "温度"])
    mgr.fill(("設計", "回路", "評価", "温度"))
    assert not mgr.btn_add_branch.isEnabled() and "4段まで" in mgr.btn_add_branch.toolTip()


def test_escape_cancels_new_row(mgr):
    from PySide6.QtWidgets import QAbstractItemDelegate
    mgr.start_add(())
    mgr._editor_closed(None, QAbstractItemDelegate.EndEditHint.RevertModelCache)
    _process()
    assert mgr._new_item() is None and [r[0] for r in _rows(mgr)][-1] == "試験"


def test_rename_inline_and_field(mgr, win):
    mgr.fill(("設計", "基板"))
    mgr._items[("設計", "基板")].setText(0, "筐体")  # 木の上で名前を変えた
    _process()
    assert set(_tree(win.state.folder)["設計"]) == {"回路", "筐体"} and mgr.selected() == ("設計", "筐体")
    mgr.name_edit.setText("機構")
    assert mgr.btn_rename.isEnabled()
    mgr.btn_rename.click()
    _process()
    assert set(_tree(win.state.folder)["設計"]) == {"回路", "機構"}
    # 使っているものは木の上でも変えられない
    from PySide6.QtCore import Qt
    assert not mgr._items[("設計", "回路")].flags() & Qt.ItemIsEditable
    assert mgr.rename(("設計", "回路"), "X") is False and "使われているため" in mgr.err.text()


def test_move_up_down(mgr, win):
    mgr.fill(("設計", "基板"))
    assert mgr.btn_up.isEnabled() and not mgr.btn_down.isEnabled()
    mgr.btn_up.click()
    assert _order(win.state.folder, ["設計"]) == ["基板", "回路"]
    assert mgr.selected() == ("設計", "基板") and not mgr.btn_up.isEnabled()
    assert [r[0] for r in _rows(mgr)][:3] == ["設計", "  基板", "  回路"]
    # カテゴリの順番はプルダウンの順番になる
    mgr.fill(("試験",))
    mgr.move(-1)
    from worklog_canvas.ui.widgets import CategoryPicker
    picker = CategoryPicker(win.state)
    assert [picker.combos[0].itemText(i) for i in range(picker.combos[0].count())] == ["（なし）", "試験", "設計"]


def test_change_color(mgr, win, monkeypatch):
    from worklog_canvas.ui.widgets import ColorPickerDialog
    monkeypatch.setattr(ColorPickerDialog, "get_color", staticmethod(lambda *a, **k: "#2C963A"))
    mgr.fill(("試験",))
    mgr.btn_color.click()
    assert win.state.category_colors["試験"] == "#2C963A" and mgr.color_text.text() == "#2C963A"


def test_delete(mgr, win, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(a[2]) or QMessageBox.Yes)
    win.state.folder.add_category_path(["試験", "温度"])
    mgr.fill(("試験",))
    assert mgr.delete_selected() is True
    assert "この下の枝 1 個も一緒に" in asked[0]
    assert "試験" not in _tree(win.state.folder) and mgr.selected() == ("設計",)  # 隣を選ぶ
    mgr.fill(("設計",))  # 使っているものは消せない
    assert mgr.delete_selected() is False and "設計" in _tree(win.state.folder)


def test_bulk_add(mgr, win, monkeypatch):
    from worklog_canvas.ui.category_manager import BulkAddDialog
    dlg = BulkAddDialog(win.state, ("設計",), mgr)
    dlg.text.setPlainText("回路\n  設計\n機構")
    assert dlg.preview.topLevelItemCount() == 2
    assert dlg.preview.topLevelItem(0).text(0) == "回路（既にあります）"
    assert dlg.preview.topLevelItem(0).child(0).text(0) == "設計"
    ok = dlg.buttons.button(dlg.buttons.StandardButton.Ok)
    assert ok.isEnabled() and ok.text() == "2 個を追加"
    dlg.text.setPlainText("  X")
    assert not ok.isEnabled() and "字下げ" in dlg.err.text()

    def fake_exec(self):
        self.text.setPlainText("回路\n  設計\n機構")
        self._save()
        return 1
    monkeypatch.setattr(BulkAddDialog, "exec", fake_exec)
    mgr.fill(("設計",))
    added = mgr.bulk_add(("設計",))
    assert added == [["設計", "回路", "設計"], ["設計", "機構"]]
    assert _tree(win.state.folder)["設計"]["回路"] == {"評価": {}, "設計": {}}
    assert mgr.selected() == ("設計", "回路", "設計")


def test_filter(mgr):
    mgr.filter.setText("評価")
    assert [r[0] for r in _rows(mgr)] == ["設計", "  回路", "    評価"]
    mgr.filter.clear()
    assert len(_rows(mgr)) == 5


def test_context_menu(mgr):
    def texts(menu):
        return [a.text().split("\t")[0] for a in menu.actions() if not a.isSeparator()]
    mgr.fill(("試験",))
    menu = mgr.build_context_menu(mgr._items[("試験",)])
    assert texts(menu) == ["この下に枝を追加", "この下にまとめて追加…", "名前を変更", "色を変更…", "上へ", "下へ", "削除"]
    acts = {a.text().split("\t")[0]: a for a in menu.actions()}
    assert acts["上へ"].isEnabled() and not acts["下へ"].isEnabled() and acts["削除"].isEnabled()
    menu = mgr.build_context_menu(mgr._items[("設計", "回路")])
    acts = {a.text().split("\t")[0]: a for a in menu.actions()}
    assert "色を変更…" not in acts and not acts["削除"].isEnabled() and not acts["名前を変更"].isEnabled()
    assert texts(mgr.build_context_menu(None)) == ["カテゴリを追加", "まとめて追加…"]


def test_readonly(win, data_folder):
    from worklog_canvas.ui.category_manager import CategoryManagerDialog
    other = data_folder.user("fukui", readonly=True)
    win.state.own_repo = other
    dlg = CategoryManagerDialog(win.state, win, select=("試験",))
    assert not dlg.readonly_note.isHidden()
    assert not dlg.btn_add_cat.isEnabled() and not dlg.btn_delete.isEnabled() and not dlg.name_edit.isEnabled()
    assert dlg.start_add(()) is None
