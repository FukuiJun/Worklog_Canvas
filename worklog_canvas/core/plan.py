"""全体予定（F-11）: 全メンバーの業務タスクを集めて、ガントチャート用にまとめる。

- カテゴリ（製品 → 分野 → 工程 …、最大4段）ごとに入れ子で束ねる（カテゴリなしは「（未分類）」）。
- 棒の期間: 開始日〜完了予定日。開始日がなければ完了予定日（なければ期限）の1日分、
  完了予定日がなければ期限まで。日付が1つもないタスクは「日付未設定」にまとめる。
- 対象は業務タスクだけ（日常・定期タスクは進捗を追わないので出さない）。
"""
from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass, field
from typing import Iterable

from . import timeutil as tu
from .models import STATUS_DONE, STATUS_NOT_STARTED, Task
from .timeline import add_months

UNCATEGORIZED = "（未分類）"
UPCOMING_DAYS = 14  # 「着手予定」とみなす日数（今日から2週間以内に開始）

# 状態の印
LATE = "遅れ"  # 完了予定日を過ぎた未完了
OVERDUE = "期限超過"  # 期限を過ぎた未完了
START_LATE = "着手遅れ"  # 開始日を過ぎても未着手
UPCOMING = "着手予定"  # 2週間以内に開始する未着手

# 状態での絞り込み
MODE_OPEN = "未完了"
MODE_UPCOMING = "これから着手（2週間以内）"
MODE_LATE = "遅れのみ"
MODE_ALL = "完了を含むすべて"
MODES = (MODE_OPEN, MODE_UPCOMING, MODE_LATE, MODE_ALL)

UNIT_DAY = "日"  # 約6週間を表示
UNIT_WEEK = "週"  # 約6か月を表示
UNITS = (UNIT_DAY, UNIT_WEEK)


@dataclass
class PlanTask:
    username: str
    member: str  # 担当者の表示名
    task: Task
    span: tuple[_dt.date, _dt.date] | None  # 棒の期間（日付がなければ None）
    flags: set[str] = field(default_factory=set)
    is_mine: bool = False

    @property
    def key(self) -> str:
        return f"{self.username}/{self.task.id}"


@dataclass
class PlanGroup:
    """カテゴリ（入れ子）。"""
    key: str  # 折りたたみの状態を覚えるための名前（例: 「製品A」「製品A/回路」）
    name: str
    category: str  # 色を決めるカテゴリ名（未分類は ""）
    tasks: list[PlanTask] = field(default_factory=list)  # 直下のタスク
    children: list["PlanGroup"] = field(default_factory=list)  # 下の段のカテゴリ

    def all_tasks(self) -> list[PlanTask]:
        out = list(self.tasks)
        for c in self.children:
            out += c.all_tasks()
        return out

    @property
    def span(self) -> tuple[_dt.date, _dt.date] | None:
        spans = [t.span for t in self.all_tasks() if t.span]
        if not spans:
            return None
        return min(s for s, _ in spans), max(e for _, e in spans)

    @property
    def avg_progress(self) -> int:
        ts = self.all_tasks()
        return round(sum(t.task.progress for t in ts) / len(ts)) if ts else 0

    @property
    def late_count(self) -> int:
        return sum(1 for t in self.all_tasks() if t.flags & {LATE, OVERDUE, START_LATE})


def bar_span(task: Task) -> tuple[_dt.date, _dt.date] | None:
    end = task.planned_end or task.deadline
    start = task.start_date or end
    if start is None:
        return None
    if end is None or end < start:
        end = start
    return start, end


def flags(task: Task, today: _dt.date) -> set[str]:
    if task.status == STATUS_DONE:
        return set()
    out = set()
    if task.planned_end and task.planned_end < today:
        out.add(LATE)
    if task.deadline and task.deadline < today:
        out.add(OVERDUE)
    if task.status == STATUS_NOT_STARTED and task.start_date:
        if task.start_date < today:
            out.add(START_LATE)
        elif task.start_date <= today + _dt.timedelta(days=UPCOMING_DAYS):
            out.add(UPCOMING)
    return out


