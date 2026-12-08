"""データモデルと入力検証（仕様 5.2）。

JSONのキー名は仕様 5.2 の項目名（日本語）をそのまま使う。
"""
from __future__ import annotations

import datetime as _dt
import re
from dataclasses import dataclass, field

from . import timeutil as tu

# --- 列挙値 -------------------------------------------------------------
STATUS_NOT_STARTED = "未着手"
STATUS_IN_PROGRESS = "進行中"
STATUS_ON_HOLD = "保留"
STATUS_DONE = "完了"
STATUSES = (STATUS_NOT_STARTED, STATUS_IN_PROGRESS, STATUS_ON_HOLD, STATUS_DONE)

PRIORITIES = ("最高", "高", "中", "低")

# タスクの種類
TYPE_WORK = "業務"  # 業務タスク: 進捗率・完了予定日・期限を持ち、完了させる
TYPE_DAILY = "日常"  # 日常タスク: メール対応・雑務など終わりのない日々の作業（進捗率・日付なし）
TYPE_RECURRING = "定期"  # 定期タスク: 繰り返しの時間帯（定期の予定）を持つ（進捗率・日付なし）
TASK_TYPES = (TYPE_WORK, TYPE_DAILY, TYPE_RECURRING)

KIND_TASK = "タスク"
KIND_ONEOFF = "単発作業"
KINDS = (KIND_TASK, KIND_ONEOFF)

SOURCE_MANUAL = "手動"
SOURCE_OUTLOOK = "Outlook"
SOURCE_RECURRING = "定期"  # 定期タスクから記録した作業バー（F-09）
SOURCES = (SOURCE_MANUAL, SOURCE_OUTLOOK, SOURCE_RECURRING)

TASK_NAME_MAX = 100
ONEOFF_TITLE_MAX = 50
MAX_SUBTASKS = 3  # 1つの作業バーに付けられるサブタスクの数（メインと合わせて4つ）
WEEKLY_NOTE_MAX = 400
PROGRESS_STEP = 5

_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")

# カテゴリ（タスクの分類。入れ子で最大4段。一番上が製品＝色の付く単位）
MAX_CATEGORY_DEPTH = 4
CATEGORY_SEP = " ＞ "  # 画面での区切り（例: 製品A ＞ 回路 ＞ 評価）
CATEGORY_PATH_SEP = "/"  # CSV などでの区切り。カテゴリ名には使えない


class ValidationError(ValueError):
    """入力値が仕様の制約に合わない。field は対象項目名（画面でメッセージを出す位置に使う）。"""

    def __init__(self, field: str, message: str):
        super().__init__(message)
        self.field = field
        self.message = message


# --- 検証ヘルパ -----------------------------------------------------------
def category_label(path) -> str:
    """カテゴリのパスを「製品A ＞ 回路 ＞ 評価」の形にする。"""
    return CATEGORY_SEP.join(path)


def validate_category_name(name: str) -> str:
    name = (name or "").strip()
    if not name:
        raise ValidationError("名前", "カテゴリ・枝の名前を入力してください")
    if CATEGORY_PATH_SEP in name:
        raise ValidationError("名前", f"カテゴリ・枝の名前に「{CATEGORY_PATH_SEP}」は使えません")
    return name


def validate_category_path(path) -> None:
    if len(path) > MAX_CATEGORY_DEPTH:
        raise ValidationError("カテゴリ", f"カテゴリは枝を含めて{MAX_CATEGORY_DEPTH}段までです")
    for name in path:
        if validate_category_name(name) != name:
            raise ValidationError("カテゴリ", "カテゴリ・枝の名前の前後に空白は付けられません")


