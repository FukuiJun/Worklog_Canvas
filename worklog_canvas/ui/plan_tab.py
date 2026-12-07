"""全体予定（F-11）: 全メンバーの業務タスクを、プロジェクト（カテゴリ）→工程（サブカテゴリ）ごとに
ガントチャートで表示する（読み取り専用。自分のタスクだけダブルクリックで編集できる）。
"""
from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QButtonGroup, QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QToolButton, QToolTip,
    QVBoxLayout, QWidget,
)

from ..core import plan, team
from ..core import timeutil as tu
from ..core.timeline import add_months as tl_add_months
from ..core.colors import UNCATEGORIZED_COLOR
from ..core.models import KIND_TASK, STATUS_DONE
from . import theme
from .state import AppState
from .widgets import color_icon

LABEL_W = 380  # 左の見出し列（名前・担当・進捗率）
NAME_W = 230
MEMBER_W = 84
HEADER_H = 46  # 日付の目盛り（2段）
ROW_H = 30
LATE_COLOR = QColor("#E67E22")  # 遅れ（タスク一覧と同じ橙）
OVERDUE_COLOR = QColor("#D32F2F")  # 期限超過（赤）
TODAY_COLOR = QColor(theme.ACCENT)
WEEKDAYS = "月火水木金土日"


@dataclass
class Row:
    kind: str  # "group" / "sub" / "task" / "undated_head"
    depth: int
    group: plan.PlanGroup | None = None
    item: plan.PlanTask | None = None
    count: int = 0


class _Geometry:
    """日付 ↔ x座標（見出しとチャートで共用）。"""

    def __init__(self, start: _dt.date, end: _dt.date, width: float):
        self.start, self.end = start, end
        self.days = (end - start).days + 1
        self.chart_w = max(width - LABEL_W, 50)
        self.day_w = self.chart_w / self.days

    def x(self, d: _dt.date) -> float:
        return LABEL_W + (d - self.start).days * self.day_w

    def date_at(self, x: float) -> _dt.date | None:
        if x < LABEL_W:
            return None
        k = int((x - LABEL_W) // self.day_w)
        return self.start + _dt.timedelta(days=k) if 0 <= k < self.days else None


class GanttHeader(QWidget):
    """日付の目盛り（上段: 月、下段: 日または週の始まり）。スクロールしても上に残る。"""

    def __init__(self, view: "GanttView", parent=None):
        super().__init__(parent)
        self.view = view
        self.setFixedHeight(HEADER_H)

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(theme.WHITE))
        g = self.view.geometry_for(self.width() - self.view.scrollbar_w())
        fm = QFontMetrics(self.font())
        p.setPen(QColor(theme.TEXT_MUTED))
        p.drawText(QRectF(12, 0, NAME_W, HEADER_H), Qt.AlignVCenter | Qt.AlignLeft, "プロジェクト・工程・タスク")
        p.drawText(QRectF(NAME_W, 0, MEMBER_W, HEADER_H), Qt.AlignVCenter | Qt.AlignLeft, "担当")
        p.drawText(QRectF(NAME_W + MEMBER_W, 0, LABEL_W - NAME_W - MEMBER_W - 8, HEADER_H),
                   Qt.AlignVCenter | Qt.AlignRight, "進捗")
        top_h = HEADER_H / 2
        d = g.start
        today = self.view.state.today()
        while d <= g.end:
            x = g.x(d)
            if d.day == 1 or d == g.start:  # 月の境目
                month_label = f"{d.year}年{d.month}月"
                # 表示の始まりが月末近くなら、すぐ次の月の見出しと重なるので始まりの見出しは出さない
                next_first = tl_add_months(d.replace(day=1), 1)
                room = (next_first - d).days * g.day_w
                if d.day == 1 or room >= fm.horizontalAdvance(month_label) + 12:
                    p.setPen(QColor(theme.TEXT))
                    p.drawText(QRectF(x + 4, 0, 120, top_h), Qt.AlignBottom | Qt.AlignLeft, month_label)
                if d != g.start:
                    p.setPen(QPen(QColor(theme.LINE), 1))
                    p.drawLine(QPointF(x, 4), QPointF(x, HEADER_H))
            show = (self.view.unit == plan.UNIT_DAY and g.day_w >= fm.horizontalAdvance("30") + 4) or \
                   d.weekday() == 0
            if show:
                label = str(d.day)
                rect = QRectF(x, top_h, max(g.day_w, 28), top_h)
                if d == today:
                    p.setPen(QColor(theme.ACCENT_TEXT))
                    f = QFont(self.font())
                    f.setBold(True)
                    p.setFont(f)
                elif d.weekday() >= 5:
                    p.setPen(QColor("#9AA7B3"))
                else:
                    p.setPen(QColor(theme.TEXT_SUB))
                align = Qt.AlignCenter if self.view.unit == plan.UNIT_DAY else Qt.AlignLeft | Qt.AlignVCenter
                p.drawText(rect.adjusted(2 if align != Qt.AlignCenter else 0, 0, 0, 0), align, label)
                p.setFont(self.font())
            d += _dt.timedelta(days=1)
        p.setPen(QPen(QColor(theme.LINE), 1))
        p.drawLine(QPointF(0, HEADER_H - 1), QPointF(self.width(), HEADER_H - 1))
        p.end()


