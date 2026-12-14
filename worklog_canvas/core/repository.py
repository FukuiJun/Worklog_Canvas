"""データフォルダと利用者ごとのデータ（仕様 5.2, F-01〜F-03, F-07）。

データフォルダの構成:
    <データフォルダ>/categories.json
    <データフォルダ>/users/<ユーザー名>/tasks.json
    <データフォルダ>/users/<ユーザー名>/worklogs.json
    <データフォルダ>/users/<ユーザー名>/weekly_notes.json
    <データフォルダ>/users/<ユーザー名>/profile.json

各ファイルの形式（例: tasks.json）:
    {"version": 1, "next_id": 4, "tasks": [ {タスク}, ... ]}
"""
from __future__ import annotations

import copy
import datetime as _dt
import os
from dataclasses import replace
from pathlib import Path
from typing import Callable, Iterable

from . import overlap, storage
from .models import (
    KIND_ONEOFF,
    KIND_TASK,
    ONEOFF_TITLE_MAX,
    Category,
    Branch,
    Profile,
    Task,
    ValidationError,
    WeeklyNote,
    Worklog,
    category_label,
    validate_category_name,
    validate_category_path,
)
from .colors import next_category_color

SCHEMA_VERSION = 1

TASKS_FILE = "tasks.json"
WORKLOGS_FILE = "worklogs.json"
WEEKLY_NOTES_FILE = "weekly_notes.json"
RECURRING_FILE = "recurring.json"  # 定期タスク（F-09）
PROFILE_FILE = "profile.json"
CATEGORIES_FILE = "categories.json"
USERS_DIR = "users"
USER_FILES = (TASKS_FILE, WORKLOGS_FILE, WEEKLY_NOTES_FILE, PROFILE_FILE, RECURRING_FILE)


class ReadOnlyError(PermissionError):
    """閲覧モード（他メンバーのデータ）で書き込もうとした。"""


class CategoryInUseError(ValueError):
    """自分のデータにそのカテゴリ（以下）を使うタスクがあるため、削除・名称変更できない。"""

    def __init__(self, name: str, count: int):
        super().__init__(f"カテゴリ「{name}」は {count} 件のタスクで使われているため、変更できません")
        self.count = count


def _today() -> _dt.date:
    return _dt.date.today()


def _next_id(meta_next: int | None, existing_ids: Iterable[str], prefix: str) -> int:
    n = max(1, int(meta_next or 1))
    for i in existing_ids:
        if i.startswith(prefix):
            try:
                n = max(n, int(i[len(prefix):]) + 1)
            except ValueError:
                pass
    return n


