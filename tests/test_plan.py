"""全体予定（F-11）: 全メンバーの業務タスクのガントチャート。"""
import datetime as dt
import os
from types import SimpleNamespace

import pytest

from worklog_canvas.core import plan, team
from worklog_canvas.core.models import Task

D = dt.date
TODAY = D(2026, 11, 12)


def T(**kw):
    kw.setdefault("id", "T-0001")
    kw.setdefault("name", "x")
    return Task(**kw)


def test_bar_span_rules():
    assert plan.bar_span(T(start_date=D(2026, 11, 2), planned_end=D(2026, 11, 20))) == (D(2026, 11, 2), D(2026, 11, 20))
    assert plan.bar_span(T(planned_end=D(2026, 11, 20))) == (D(2026, 11, 20), D(2026, 11, 20))  # 開始日なし → 1日
    assert plan.bar_span(T(deadline=D(2026, 11, 30))) == (D(2026, 11, 30), D(2026, 11, 30))
    assert plan.bar_span(T(start_date=D(2026, 11, 2), deadline=D(2026, 11, 30))) == (D(2026, 11, 2), D(2026, 11, 30))
    assert plan.bar_span(T(start_date=D(2026, 11, 2))) == (D(2026, 11, 2), D(2026, 11, 2))
    assert plan.bar_span(T()) is None


def test_flags():
    f = plan.flags
    assert f(T(status="進行中", planned_end=D(2026, 11, 11)), TODAY) == {plan.LATE}
    assert f(T(status="進行中", deadline=D(2026, 11, 11)), TODAY) == {plan.OVERDUE}
    assert f(T(status="未着手", start_date=D(2026, 11, 10)), TODAY) == {plan.START_LATE}
    assert f(T(status="未着手", start_date=D(2026, 11, 26)), TODAY) == {plan.UPCOMING}  # 2週間以内
    assert f(T(status="未着手", start_date=D(2026, 11, 27)), TODAY) == set()
    assert f(T(status="完了", planned_end=D(2026, 11, 1), deadline=D(2026, 11, 1)), TODAY) == set()
    assert f(T(status="進行中", planned_end=TODAY), TODAY) == set()  # 当日はまだ遅れではない


def _member(username, display, tasks):
    return SimpleNamespace(username=username, display_name=display, ok=True, repo=SimpleNamespace(tasks=tasks))


@pytest.fixture
def members():
    a = [
        Task("T-0001", "回路図", category="設計", branches=["回路"], status="進行中", progress=40,
             start_date=D(2026, 11, 2), planned_end=D(2026, 11, 11)),
        Task("T-0002", "基板図", category="設計", branches=["基板"], status="未着手",
             start_date=D(2026, 11, 16), planned_end=D(2026, 11, 30)),
        Task("T-0003", "仕様まとめ", category="設計", status="完了", progress=100,
             start_date=D(2026, 10, 26), planned_end=D(2026, 10, 30)),
        Task("T-0004", "メール対応", task_type="日常", status="進行中"),
        Task("T-0005", "雑多な調査", status="進行中", start_date=D(2026, 11, 9), planned_end=D(2026, 11, 13)),
    ]
    b = [
        Task("T-0001", "温度試験", category="評価", status="進行中", progress=20,
             start_date=D(2026, 11, 4), deadline=D(2026, 11, 10)),
        Task("T-0002", "測定器の手配", category="評価", status="未着手"),
        Task("T-0003", "回路レビュー", category="設計", branches=["回路"], status="進行中", progress=80,
             start_date=D(2026, 11, 5), planned_end=D(2026, 11, 20)),
    ]
    return [_member("fukui", "福井", a), _member("sato", "佐藤", b),
            SimpleNamespace(username="x", display_name="読めない人", ok=False, repo=None)]