class GanttView(QWidget):
    edit_requested = Signal(object)  # 自分のタスク（Task）

    def __init__(self, state: AppState, parent=None):
        super().__init__(parent)
        self.state = state
        self.unit = plan.UNIT_DAY
        self.start, self.end = plan.view_range(state.today(), self.unit)
        self.groups: list[plan.PlanGroup] = []
        self.undated: list[plan.PlanTask] = []
        self.collapsed: set[str] = set()
        self.rows: list[Row] = []
        self.actual: dict[str, int] = {}  # "ユーザー名/タスクid" → 実績時間（分）
        self.setMouseTracking(True)

    # --- データ ---
    def set_plan(self, groups, undated, actual) -> None:
        self.groups, self.undated, self.actual = groups, undated, actual
        self._rebuild_rows()

    def set_range(self, start: _dt.date, end: _dt.date, unit: str) -> None:
        self.start, self.end, self.unit = start, end, unit
        self.update()

    def toggle(self, key: str) -> None:
        self.collapsed ^= {key}
        self._rebuild_rows()

    def _rebuild_rows(self) -> None:
        rows: list[Row] = []
        for g in self.groups:
            rows.append(Row("group", 0, group=g))
            if g.key in self.collapsed:
                continue
            for c in g.children:
                rows.append(Row("sub", 1, group=c))
                if c.key not in self.collapsed:
                    rows += [Row("task", 2, item=t) for t in c.tasks]
            rows += [Row("task", 1, item=t) for t in g.tasks]
        if self.undated:
            rows.append(Row("undated_head", 0, count=len(self.undated)))
            rows += [Row("task", 1, item=t) for t in self.undated]
        self.rows = rows
        self.setMinimumHeight(max(len(rows), 1) * ROW_H + 8)
        self.update()

    # --- 位置 ---
    def scrollbar_w(self) -> int:
        """見出しの幅とそろえるため、縦スクロールバーの分を返す（見出しはスクロール領域の外にある）。"""
        return max(self.parentWidget().width() - self.width(), 0) if self.parentWidget() else 0

    def geometry_for(self, width: float) -> _Geometry:
        return _Geometry(self.start, self.end, width)

    def geo(self) -> _Geometry:
        return self.geometry_for(self.width())

    def row_at(self, y: float) -> Row | None:
        i = int(y // ROW_H)
        return self.rows[i] if 0 <= i < len(self.rows) else None

    def color_of(self, category: str) -> QColor:
        return QColor(self.state.category_colors.get(category, UNCATEGORIZED_COLOR) if category
                      else UNCATEGORIZED_COLOR)

    def bar_rect(self, span, y: float, height: float) -> QRectF | None:
        """期間 span の棒（表示範囲で切る）。範囲外なら None。"""
        g = self.geo()
        s, e = span
        if e < g.start or s > g.end:
            return None
        s, e = max(s, g.start), min(e, g.end)
        x1, x2 = g.x(s), g.x(e) + g.day_w
        return QRectF(x1 + 1, y + (ROW_H - height) / 2, max(x2 - x1 - 2, 6), height)

    # --- 描画 ---
    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor(theme.WHITE))
        area = ev.rect()  # スクロールで見えている部分だけ行を描く（行が多くても重くしない）
        g = self.geo()
        h = max(len(self.rows) * ROW_H, self.height())
        # 土日の地（日表示のとき）
        if self.unit == plan.UNIT_DAY:
            d = g.start
            while d <= g.end:
                if d.weekday() >= 5:
                    p.fillRect(QRectF(g.x(d), 0, g.day_w, h), QColor("#F7F9FB"))
                d += _dt.timedelta(days=1)
        fm = QFontMetrics(self.font())
        bold = QFont(self.font())
        bold.setBold(True)
        first = max(int(area.top() // ROW_H) - 1, 0)
        last = min(int(area.bottom() // ROW_H) + 1, len(self.rows) - 1)
        for i in range(first, last + 1):
            self._paint_row(p, self.rows[i], i * ROW_H, g, fm, bold)
        # 月の境目と今日の線
        d = g.start
        while d <= g.end:
            if d.day == 1 and d != g.start:
                p.setPen(QPen(QColor(theme.LINE), 1))
                p.drawLine(QPointF(g.x(d), 0), QPointF(g.x(d), h))
            d += _dt.timedelta(days=1)
        today = self.state.today()
        if g.start <= today <= g.end:
            x = g.x(today) + g.day_w / 2
            p.setPen(QPen(TODAY_COLOR, 2))
            p.drawLine(QPointF(x, 0), QPointF(x, h))
        p.setPen(QPen(QColor(theme.LINE), 1))
        p.drawLine(QPointF(LABEL_W, 0), QPointF(LABEL_W, h))
        if not self.rows:
            p.setPen(QColor(theme.TEXT_MUTED))
            p.drawText(QRectF(0, 0, self.width(), ROW_H * 3), Qt.AlignCenter, "表示する業務タスクはありません")
        p.end()

    def _paint_row(self, p: QPainter, row: Row, y: float, g: _Geometry, fm: QFontMetrics, bold: QFont) -> None:
        indent = 12 + row.depth * 18
        if row.kind in ("group", "sub", "undated_head"):
            p.fillRect(QRectF(0, y, LABEL_W, ROW_H), QColor("#F4F8FB" if row.kind != "sub" else "#F9FBFD"))
        p.setPen(QPen(QColor(theme.LINE_SOFT), 1))
        p.drawLine(QPointF(0, y + ROW_H), QPointF(self.width(), y + ROW_H))
        if row.kind == "undated_head":
            p.setFont(bold)
            p.setPen(QColor(theme.TEXT_SUB))
            p.drawText(QRectF(indent, y, LABEL_W, ROW_H), Qt.AlignVCenter | Qt.AlignLeft,
                       f"日付未設定（{row.count}件）")
            p.setFont(self.font())
            return
        if row.group is not None:
            grp = row.group
            color = self.color_of(grp.category)
            arrow = "▶" if grp.key in self.collapsed else "▼"
            p.setPen(QColor(theme.TEXT_MUTED))
            p.drawText(QRectF(indent - 2, y, 14, ROW_H), Qt.AlignVCenter | Qt.AlignLeft, arrow)
            p.setPen(Qt.NoPen)
            p.setBrush(color)
            p.drawEllipse(QRectF(indent + 14, y + ROW_H / 2 - 4, 8, 8))
            p.setFont(bold if row.kind == "group" else self.font())
            p.setPen(QColor(theme.TEXT))
            late = grp.late_count
            name_w = NAME_W + MEMBER_W - indent - 30 - (54 if late else 0)
            p.drawText(QRectF(indent + 28, y, name_w, ROW_H), Qt.AlignVCenter | Qt.AlignLeft,
                       fm.elidedText(f"{grp.name}（{len(grp.all_tasks())}）", Qt.ElideRight, int(name_w)))
            p.setFont(self.font())
            if late:
                badge = QRectF(NAME_W + MEMBER_W - 56, y + 7, 50, ROW_H - 14)
                p.setPen(Qt.NoPen)
                p.setBrush(QColor("#FDECEA"))
                p.drawRoundedRect(badge, badge.height() / 2, badge.height() / 2)
                p.setPen(OVERDUE_COLOR)
                p.drawText(badge, Qt.AlignCenter, f"遅れ{late}")
            p.setPen(QColor(theme.TEXT_SUB))
            p.drawText(QRectF(NAME_W + MEMBER_W, y, LABEL_W - NAME_W - MEMBER_W - 8, ROW_H),
                       Qt.AlignVCenter | Qt.AlignRight, f"{grp.avg_progress}%")
            span = grp.span
            r = self.bar_rect(span, y, 8) if span else None
            if r is not None:
                self._paint_progress_bar(p, r, color, grp.avg_progress, radius=4)
            return
        # タスクの行
        pt = row.item
        t = pt.task
        color = self.color_of(t.category)
        done = t.status == STATUS_DONE
        p.setPen(QColor(theme.TEXT_MUTED if done else theme.TEXT))
        name_w = NAME_W - indent - 6
        p.drawText(QRectF(indent, y, name_w, ROW_H), Qt.AlignVCenter | Qt.AlignLeft,
                   fm.elidedText(t.name, Qt.ElideRight, int(name_w)))
        p.setPen(QColor(theme.ACCENT_TEXT if pt.is_mine else theme.TEXT_SUB))
        p.drawText(QRectF(NAME_W, y, MEMBER_W - 4, ROW_H), Qt.AlignVCenter | Qt.AlignLeft,
                   fm.elidedText(pt.member, Qt.ElideRight, MEMBER_W - 6))
        p.setPen(QColor(theme.TEXT_SUB))
        p.drawText(QRectF(NAME_W + MEMBER_W, y, LABEL_W - NAME_W - MEMBER_W - 8, ROW_H),
                   Qt.AlignVCenter | Qt.AlignRight, "完了" if done else f"{t.progress}%")
        if pt.span is None:
            p.setPen(QColor(theme.TEXT_MUTED))
            p.drawText(QRectF(LABEL_W + 8, y, 300, ROW_H), Qt.AlignVCenter | Qt.AlignLeft,
                       "開始日・完了予定日・期限が未設定")
            return
        r = self.bar_rect(pt.span, y, 16)
        if r is not None:
            self._paint_progress_bar(p, r, color, 100 if done else t.progress, radius=6, faded=done)
            edge = OVERDUE_COLOR if plan.OVERDUE in pt.flags else LATE_COLOR if plan.LATE in pt.flags else None
            if edge is not None:
                p.setPen(QPen(edge, 1.6))
                p.setBrush(Qt.NoBrush)
                p.drawRoundedRect(r, 6, 6)
        if t.deadline and g.start <= t.deadline <= g.end:  # 期限の◆
            cx, cy = g.x(t.deadline) + g.day_w / 2, y + ROW_H / 2
            path = QPainterPath()
            path.moveTo(cx, cy - 6)
            path.lineTo(cx + 5, cy)
            path.lineTo(cx, cy + 6)
            path.lineTo(cx - 5, cy)
            path.closeSubpath()
            p.setPen(Qt.NoPen)
            p.setBrush(OVERDUE_COLOR if not done else QColor("#C9D3DC"))
            p.drawPath(path)
        label = self._flag_label(pt)
        if label and r is not None:
            text, c = label
            tx = r.right() + 8
            if t.deadline and g.start <= t.deadline <= g.end:
                tx = max(tx, g.x(t.deadline) + g.day_w / 2 + 9)
            p.setPen(c)
            p.drawText(QRectF(tx, y, 90, ROW_H), Qt.AlignVCenter | Qt.AlignLeft, text)

    @staticmethod
    def _flag_label(pt: plan.PlanTask):
        f = pt.flags
        if plan.OVERDUE in f:
            return "期限超過", OVERDUE_COLOR
        if plan.LATE in f:
            return "遅れ", LATE_COLOR
        if plan.START_LATE in f:
            return "着手遅れ", LATE_COLOR
        if plan.UPCOMING in f:
            return "着手予定", QColor(theme.ACCENT_TEXT)
        return None

    @staticmethod
    def _paint_progress_bar(p: QPainter, r: QRectF, color: QColor, progress: int, radius: float,
                            faded: bool = False) -> None:
        p.setPen(Qt.NoPen)
        p.setBrush(theme.tint(color.name(), 0.18))
        p.drawRoundedRect(r, radius, radius)
        if progress > 0:
            fill = QColor(color)
            if faded:
                fill.setAlpha(110)
            p.setBrush(fill)
            p.save()
            clip = QPainterPath()
            clip.addRoundedRect(r, radius, radius)
            p.setClipPath(clip)
            p.drawRect(QRectF(r.left(), r.top(), r.width() * min(progress, 100) / 100, r.height()))
            p.restore()

    # --- 操作 ---
    def mousePressEvent(self, ev):
        row = self.row_at(ev.position().y())
        if ev.button() == Qt.LeftButton and row is not None and row.group is not None:
            self.toggle(row.group.key)
            return
        super().mousePressEvent(ev)

    def mouseDoubleClickEvent(self, ev):
        row = self.row_at(ev.position().y())
        if row is not None and row.item is not None and row.item.is_mine:
            self.edit_requested.emit(row.item.task)
            return
        super().mouseDoubleClickEvent(ev)

    def tooltip_at(self, pos: QPointF) -> str:
        row = self.row_at(pos.y())
        if row is None:
            return ""
        if row.group is not None:
            grp = row.group
            span = grp.span
            text = f"{grp.name}\nタスク {len(grp.all_tasks())} 件　平均進捗 {grp.avg_progress}%"
            if span:
                text += f"\n{span[0]:%Y/%m/%d}〜{span[1]:%Y/%m/%d}"
            if grp.late_count:
                text += f"\n遅れ・期限超過・着手遅れ {grp.late_count} 件"
            return text + "\nクリックで折りたたみ／展開"
        if row.item is None:
            return ""
        pt, t = row.item, row.item.task
        fmt = lambda d: d.isoformat() if d else "—"  # noqa: E731
        lines = [t.name, f"担当: {pt.member}　ステータス: {t.status}　進捗率: {t.progress}%",
                 f"開始日: {fmt(t.start_date)}　完了予定日: {fmt(t.planned_end)}　期限: {fmt(t.deadline)}"]
        minutes = self.actual.get(pt.key, 0)
        if minutes:
            lines.append(f"実績時間: {tu.format_hours(minutes)}")
        label = self._flag_label(pt)
        if label:
            lines.append(f"状態: {label[0]}")
        if pt.is_mine:
            lines.append("ダブルクリックで編集")
        return "\n".join(lines)

    def event(self, ev):
        if ev.type() == ev.Type.ToolTip:
            text = self.tooltip_at(QPointF(ev.pos()))
            if text:
                QToolTip.showText(ev.globalPos(), text, self)
            else:
                QToolTip.hideText()
            return True
        return super().event(ev)


class PlanTab(QWidget):
    """「全体予定」タブ。"""

    def __init__(self, state: AppState, parent=None):
        super().__init__(parent)
        self.state = state
        self.anchor = state.today()
        self.unit = plan.UNIT_DAY
        self.members: list[team.Member] = []
        self._loaded = False

        bar = QHBoxLayout()
        self.btn_prev, self.btn_today, self.btn_next = QPushButton("◀ 前へ"), QPushButton("今日"), QPushButton("次へ ▶")
        self.period_label = QLabel()
        f = self.period_label.font()
        f.setBold(True)
        self.period_label.setFont(f)
        self.btn_day = QToolButton(text="日")
        self.btn_week = QToolButton(text="週")
        self.btn_day.setToolTip("約6週間を日ごとに表示")
        self.btn_week.setToolTip("約6か月を週ごとに表示")
        grp = QButtonGroup(self)
        for b in (self.btn_day, self.btn_week):
            b.setCheckable(True)
            b.setMinimumWidth(40)
            grp.addButton(b)
        self.f_member = QComboBox()
        self.f_project = QComboBox()
        self.f_mode = QComboBox()
        self.f_mode.addItems(plan.MODES)
        self.btn_reload = QPushButton("更新")
        self.btn_reload.setToolTip("共有フォルダから全員のタスクを読み込み直す（自動では更新しません）")
        for w in (self.btn_prev, self.btn_today, self.btn_next):
            bar.addWidget(w)
        bar.addSpacing(12)
        bar.addWidget(self.period_label)
        bar.addSpacing(12)
        bar.addWidget(self.btn_day)
        bar.addWidget(self.btn_week)
        bar.addSpacing(16)
        for text, w in (("担当", self.f_member), ("プロジェクト", self.f_project), ("表示", self.f_mode)):
            bar.addWidget(QLabel(text))
            bar.addWidget(w)
        bar.addStretch()
        bar.addWidget(self.btn_reload)

        self.view = GanttView(state)
        self.header = GanttHeader(self.view)
        self.scroll = QScrollArea()
        self.scroll.setWidget(self.view)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        card = QWidget()
        theme.card(card)
        cl = QVBoxLayout(card)
        cl.setContentsMargins(12, 8, 12, 8)
        cl.setSpacing(0)
        cl.addWidget(self.header)
        cl.addWidget(self.scroll, 1)
        self.legend = QLabel(
            "棒: 開始日〜完了予定日（濃い部分が進捗率）　<span style='color:#D32F2F'>◆</span> 期限　"
            "<span style='color:#E67E22'>枠</span> 遅れ　<span style='color:#D32F2F'>枠</span> 期限超過　"
            f"<span style='color:{theme.ACCENT}'>│</span> 今日　対象は業務タスク（読み取り専用・自分のタスクはダブルクリックで編集）")
        self.legend.setStyleSheet(f"color: {theme.TEXT_MUTED};")
        self.legend.setWordWrap(True)
        self.err = QLabel()
        self.err.setStyleSheet("color: #C62828;")
        self.err.setWordWrap(True)
        self.err.hide()

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 6, 0, 0)
        lay.setSpacing(10)
        lay.addLayout(bar)
        lay.addWidget(card, 1)
        lay.addWidget(self.legend)
        lay.addWidget(self.err)

        self.btn_prev.clicked.connect(lambda: self.step(-1))
        self.btn_next.clicked.connect(lambda: self.step(1))
        self.btn_today.clicked.connect(self.go_today)
        self.btn_day.clicked.connect(lambda: self.set_unit(plan.UNIT_DAY))
        self.btn_week.clicked.connect(lambda: self.set_unit(plan.UNIT_WEEK))
        for c in (self.f_member, self.f_project, self.f_mode):
            c.currentIndexChanged.connect(self.refresh)
        self.btn_reload.clicked.connect(self.reload)
        self.view.edit_requested.connect(self.edit_task)
        state.tasks_changed.connect(self._own_changed)
        state.categories_changed.connect(self._own_changed)
        self.btn_day.setChecked(True)
        self._apply_range()

    # --- 読み込み ---
    def showEvent(self, ev):
        super().showEvent(ev)
        if not self._loaded:
            self.reload()

    def reload(self) -> None:
        """全メンバーのタスクを読み込み直す（「更新」ボタン、初めてタブを開いたとき）。"""
        self.members = team.load_members(self.state.folder, self.state.own_repo)
        self._loaded = True
        failed = [m.display_name for m in self.members if not m.ok]
        self.err.setText("" if not failed else
                         "次のメンバーのデータを読み込めませんでした: " + "、".join(failed))
        self.err.setVisible(bool(failed))
        self._fill_filters()
        self.refresh()

    def _own_changed(self) -> None:
        if self._loaded:
            self._fill_filters()
            self.refresh()

    def _fill_filters(self) -> None:
        cur_m, cur_p = self.f_member.currentData(), self.f_project.currentData()
        for c in (self.f_member, self.f_project):
            c.blockSignals(True)
            c.clear()
        self.f_member.addItem("すべて", None)
        for m in self.members:
            if m.ok:
                self.f_member.addItem(m.display_name, m.username)
        self.f_project.addItem("すべて", None)
        cats = list(self.state.category_colors)
        used = {t.category for m in self.members if m.ok for t in m.repo.tasks if t.is_work}
        cats += sorted(c for c in used if c and c not in cats)
        for c in cats:
            if c in used:
                self.f_project.addItem(color_icon(self.state.category_colors.get(c, UNCATEGORIZED_COLOR)), c, c)
        if "" in used:
            self.f_project.addItem(color_icon(UNCATEGORIZED_COLOR), plan.UNCATEGORIZED, plan.UNCATEGORIZED)
        for c, cur in ((self.f_member, cur_m), (self.f_project, cur_p)):
            c.setCurrentIndex(max(0, c.findData(cur)) if cur is not None else 0)
            c.blockSignals(False)

    # --- 表示 ---
    def refresh(self) -> None:
        groups, undated = plan.build_plan(
            self.members, self.state.today(), me=self.state.own_repo.username,
            member=self.f_member.currentData(), project=self.f_project.currentData(),
            mode=self.f_mode.currentText())
        actual: dict[str, int] = {}
        for m in self.members:
            if m.ok:
                for w in m.repo.worklogs:
                    if w.kind == KIND_TASK and w.task_id:
                        k = f"{m.username}/{w.task_id}"
                        actual[k] = actual.get(k, 0) + w.duration
        self.view.set_plan(groups, undated, actual)
        self.header.update()

    def set_unit(self, unit: str) -> None:
        self.unit = unit
        self.btn_day.setChecked(unit == plan.UNIT_DAY)
        self.btn_week.setChecked(unit == plan.UNIT_WEEK)
        self._apply_range()

    def step(self, direction: int) -> None:
        self.anchor = plan.step(self.anchor, self.unit, direction)
        self._apply_range()

    def go_today(self) -> None:
        self.anchor = self.state.today()
        self._apply_range()

    def _apply_range(self) -> None:
        start, end = plan.view_range(self.anchor, self.unit)
        self.period_label.setText(f"{start:%Y/%m/%d}〜{end:%Y/%m/%d}")
        self.view.set_range(start, end, self.unit)
        self.header.update()

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self.header.update()

    # --- 編集（自分のタスクだけ） ---
    def edit_task(self, task) -> None:
        if self.state.viewing_other or self.state.readonly:
            self.state.info.emit("他のメンバーを表示中は、自分のタスクを編集できません。自分の表示に戻してください")
            return
        from .task_dialog import TaskDialog
        TaskDialog(self.state, self.state.own_repo.get_task(task.id), self).exec()