class DataFolder:
    """共有フォルダ上のデータフォルダ。"""

    def __init__(self, root: str | os.PathLike):
        self.root = Path(root)

    @property
    def users_dir(self) -> Path:
        return self.root / USERS_DIR

    @property
    def categories_path(self) -> Path:
        return self.root / CATEGORIES_FILE

    def list_usernames(self) -> list[str]:
        if not self.users_dir.is_dir():
            return []
        return sorted(p.name for p in self.users_dir.iterdir() if p.is_dir() and not p.name.startswith("."))

    def user(self, username: str, readonly: bool = False) -> "UserRepository":
        repo = UserRepository(self, username, readonly=readonly)
        repo.load()
        return repo

    # --- カテゴリ（全員共通） ---
    def load_categories(self) -> list[Category]:
        data = storage.read_json(self.categories_path, default={"categories": []})
        return [Category.from_dict(d) for d in data.get("categories", [])]

    def add_category(self, category: Category) -> bool:
        """カテゴリを追加する。読み込み直してから追記し、一時ファイル経由で置き換える。

        同名のカテゴリが既にあれば何もしないで False を返す。
        """
        category.validate()
        current = self.load_categories()
        if any(c.name == category.name for c in current):
            return False
        current.append(category)
        storage.atomic_write_json(
            self.categories_path,
            {"version": SCHEMA_VERSION, "categories": [c.to_dict() for c in current]},
        )
        return True

    def category_colors(self) -> dict[str, str]:
        return {c.name: c.color for c in self.load_categories()}

    def _write_categories(self, cats: list[Category]) -> None:
        storage.atomic_write_json(
            self.categories_path, {"version": SCHEMA_VERSION, "categories": [c.to_dict() for c in cats]})

    def set_category_color(self, name: str, color: str) -> None:
        """カテゴリの色を変える（使っているタスクがあっても変えられる。全員の画面の色が変わる）。"""
        current = self.load_categories()
        target = next((c for c in current if c.name == name), None)
        if target is None:
            raise KeyError(name)
        target.color = color.upper()
        target.validate()
        self._write_categories(current)

    def rename_category(self, old: str, new: str, own_tasks: Iterable[Task]) -> None:
        """カテゴリ名を変える。自分のデータにそのカテゴリを使うタスクが0件のときだけ可能（仕様 5.2）。"""
        used = sum(1 for t in own_tasks if t.category == old)
        if used:
            raise CategoryInUseError(old, used)
        current = self.load_categories()
        target = next((c for c in current if c.name == old), None)
        if target is None:
            raise KeyError(old)
        if new != old and any(c.name == new for c in current):
            raise ValidationError("カテゴリ名", f"カテゴリ「{new}」は既にあります")
        renamed = Category(new.strip(), target.color, target.children)
        renamed.validate()
        self._write_categories([renamed if c.name == old else c for c in current])

    def delete_category(self, name: str, own_tasks: Iterable[Task]) -> None:
        """カテゴリを削除する。自分のデータにそのカテゴリを使うタスクが0件のときだけ可能（仕様 5.2）。"""
        used = sum(1 for t in own_tasks if t.category == name)
        if used:
            raise CategoryInUseError(name, used)
        current = self.load_categories()
        if not any(c.name == name for c in current):
            raise KeyError(name)
        self._write_categories([c for c in current if c.name != name])

    # --- カテゴリ（入れ子の分類。一番上は Category、その下は Branch。全員共通） ---
    def category_tree(self) -> list[Category]:
        return self.load_categories()

    @staticmethod
    def _node(cats: list[Category], path) -> "Category | Branch | None":
        """path のカテゴリ（なければ None）。"""
        if not path:
            return None
        node = next((c for c in cats if c.name == path[0]), None)
        for name in path[1:]:
            if node is None:
                return None
            node = node.child(name)
        return node

    @staticmethod
    def _used(own_tasks: Iterable[Task], path) -> int:
        n = len(path)
        return sum(1 for t in own_tasks if t.category_path[:n] == list(path))

    def add_category_path(self, path, color: str | None = None) -> bool:
        """カテゴリを追加する。path の最後が新しいカテゴリの名前、それより前が親。

        一番上（製品）のときだけ色を使う（省略すると未使用の色）。同じ名前が既にあれば何もしないで False。
        """
        path = [validate_category_name(x) for x in path]
        validate_category_path(path)
        if len(path) == 1:
            colors = {c.color for c in self.load_categories()}
            return self.add_category(Category(path[0], color or next_category_color(colors)))
        current = self.load_categories()
        parent = self._node(current, path[:-1])
        if parent is None:
            raise KeyError(category_label(path[:-1]))
        if parent.child(path[-1]) is not None:
            return False
        parent.children.append(Branch(path[-1]))
        self._write_categories(current)
        return True

    def ensure_category_path(self, path, color: str | None = None) -> list[str]:
        """path の各段がなければ追加する（CSV取り込み用）。追加したカテゴリの表示名を返す。"""
        added = []
        for k in range(1, len(path) + 1):
            if self._node(self.load_categories(), path[:k]) is None:
                self.add_category_path(path[:k], color if k == 1 else None)
                added.append(category_label(path[:k]))
        return added

    def rename_category_path(self, path, new: str, own_tasks: Iterable[Task]) -> None:
        """カテゴリ名を変える。自分のデータで、そのカテゴリ以下を使うタスクが0件のときだけ。"""
        path = list(path)
        if len(path) == 1:
            return self.rename_category(path[0], new, own_tasks)
        used = self._used(own_tasks, path)
        if used:
            raise CategoryInUseError(category_label(path), used)
        new = validate_category_name(new)
        current = self.load_categories()
        parent = self._node(current, path[:-1])
        node = parent.child(path[-1]) if parent is not None else None
        if node is None:
            raise KeyError(category_label(path))
        if new != node.name and parent.child(new) is not None:
            raise ValidationError("カテゴリ名", f"カテゴリ「{new}」は既にあります")
        node.name = new
        self._write_categories(current)

    def delete_category_path(self, path, own_tasks: Iterable[Task]) -> None:
        """カテゴリを（下のカテゴリごと）削除する。自分のデータで、そのカテゴリ以下を使うタスクが0件のときだけ。"""
        path = list(path)
        if len(path) == 1:
            return self.delete_category(path[0], own_tasks)
        used = self._used(own_tasks, path)
        if used:
            raise CategoryInUseError(category_label(path), used)
        current = self.load_categories()
        parent = self._node(current, path[:-1])
        if parent is None or parent.child(path[-1]) is None:
            raise KeyError(category_label(path))
        parent.children = [c for c in parent.children if c.name != path[-1]]
        self._write_categories(current)

    def move_category_path(self, path, delta: int) -> bool:
        """同じ親の中で、カテゴリ（枝）の順番を delta 個ずらす（プルダウンの並び順になる）。

        端より先へは動かさない。動かしたら True。
        """
        path = list(path)
        current = self.load_categories()
        if len(path) == 1:
            siblings = current
        else:
            parent = self._node(current, path[:-1])
            if parent is None:
                raise KeyError(category_label(path))
            siblings = parent.children
        idx = next((i for i, c in enumerate(siblings) if c.name == path[-1]), None)
        if idx is None:
            raise KeyError(category_label(path))
        new = max(0, min(len(siblings) - 1, idx + delta))
        if new == idx:
            return False
        siblings.insert(new, siblings.pop(idx))
        self._write_categories(current)
        return True

    def add_category_outline(self, parent, text: str) -> list[list[str]]:
        """字下げした複数行の文字（1行1つ。字下げの深さで段を表す）から、parent の下にまとめて追加する。

        字下げは行頭の半角スペース・全角スペース・タブで数える（半角2つ＝全角1つ＝タブ1つ＝1段）。
        既にあるものはそのまま使う。追加したもののパスを返す。段の上限を超える・名前が正しくないときは
        何も追加せずに ValidationError。
        """
        parent = list(parent)
        paths = parse_category_outline(text, parent)
        for p in paths:
            validate_category_path(p)
        added = []
        for p in paths:
            if self._node(self.load_categories(), p) is None:
                self.add_category_path(p)
                added.append(p)
        return added