def test_build_plan_groups(members):
    groups, undated = plan.build_plan(members, TODAY, me="fukui")
    assert [g.name for g in groups] == ["設計", "評価", plan.UNCATEGORIZED]  # 未分類は最後
    design = groups[0]
    assert [c.name for c in design.children] == ["回路", "基板"]
    circuit = design.children[0]
    assert [(t.member, t.task.name) for t in circuit.tasks] == [("福井", "回路図"), ("佐藤", "回路レビュー")]
    assert circuit.tasks[0].is_mine and not circuit.tasks[1].is_mine
    assert design.tasks == []  # 完了の「仕様まとめ」は既定（未完了）では出ない
    assert design.span == (D(2026, 11, 2), D(2026, 11, 30))
    assert design.avg_progress == round((40 + 0 + 80) / 3) and design.late_count == 1  # 回路図が遅れ
    assert [t.task.name for t in undated] == ["測定器の手配"]
    names = [t.task.name for g in groups for t in g.all_tasks()]
    assert "メール対応" not in names  # 日常タスクは出さない


def test_build_plan_filters(members):
    groups, _ = plan.build_plan(members, TODAY, member="sato")
    assert {t.member for g in groups for t in g.all_tasks()} == {"佐藤"}
    groups, undated = plan.build_plan(members, TODAY, category=("評価",))
    assert [g.name for g in groups] == ["評価"] and [t.task.name for t in undated] == ["測定器の手配"]
    groups, _ = plan.build_plan(members, TODAY, category=(plan.UNCATEGORIZED,))
    assert [t.task.name for g in groups for t in g.all_tasks()] == ["雑多な調査"]
    groups, _ = plan.build_plan(members, TODAY, mode=plan.MODE_UPCOMING)
    assert [t.task.name for g in groups for t in g.all_tasks()] == ["基板図"]
    groups, _ = plan.build_plan(members, TODAY, mode=plan.MODE_LATE)
    assert sorted(t.task.name for g in groups for t in g.all_tasks()) == ["回路図", "温度試験"]
    groups, _ = plan.build_plan(members, TODAY, mode=plan.MODE_ALL)
    assert "仕様まとめ" in [t.task.name for g in groups for t in g.all_tasks()]


def test_view_range_and_step():
    assert plan.view_range(TODAY, plan.UNIT_DAY) == (D(2026, 11, 2), D(2026, 12, 13))  # 前の週から6週間
    assert plan.view_range(TODAY, plan.UNIT_WEEK) == (D(2026, 11, 1), D(2027, 4, 30))  # 6か月
    assert plan.step(TODAY, plan.UNIT_DAY, 1) == D(2026, 11, 26)
    assert plan.step(TODAY, plan.UNIT_WEEK, -1) == D(2026, 10, 1)


# --- 画面 ---
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture
def win(sample_folder, tmp_path, monkeypatch):
    pytest.importorskip("PySide6.QtWidgets")
    from PySide6.QtWidgets import QApplication
    from worklog_canvas.core.settings import Settings
    from worklog_canvas.ui.app import MainWindow
    from worklog_canvas.ui.state import AppState
    QApplication.instance() or QApplication([])
    monkeypatch.setenv("WORKLOG_CANVAS_HOME", str(tmp_path / "home"))
    w = MainWindow(AppState(sample_folder, sample_folder.user("fukui"), Settings(), today=lambda: TODAY))
    w.resize(1500, 900)
    w.show()
    w.tabs.setCurrentWidget(w.plan)
    QApplication.processEvents()
    yield w
    w.close()


def _task_rows(view):
    return [r for r in view.rows if r.item is not None]


def test_tab_shows_all_members_work_tasks(win):
    tab = win.plan
    assert win.tabs.tabText(win.tabs.indexOf(tab)) == "全体予定"
    assert tab._loaded
    members = {r.item.member for r in _task_rows(tab.view)}
    assert len(members) == 3  # サンプルの3名分
    assert all(r.item.task.is_work for r in _task_rows(tab.view))
    assert [tab.f_member.itemText(i) for i in range(tab.f_member.count())][0] == "すべて"
    tab.f_member.setCurrentIndex(tab.f_member.findData("fukui"))
    assert {r.item.username for r in _task_rows(tab.view)} == {"fukui"}
    assert all(r.item.is_mine for r in _task_rows(tab.view))
    tab.f_member.setCurrentIndex(0)
    tab.f_project.set_path(("治具",))
    assert {r.group.name for r in tab.view.rows if r.kind == "group"} == {"治具"}