def validate_progress(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError("進捗率", "進捗率は整数で入力してください")
    if not (0 <= value <= 100) or value % PROGRESS_STEP != 0:
        raise ValidationError("進捗率", "進捗率は0〜100の5刻みで入力してください")
    return value


# --- タスク ---------------------------------------------------------------
@dataclass
class ProgressEntry:
    date: _dt.date
    progress: int

    def to_dict(self) -> dict:
        return {"日付": self.date.isoformat(), "進捗率": self.progress}

    @classmethod
    def from_dict(cls, d: dict) -> "ProgressEntry":
        return cls(date=_dt.date.fromisoformat(d["日付"]), progress=int(d["進捗率"]))


@dataclass
class Task:
    id: str
    name: str
    category: str = ""
    status: str = STATUS_NOT_STARTED
    priority: str = "中"
    start_date: _dt.date | None = None
    planned_end: _dt.date | None = None  # 完了予定日
    deadline: _dt.date | None = None  # 期限
    done_date: _dt.date | None = None  # 完了日
    progress: int = 0
    history: list[ProgressEntry] = field(default_factory=list)
    memo: str = ""
    task_type: str = TYPE_WORK  # 種類
    color: str = ""  # タスクの色（#RRGGBB）。空ならカテゴリの色を使う
    branches: list[str] = field(default_factory=list)  # 一番上のカテゴリ（category）の下の段（2〜4段目）

    @property
    def category_path(self) -> list[str]:
        """カテゴリのパス（[製品, 分野, 工程, …]）。一番上が category。未分類は []。"""
        return [self.category, *self.branches] if self.category else []

    def set_category_path(self, path) -> None:
        path = list(path)
        self.category = path[0] if path else ""
        self.branches = path[1:]

    @property
    def is_work(self) -> bool:
        """業務タスクか（進捗率・完了予定日・期限を扱うのは業務タスクだけ）。"""
        return self.task_type == TYPE_WORK

    def clear_work_fields(self) -> None:
        """日常・定期タスクは進捗率・日付・ステータス・優先度を持たない。

        ステータスは常に「進行中」（終わりのない作業なので、いつでも作業バーに使える）、優先度は「中」にしておく。
        """
        self.status = STATUS_IN_PROGRESS
        self.priority = "中"
        self.start_date = self.done_date = None
        self.planned_end = self.deadline = None
        self.progress = 0
        self.history = []

    # 進捗率（F-03）
    def set_progress(self, value: int, today: _dt.date) -> None:
        """進捗率を変更し、履歴に記録する。同じ日に複数回変更したら最後の値で上書き。

        100にしたときにステータスを完了にするかの確認は画面側で行う
        （needs_done_confirmation を参照）。
        """
        validate_progress(value)
        if value == self.progress:
            return
        self.progress = value
        for entry in self.history:
            if entry.date == today:
                entry.progress = value
                break
        else:
            self.history.append(ProgressEntry(today, value))
            self.history.sort(key=lambda e: e.date)

    def needs_done_confirmation(self) -> bool:
        return self.progress == 100 and self.status != STATUS_DONE

    def set_status(self, status: str, today: _dt.date) -> None:
        """ステータス変更。完了にしたら完了日を自動入力、完了以外に戻したら完了日を消す。"""
        if status not in STATUSES:
            raise ValidationError("ステータス", f"ステータスが不正です: {status}")
        if status == STATUS_DONE and self.status != STATUS_DONE:
            self.done_date = today
        elif status != STATUS_DONE:
            self.done_date = None
        self.status = status

    @property
    def is_open(self) -> bool:
        """未完了か。日常・定期タスクは完了させないので常に未完了。"""
        return not self.is_work or self.status != STATUS_DONE

    def validate(self) -> None:
        if not self.name or not self.name.strip():
            raise ValidationError("タスク名", "タスク名を入力してください")
        if len(self.name) > TASK_NAME_MAX:
            raise ValidationError("タスク名", f"タスク名は{TASK_NAME_MAX}文字以内で入力してください")
        if self.status not in STATUSES:
            raise ValidationError("ステータス", f"ステータスが不正です: {self.status}")
        if self.priority not in PRIORITIES:
            raise ValidationError("優先度", f"優先度が不正です: {self.priority}")
        if self.task_type not in TASK_TYPES:
            raise ValidationError("種類", f"種類が不正です: {self.task_type}")
        if self.color and not _COLOR_RE.match(self.color):
            raise ValidationError("色", "色は#RRGGBB形式で指定してください")
        if self.branches and not self.category:
            raise ValidationError("カテゴリ", "枝は、カテゴリを選んでから指定してください")
        if self.category:
            validate_category_path(self.category_path)
        validate_progress(self.progress)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "タスク名": self.name,
            "カテゴリ": self.category,
            "ステータス": self.status,
            "優先度": self.priority,
            "開始日": tu.format_date(self.start_date),
            "完了予定日": tu.format_date(self.planned_end),
            "期限": tu.format_date(self.deadline),
            "完了日": tu.format_date(self.done_date),
            "進捗率": self.progress,
            "進捗履歴": [e.to_dict() for e in self.history],
            "メモ": self.memo,
            "種類": self.task_type,
            "色": self.color,
            # 旧版（カテゴリ＋サブカテゴリの2段）でも読めるように、1・2段目は従来の項目にも書く
            "サブカテゴリ": self.branches[0] if self.branches else "",
            "カテゴリ階層": self.category_path,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Task":
        return cls(
            id=d["id"],
            name=d["タスク名"],
            category=d.get("カテゴリ") or "",
            status=d.get("ステータス", STATUS_NOT_STARTED),
            priority=d.get("優先度", "中"),
            start_date=tu.parse_date(d.get("開始日")),
            planned_end=tu.parse_date(d.get("完了予定日")),
            deadline=tu.parse_date(d.get("期限")),
            done_date=tu.parse_date(d.get("完了日")),
            progress=int(d.get("進捗率", 0)),
            history=[ProgressEntry.from_dict(e) for e in d.get("進捗履歴", [])],
            memo=d.get("メモ") or "",
            task_type=d.get("種類") or TYPE_WORK,  # 種類のない古いデータは業務タスク
            color=(d.get("色") or "").upper(),
            branches=_subfolders_from(d),
        )


def _subfolders_from(d: dict) -> list[str]:
    """tasks.json の1件から、2段目以降のカテゴリ。新しい「カテゴリ」があればそれ、なければ旧「サブカテゴリ」。"""
    path = d.get("カテゴリ階層")
    if isinstance(path, list) and path and path[0] == (d.get("カテゴリ") or ""):
        return [str(x) for x in path[1:]]
    sub = d.get("サブカテゴリ") or ""
    return [sub] if sub and d.get("カテゴリ") else []


# --- 作業バー ---------------------------------------------------------------
def _validate_item(kind: str, task_id: str | None, title: str, label: str) -> None:
    """メイン・サブタスク共通: 種別とタスクid／タイトルの検証。"""
    if kind not in KINDS:
        raise ValidationError(f"{label}種別", f"種別が不正です: {kind}")
    if kind == KIND_TASK and not task_id:
        raise ValidationError(f"{label}タスク", "タスクを選んでください")
    if kind == KIND_ONEOFF:
        if not title or not title.strip():
            raise ValidationError(f"{label}タイトル", "タイトルを入力してください")
        if len(title) > ONEOFF_TITLE_MAX:
            raise ValidationError(f"{label}タイトル", f"タイトルは{ONEOFF_TITLE_MAX}文字以内で入力してください")


@dataclass
class SubItem:
    """作業バーのサブタスク（並行して取り組んだタスクまたは単発作業）。"""
    kind: str = KIND_TASK
    task_id: str | None = None
    title: str = ""

    def to_dict(self) -> dict:
        return {
            "種別": self.kind,
            "タスクid": self.task_id if self.kind == KIND_TASK else None,
            "タイトル": self.title if self.kind == KIND_ONEOFF else "",
        }

    @classmethod
    def from_dict(cls, d: dict) -> "SubItem":
        return cls(kind=d.get("種別", KIND_TASK), task_id=d.get("タスクid"), title=d.get("タイトル") or "")


@dataclass
class Worklog:
    """作業バー。メインタスク（またはメインの単発作業）1つと、サブタスク0〜3つを持つ。

    作業バー同士は重ならない。並行作業はサブタスクで記録する。
    """
    id: str
    date: _dt.date
    start: int  # 0:00 からの経過分
    end: int
    kind: str = KIND_TASK  # メインの種別
    task_id: str | None = None  # メインのタスクid
    title: str = ""  # メインが単発作業のときのタイトル
    memo: str = ""
    source: str = SOURCE_MANUAL
    subs: list[SubItem] = field(default_factory=list)

    @property
    def duration(self) -> int:
        """所要時間（分）。"""
        return self.end - self.start

    def validate(self) -> None:
        if self.start % tu.SNAP_MINUTES or self.end % tu.SNAP_MINUTES:
            raise ValidationError("時刻", "時刻は15分刻みで指定してください")
        if not (0 <= self.start < self.end <= tu.DAY_MINUTES):
            raise ValidationError("時刻", "終了時刻は開始時刻より後にしてください")
        if self.duration < tu.MIN_DURATION_MINUTES:
            raise ValidationError("時刻", "作業バーは15分以上にしてください")
        if self.source not in SOURCES:
            raise ValidationError("取込元", f"取込元が不正です: {self.source}")
        _validate_item(self.kind, self.task_id, self.title, "")
        if len(self.subs) > MAX_SUBTASKS:
            raise ValidationError("サブタスク", f"サブタスクは{MAX_SUBTASKS}つまでです")
        seen = {self.task_id} if self.kind == KIND_TASK else set()
        for sub in self.subs:
            _validate_item(sub.kind, sub.task_id, sub.title, "サブタスクの")
            if sub.kind == KIND_TASK:
                if sub.task_id in seen:
                    raise ValidationError("サブタスク", "同じタスクを重ねて選ぶことはできません")
                seen.add(sub.task_id)

    def task_ids(self) -> set[str]:
        """メイン・サブで参照しているタスクid。"""
        ids = {s.task_id for s in self.subs if s.kind == KIND_TASK}
        if self.kind == KIND_TASK:
            ids.add(self.task_id)
        return ids

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "日付": self.date.isoformat(),
            "開始時刻": tu.format_hhmm(self.start),
            "終了時刻": tu.format_hhmm(self.end),
            "種別": self.kind,
            "タスクid": self.task_id if self.kind == KIND_TASK else None,
            "タイトル": self.title if self.kind == KIND_ONEOFF else "",
            "サブタスク": [s.to_dict() for s in self.subs],
            "メモ": self.memo,
            "取込元": self.source,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Worklog":
        return cls(
            id=d["id"],
            date=_dt.date.fromisoformat(d["日付"]),
            start=tu.parse_hhmm(d["開始時刻"]),
            end=tu.parse_hhmm(d["終了時刻"]),
            kind=d.get("種別", KIND_TASK),
            task_id=d.get("タスクid"),
            title=d.get("タイトル") or "",
            memo=d.get("メモ") or "",
            source=d.get("取込元", SOURCE_MANUAL),
            subs=[SubItem.from_dict(x) for x in d.get("サブタスク", [])],
        )


# --- 週次メモ・カテゴリ・プロフィール -----------------------------------------
@dataclass
class WeeklyNote:
    week_start: _dt.date
    reflection: str = ""  # 所感・課題
    next_week: str = ""  # 来週の予定

    def validate(self) -> None:
        if self.week_start.weekday() != 0:
            raise ValidationError("週開始日", "週開始日は月曜日にしてください")
        if len(self.reflection) > WEEKLY_NOTE_MAX:
            raise ValidationError("所感・課題", f"所感・課題は{WEEKLY_NOTE_MAX}文字以内で入力してください")
        if len(self.next_week) > WEEKLY_NOTE_MAX:
            raise ValidationError("来週の予定", f"来週の予定は{WEEKLY_NOTE_MAX}文字以内で入力してください")

    def to_dict(self) -> dict:
        return {
            "週開始日": self.week_start.isoformat(),
            "所感・課題": self.reflection,
            "来週の予定": self.next_week,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "WeeklyNote":
        return cls(
            week_start=_dt.date.fromisoformat(d["週開始日"]),
            reflection=d.get("所感・課題") or "",
            next_week=d.get("来週の予定") or "",
        )


@dataclass
class Branch:
    """一番上より下の段のカテゴリ。"""
    name: str
    children: list["Branch"] = field(default_factory=list)

    def __post_init__(self):
        self.children = [c if isinstance(c, Branch) else Branch(str(c)) for c in self.children]

    def child(self, name: str) -> "Branch | None":
        return next((c for c in self.children if c.name == name), None)

    def to_dict(self) -> dict:
        return {"名前": self.name, "枝": [c.to_dict() for c in self.children]}

    @classmethod
    def from_dict(cls, d: dict) -> "Branch":
        return cls(str(d["名前"]), [cls.from_dict(c) for c in d.get("枝") or []])


@dataclass
class Category:
    """一番上のカテゴリ（製品）。色はこの単位に付く。children はその下のカテゴリ（最大3段）。

    互換のため名前は Category のまま。children には文字列を渡してもよい（2段目のカテゴリになる）。
    """
    name: str
    color: str
    children: list[Branch] = field(default_factory=list)

    def __post_init__(self):
        self.children = [c if isinstance(c, Branch) else Branch(str(c)) for c in self.children]

    @property
    def subs(self) -> list[str]:
        """2段目のカテゴリ名（旧版のサブカテゴリ）。"""
        return [c.name for c in self.children]

    def child(self, name: str) -> Branch | None:
        return next((c for c in self.children if c.name == name), None)

    def validate(self) -> None:
        if not self.name or not self.name.strip():
            raise ValidationError("カテゴリ名", "カテゴリ名を入力してください")
        validate_category_name(self.name)
        if not _COLOR_RE.match(self.color):
            raise ValidationError("色", "色は#RRGGBB形式で指定してください")

    def to_dict(self) -> dict:
        return {"カテゴリ名": self.name, "色": self.color,
                "サブカテゴリ": self.subs,  # 旧版用（2段目の名前だけ）
                "枝": [c.to_dict() for c in self.children]}

    @classmethod
    def from_dict(cls, d: dict) -> "Category":
        if "枝" in d:
            children = [Branch.from_dict(c) for c in d.get("枝") or []]
            # 旧版でサブカテゴリだけ追加された場合も拾う
            names = {c.name for c in children}
            children += [Branch(str(x)) for x in d.get("サブカテゴリ") or [] if str(x) not in names]
        else:
            children = [Branch(str(x)) for x in d.get("サブカテゴリ") or []]
        return cls(name=d["カテゴリ名"], color=d["色"], children=children)


@dataclass
class Profile:
    display_name: str

    def to_dict(self) -> dict:
        return {"表示名": self.display_name}

    @classmethod
    def from_dict(cls, d: dict) -> "Profile":
        return cls(display_name=d.get("表示名") or "")