def _indent_level(line: str) -> tuple[int, str]:
    width = 0
    i = 0
    for i, ch in enumerate(line):
        if ch == " ":
            width += 1
        elif ch in ("　", "\t"):
            width += 2
        else:
            break
    else:
        return 0, ""
    return width // 2, line[i:].strip()


def parse_category_outline(text: str, parent=()) -> list[list[str]]:
    """字下げした複数行の文字を、parent からのパスの一覧にする（親が先）。空行は飛ばす。"""
    parent = list(parent)
    stack: list[str] = []
    paths: list[list[str]] = []
    for lineno, raw in enumerate(text.splitlines(), 1):
        if not raw.strip():
            continue
        level, name = _indent_level(raw.rstrip())
        for prefix in ("・", "-", "*", "•"):  # 箇条書きの記号は外す
            if name.startswith(prefix):
                name = name[len(prefix):].strip()
                break
        if level > len(stack):
            if not stack and level:
                raise ValidationError("カテゴリ名", f"{lineno}行目: 1行目は字下げしないでください")
            level = len(stack)  # 2段以上深く字下げしたときは、1段深いものとして扱う
        stack = stack[:level]
        name = validate_category_name(name)
        stack.append(name)
        p = parent + stack
        if p not in paths:
            paths.append(p)
    if not paths:
        raise ValidationError("カテゴリ名", "追加する名前を入力してください")
    return paths