def test_collapse_group_by_click(win):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    view = win.plan.view
    first = view.rows[0]
    assert first.kind == "group"
    n = len(view.rows)
    QTest.mouseClick(view, Qt.LeftButton, pos=QPoint(20, 10))
    assert first.group.key in view.collapsed and len(view.rows) == n - len(first.group.all_tasks())
    view.toggle(first.group.key)
    assert len(view.rows) == n


def test_tooltip_and_today_line(win):
    from PySide6.QtCore import QPointF
    from worklog_canvas.ui.plan_tab import ROW_H
    view = win.plan.view
    i = next(k for k, r in enumerate(view.rows) if r.item is not None and r.item.is_mine)
    text = view.tooltip_at(QPointF(100, i * ROW_H + ROW_H / 2))
    assert "担当: 福井" in text and "ダブルクリックで編集" in text
    j = next(k for k, r in enumerate(view.rows) if r.item is not None and not r.item.is_mine)
    assert "ダブルクリック" not in view.tooltip_at(QPointF(100, j * ROW_H + ROW_H / 2))
    g = view.geo()
    assert g.date_at(g.x(TODAY) + 1) == TODAY


def test_double_click_edits_only_own_task(win, monkeypatch):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from worklog_canvas.ui import task_dialog
    from worklog_canvas.ui.plan_tab import ROW_H
    opened = []
    monkeypatch.setattr(task_dialog.TaskDialog, "exec", lambda self: opened.append(self.original.id) or 0)
    view = win.plan.view
    i = next(k for k, r in enumerate(view.rows) if r.item is not None and r.item.is_mine)
    j = next(k for k, r in enumerate(view.rows) if r.item is not None and not r.item.is_mine)
    QTest.mouseDClick(view, Qt.LeftButton, pos=QPoint(100, j * ROW_H + 10))
    assert opened == []
    QTest.mouseDClick(view, Qt.LeftButton, pos=QPoint(100, i * ROW_H + 10))
    assert opened == [view.rows[i].item.task.id]


def test_own_changes_show_immediately(win):
    from worklog_canvas.core.models import Task as _Task
    repo = win.state.own_repo
    t = repo.add_task(_Task(id="", name="新しい計画", category="治具", start_date=D(2026, 11, 20),
                            planned_end=D(2026, 11, 27)))
    win.state.tasks_changed.emit()
    assert any(r.item.task.id == t.id and r.item.is_mine for r in _task_rows(win.plan.view))


def test_unreadable_member_message(win, monkeypatch):
    tab = win.plan
    real = team.load_members

    def broken(folder, me):
        ms = real(folder, me)
        return ms + [team.Member("ghost", "幽霊", None, "OSError: x")]
    monkeypatch.setattr(team, "load_members", broken)
    tab.reload()
    assert not tab.err.isHidden() and "幽霊" in tab.err.text()


def test_header_lines_up_with_chart_when_scrollbar_shows(win, sample_folder):
    """縦スクロールバーが出ても、見出しの日付とチャートの日付が同じ横位置になる（右ほどずれない）。"""
    import datetime as dt
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QApplication
    from worklog_canvas.core.models import Task
    repo = win.state.own_repo
    for k in range(30):  # 行を増やして縦スクロールバーを出す
        repo.add_task(Task(id="", name=f"追加{k}", category="治具", start_date=TODAY,
                           planned_end=TODAY + dt.timedelta(days=10)))
    win.state.tasks_changed.emit()
    tab = win.plan
    repaints = []
    tab.header.update = lambda *a: repaints.append(True)  # 幅が変わったら見出しを描き直す
    tab.reload()
    QApplication.processEvents()
    assert tab.scroll.verticalScrollBar().isVisible()
    from worklog_canvas.core import plan as core_plan
    for unit in core_plan.UNITS:
        tab.set_unit(unit)
        QApplication.processEvents()
        hg, vg = tab.header.geo(), tab.view.geo()
        for d in (vg.start, vg.start + dt.timedelta(days=40), vg.end):
            hx = tab.header.mapToGlobal(QPoint(round(hg.x(d)), 0)).x()
            vx = tab.view.mapToGlobal(QPoint(round(vg.x(d)), 0)).x()
            assert hx == vx, (unit, d)
    assert repaints