def _match_mode(pt: PlanTask, mode: str) -> bool:
    if mode == MODE_ALL:
        return True
    if pt.task.status == STATUS_DONE:
        return False
    if mode == MODE_UPCOMING:
        return bool(pt.flags & {UPCOMING, START_LATE})
    if mode == MODE_LATE:
        return bool(pt.flags & {LATE, OVERDUE, START_LATE})
    return True


def _sort_key(pt: PlanTask):
    s = pt.span or (_dt.date.max, _dt.date.max)
    return s[0], s[1], pt.member, pt.task.id


def in_category(task: Task, path) -> bool:
    """task がカテゴリ path（枝を含むパス）の中にあるか。path が [「（未分類）」] ならカテゴリなしのタスク。"""
    if not path:
        return True
    path = list(path)
    if path == [UNCATEGORIZED]:
        return not task.category
    return task.category_path[:len(path)] == path


def build_plan(members: Iterable, today: _dt.date, me: str | None = None, member: str | None = None,
               category=None, mode: str = MODE_OPEN) -> tuple[list[PlanGroup], list[PlanTask]]:
    """members（team.Member の並び）から、カテゴリ（入れ子）→タスクの並びを作る。

    member はユーザー名、category はカテゴリのパス（枝を含む。その下すべてを含む。[「（未分類）」] も可）で絞り込む。
    戻り値: (日付のあるタスクのグループ, 日付未設定のタスク)
    """
    tasks: list[PlanTask] = []
    for m in members:
        if not getattr(m, "ok", True) or m.repo is None:
            continue
        if member and m.username != member:
            continue
        for t in m.repo.tasks:
            if not t.is_work or not in_category(t, category):
                continue
            pt = PlanTask(m.username, m.display_name, t, bar_span(t), flags(t, today), m.username == me)
            if _match_mode(pt, mode):
                tasks.append(pt)
    undated = sorted((t for t in tasks if t.span is None), key=_sort_key)
    roots: dict[str, PlanGroup] = {}
    for pt in sorted((t for t in tasks if t.span is not None), key=_sort_key):
        path = pt.task.category_path or [UNCATEGORIZED]
        g = roots.get(path[0])
        if g is None:
            g = roots[path[0]] = PlanGroup(path[0], path[0], pt.task.category)
        for k in range(1, len(path)):
            child = next((c for c in g.children if c.name == path[k]), None)
            if child is None:
                child = PlanGroup("/".join(path[:k + 1]), path[k], pt.task.category)
                g.children.append(child)
            g = child
        g.tasks.append(pt)

    def sort_children(g: PlanGroup) -> None:
        g.children.sort(key=lambda c: (c.span[0], c.name))
        for c in g.children:
            sort_children(c)

    ordered = sorted(roots.values(), key=lambda g: (g.name == UNCATEGORIZED, g.span[0], g.name))
    for g in ordered:
        sort_children(g)
    return ordered, undated


def view_range(anchor: _dt.date, unit: str) -> tuple[_dt.date, _dt.date]:
    """表示する期間。日: anchor の週の1週前から6週間。週: anchor の月から6か月。"""
    if unit == UNIT_WEEK:
        start = anchor.replace(day=1)
        return start, add_months(start, 6) - _dt.timedelta(days=1)
    start = tu.week_start(anchor) - _dt.timedelta(days=7)
    return start, start + _dt.timedelta(days=6 * 7 - 1)


def step(anchor: _dt.date, unit: str, direction: int) -> _dt.date:
    """前へ・次へ。日: 2週間ずつ。週: 1か月ずつ。"""
    if unit == UNIT_WEEK:
        return add_months(anchor.replace(day=1), direction)
    return anchor + _dt.timedelta(days=14 * direction)