class UserRepository:
    """1人分のデータ。変更系メソッドは呼ぶたびに該当ファイルへ自動保存する。"""

    def __init__(self, folder: DataFolder, username: str, readonly: bool = False,
                 today: Callable[[], _dt.date] = _today):
        self.folder = folder
        self.username = username
        self.readonly = readonly
        self._today = today
        self.tasks: list[Task] = []
        self.worklogs: list[Worklog] = []
        self.weekly_notes: list[WeeklyNote] = []
        self.recurring: list = []  # RecurringItem（定期タスク）
        self._next_recurring = 1
        self.profile = Profile(display_name=username)
        self._next_task = 1
        self._next_worklog = 1
        # 保存に失敗して、まだファイルに書けていないもの（ファイル名）。retry_pending() で再試行する。
        self.pending: set[str] = set()
        self.last_save_error: Exception | None = None
        self.on_save_state: Callable[["UserRepository"], None] | None = None

    # --- パス ---
    @property
    def dir(self) -> Path:
        return self.folder.users_dir / self.username

    def path(self, name: str) -> Path:
        return self.dir / name

    # --- 読み込み ---
    def load(self) -> None:
        t = storage.read_json(self.path(TASKS_FILE), default={})
        self.tasks = [Task.from_dict(d) for d in t.get("tasks", [])]
        self._next_task = _next_id(t.get("next_id"), (x.id for x in self.tasks), "T-")

        w = storage.read_json(self.path(WORKLOGS_FILE), default={})
        self.worklogs = [Worklog.from_dict(d) for d in w.get("worklogs", [])]
        self._next_worklog = _next_id(w.get("next_id"), (x.id for x in self.worklogs), "W-")

        n = storage.read_json(self.path(WEEKLY_NOTES_FILE), default={})
        self.weekly_notes = [WeeklyNote.from_dict(d) for d in n.get("weekly_notes", [])]

        p = storage.read_json(self.path(PROFILE_FILE), default=None)
        self.profile = Profile.from_dict(p) if p else Profile(display_name=self.username)

        from .recurring import RecurringItem
        r = storage.read_json(self.path(RECURRING_FILE), default={})
        self.recurring = [RecurringItem.from_dict(d) for d in r.get("recurring", [])]
        self._next_recurring = _next_id(r.get("next_id"), (x.id for x in self.recurring), "R-")

    # --- 保存 ---
    def _check_writable(self) -> None:
        if self.readonly:
            raise ReadOnlyError("閲覧モードでは編集できません")

    def _payload(self, name: str):
        if name == TASKS_FILE:
            return {"version": SCHEMA_VERSION, "next_id": self._next_task,
                    "tasks": [t.to_dict() for t in self.tasks]}
        if name == WORKLOGS_FILE:
            return {"version": SCHEMA_VERSION, "next_id": self._next_worklog,
                    "worklogs": [w.to_dict() for w in sorted(self.worklogs, key=lambda w: (w.date, w.start, w.id))]}
        if name == WEEKLY_NOTES_FILE:
            return {"version": SCHEMA_VERSION,
                    "weekly_notes": [n.to_dict() for n in sorted(self.weekly_notes, key=lambda n: n.week_start)]}
        if name == PROFILE_FILE:
            return self.profile.to_dict()
        if name == RECURRING_FILE:
            return {"version": SCHEMA_VERSION, "next_id": self._next_recurring,
                    "recurring": [r.to_dict() for r in self.recurring]}
        raise KeyError(name)

    def _save(self, name: str) -> bool:
        """name のファイルを保存する。

        書き込みに失敗（OSError）しても例外にはせず、画面の変更はそのまま保持して「未保存」として記録する
        （仕様9章: 画面下部に「未保存」を表示し、30秒ごとに再試行）。元のファイルは壊れない（AC-18）。
        """
        self._check_writable()
        try:
            storage.atomic_write_json(self.path(name), self._payload(name))
        except OSError as e:
            self.pending.add(name)
            self.last_save_error = e
            self._notify()
            return False
        if name in self.pending:
            self.pending.discard(name)
            self._notify()
        return True

    def _notify(self) -> None:
        if self.on_save_state:
            self.on_save_state(self)

    def retry_pending(self) -> bool:
        """未保存のファイルを保存し直す。すべて保存できたら True。"""
        for name in sorted(self.pending):
            self._save(name)
        return not self.pending

    def save_tasks(self) -> bool:
        return self._save(TASKS_FILE)

    def save_worklogs(self) -> bool:
        return self._save(WORKLOGS_FILE)

    def save_weekly_notes(self) -> bool:
        return self._save(WEEKLY_NOTES_FILE)

    def save_profile(self) -> bool:
        return self._save(PROFILE_FILE)

    def save_all(self) -> bool:
        return all([self.save_profile(), self.save_tasks(), self.save_worklogs(), self.save_weekly_notes()])

    # --- タスク（F-01） ---
    def get_task(self, task_id: str) -> Task:
        for t in self.tasks:
            if t.id == task_id:
                return t
        raise KeyError(task_id)

    def open_tasks(self) -> list[Task]:
        return [t for t in self.tasks if t.is_open]

    def add_task(self, task: Task) -> Task:
        """task.id は無視して自動採番する。保存したタスクを返す。"""
        self._check_writable()
        task = replace(task, id=f"T-{self._next_task:04d}")
        task.validate()
        self.tasks.append(task)
        self._next_task += 1
        self.save_tasks()
        return task

    def add_tasks(self, tasks: list[Task]) -> list[Task]:
        """複数のタスクをまとめて追加する（保存は1回）。1件でも不正なら何も追加しない。"""
        self._check_writable()
        added = []
        n = self._next_task
        for t in tasks:
            t = replace(t, id=f"T-{n:04d}")
            t.validate()
            added.append(t)
            n += 1
        if not added:
            return []
        self.tasks.extend(added)
        self._next_task = n
        self.save_tasks()
        return added

    def update_task(self, task: Task) -> None:
        """同じ id のタスクを置き換える（id は変更不可）。"""
        self._check_writable()
        task.validate()
        for i, t in enumerate(self.tasks):
            if t.id == task.id:
                self.tasks[i] = task
                break
        else:
            raise KeyError(task.id)
        self.save_tasks()

    def linked_worklogs(self, task_id: str) -> list[Worklog]:
        """メインまたはサブタスクとしてそのタスクを含む作業バー。"""
        return [w for w in self.worklogs if task_id in w.task_ids()]

    def delete_task(self, task_id: str) -> int:
        """タスクを削除する。紐づく作業バーのメイン・サブタスクは単発作業に変え、
        タイトルに元のタスク名を入れる。

        確認ダイアログは画面側で linked_worklogs() を見て出す。変換した作業バー数を返す。
        """
        self._check_writable()
        task = self.get_task(task_id)
        title = task.name[:ONEOFF_TITLE_MAX]
        linked = self.linked_worklogs(task_id)
        for w in linked:
            if w.kind == KIND_TASK and w.task_id == task_id:
                w.kind, w.task_id, w.title = KIND_ONEOFF, None, title
            for sub in w.subs:
                if sub.kind == KIND_TASK and sub.task_id == task_id:
                    sub.kind, sub.task_id, sub.title = KIND_ONEOFF, None, title
        if linked:
            self.save_worklogs()  # 先に作業バーを保存（途中で落ちても参照切れにならない）
        from .models import TYPE_RECURRING
        from .recurring import convert_task_to_oneoff
        if task.task_type == TYPE_RECURRING:  # 定期タスクは、その繰り返しの時間帯もいっしょに消す
            before = len(self.recurring)
            self.recurring = [r for r in self.recurring if not (r.kind == KIND_TASK and r.task_id == task_id)]
            if len(self.recurring) != before:
                self._save(RECURRING_FILE)
        elif convert_task_to_oneoff(self.recurring, task_id, task.name):
            self._save(RECURRING_FILE)
        self.tasks = [t for t in self.tasks if t.id != task_id]
        self.save_tasks()
        return len(linked)

    # --- 進捗率（F-03） ---
    def set_progress(self, task_id: str, value: int, today: _dt.date | None = None) -> Task:
        self._check_writable()
        task = self.get_task(task_id)
        task.set_progress(value, today or self._today())
        self.save_tasks()
        return task

    def set_status(self, task_id: str, status: str, today: _dt.date | None = None) -> Task:
        self._check_writable()
        task = self.get_task(task_id)
        task.set_status(status, today or self._today())
        self.save_tasks()
        return task

    # --- 作業バー（F-02） ---
    def get_worklog(self, worklog_id: str) -> Worklog:
        for w in self.worklogs:
            if w.id == worklog_id:
                return w
        raise KeyError(worklog_id)

    def worklogs_on(self, day: _dt.date) -> list[Worklog]:
        return sorted((w for w in self.worklogs if w.date == day), key=lambda w: (w.start, w.end, w.id))

    def worklogs_between(self, start: _dt.date, end: _dt.date) -> list[Worklog]:
        return sorted((w for w in self.worklogs if start <= w.date <= end),
                      key=lambda w: (w.date, w.start, w.end, w.id))

    def _validate_worklog(self, w: Worklog, exclude_id: str | None = None) -> None:
        w.validate()
        for task_id in w.task_ids():
            self.get_task(task_id)  # 存在しないタスクは KeyError
        same_day = [(x.id, x.start, x.end) for x in self.worklogs if x.date == w.date and x.id != exclude_id]
        overlap.check_no_overlap(w.start, w.end, same_day)

    def add_worklog(self, w: Worklog) -> Worklog:
        """w.id は無視して自動採番する。既存の作業バーと重なる場合は OverlapError。"""
        self._check_writable()
        w = replace(w, id=f"W-{self._next_worklog:06d}")
        self._validate_worklog(w)
        self.worklogs.append(w)
        self._next_worklog += 1
        self.save_worklogs()
        return w

    def update_worklog(self, w: Worklog) -> None:
        """移動・伸縮・編集。検証に失敗したら何も変更しない（操作前の状態のまま）。"""
        self._check_writable()
        self.get_worklog(w.id)
        self._validate_worklog(w, exclude_id=w.id)
        self.worklogs = [w if x.id == w.id else x for x in self.worklogs]
        self.save_worklogs()

    def restore_worklog(self, w: Worklog) -> None:
        """削除した作業バーを同じ id で戻す（元に戻す操作用）。"""
        self._check_writable()
        if any(x.id == w.id for x in self.worklogs):
            raise ValueError(f"作業バー {w.id} は既にあります")
        self._validate_worklog(w)
        self.worklogs.append(w)
        self.save_worklogs()

    def delete_worklog(self, worklog_id: str) -> Worklog:
        self._check_writable()
        w = self.get_worklog(worklog_id)
        self.worklogs = [x for x in self.worklogs if x.id != worklog_id]
        self.save_worklogs()
        return w

    # --- 定期タスク（F-09） ---
    def get_recurring(self, rid: str):
        for r in self.recurring:
            if r.id == rid:
                return r
        raise KeyError(rid)

    def _validate_recurring(self, item) -> None:
        item.validate()
        if item.kind == KIND_TASK:
            self.get_task(item.task_id)  # 存在しないタスクは KeyError

    def recurring_of(self, task_id: str) -> list:
        """そのタスクをメインにした定期の時間帯。"""
        return [r for r in self.recurring if r.kind == KIND_TASK and r.task_id == task_id]

    def add_recurring(self, item):
        """定期タスクを登録する（item.id は無視して自動採番）。"""
        self._check_writable()
        item = replace(item, id=f"R-{self._next_recurring:04d}", weekdays=list(item.weekdays))
        self._validate_recurring(item)
        self.recurring.append(item)
        self._next_recurring += 1
        self._save(RECURRING_FILE)
        return item

    def update_recurring(self, item) -> None:
        self._check_writable()
        self.get_recurring(item.id)
        self._validate_recurring(item)
        self.recurring = [item if r.id == item.id else r for r in self.recurring]
        self._save(RECURRING_FILE)

    def delete_recurring(self, rid: str) -> None:
        self._check_writable()
        self.get_recurring(rid)
        self.recurring = [r for r in self.recurring if r.id != rid]
        self._save(RECURRING_FILE)

    # --- 週次メモ ---
    def get_weekly_note(self, week_start: _dt.date) -> WeeklyNote:
        for n in self.weekly_notes:
            if n.week_start == week_start:
                return copy.copy(n)
        return WeeklyNote(week_start=week_start)

    def set_weekly_note(self, note: WeeklyNote) -> None:
        self._check_writable()
        note.validate()
        self.weekly_notes = [n for n in self.weekly_notes if n.week_start != note.week_start] + [note]
        self.save_weekly_notes()

    # --- プロフィール ---
    def set_display_name(self, name: str) -> None:
        self._check_writable()
        if not name or not name.strip():
            raise ValidationError("表示名", "表示名を入力してください")
        if len(name.strip()) > 20:
            raise ValidationError("表示名", "表示名は20文字以内で入力してください")
        self.profile = Profile(display_name=name.strip())
        self.save_profile()
