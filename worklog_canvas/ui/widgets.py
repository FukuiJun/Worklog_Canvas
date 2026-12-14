"""小さな共通部品。"""
from __future__ import annotations

import datetime as _dt

from PySide6.QtCore import QDate, QEvent, QObject, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap, QTextCharFormat
from PySide6.QtWidgets import (
    QColorDialog, QDialog, QDialogButtonBox, QGridLayout, QPushButton, QVBoxLayout,
    QAbstractItemView, QButtonGroup, QCalendarWidget, QComboBox, QDateEdit, QHBoxLayout, QLabel,
    QLineEdit, QRadioButton, QSizePolicy, QSlider, QSpinBox, QToolButton, QWidget,
)

from ..core import timeutil as tu

ERROR_STYLE = "color: #C62828;"
_NONE_DATE = QDate(2000, 1, 1)
ROW_HEIGHT = 36  # ラジオボタン・バーの行の高さ（入力欄の高さ＋上下の余白）


def color_icon(color: str, size: int = 12) -> QIcon:
    """カテゴリなどの色を示す丸い点。"""
    from PySide6.QtGui import QPainter
    pm = QPixmap(size * 2, size * 2)  # 2倍で描いて、高解像度の画面でもにじまないように
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(color))
    d = size * 2 * 0.72
    p.drawEllipse((size * 2 - d) / 2, (size * 2 - d) / 2, d, d)
    p.end()
    pm.setDevicePixelRatio(2)
    return QIcon(pm)


def text_color_for(bg: str) -> QColor:
    c = QColor(bg)
    lum = 0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()
    return QColor("#212121") if lum > 160 else QColor("#FFFFFF")


def error_label() -> QLabel:
    lab = QLabel()
    lab.setStyleSheet(ERROR_STYLE)
    lab.setWordWrap(True)
    lab.hide()
    return lab


def show_error(label: QLabel, message: str | None) -> None:
    label.setText(message or "")
    label.setVisible(bool(message))


class OptionalDateEdit(QWidget):
    """空にできる日付入力（「—」が未設定）。

    未設定のときは、内部では 2000-01-01 を「未設定」の印にしている。そのままだと、カレンダーを開いたり
    ↑↓キーを押したりしたときに2000年から始まってしまうので、未設定の欄を操作し始めたら今日の日付から始める。
    - クリック（カレンダーを開く）: いったん今日にする。日付を選ばずに閉じたら未設定に戻す
    - キー入力: 今日から入力を始める
    - Tab で移るだけなら変えない
    """

    _NO_START_KEYS = (Qt.Key_Tab, Qt.Key_Backtab, Qt.Key_Escape, Qt.Key_Return, Qt.Key_Enter,
                      Qt.Key_Shift, Qt.Key_Control, Qt.Key_Alt, Qt.Key_Meta)

    def __init__(self, parent=None, today=_dt.date.today):
        super().__init__(parent)
        self._today = today
        self._provisional = False  # クリックで仮に今日を入れた状態（まだ利用者が決めていない）
        self._setting = False
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.edit = QDateEdit()
        self.edit.setCalendarPopup(True)
        self.edit.setDisplayFormat("yyyy-MM-dd")
        self.edit.setMinimumDate(_NONE_DATE)
        self.edit.setSpecialValueText("—")
        self.edit.setDate(_NONE_DATE)
        clear = QToolButton()
        clear.setObjectName("dateClear")  # 丸い小さな「消す」ボタン（theme.py で見た目を決める）
        clear.setIcon(_clear_icon())
        clear.setIconSize(QSize(10, 10))
        clear.setFixedSize(26, 26)
        clear.setCursor(Qt.PointingHandCursor)
        clear.setToolTip("未設定にする")
        clear.setAccessibleName("日付を消す")
        clear.clicked.connect(lambda: self.set_date(None))
        sp = clear.sizePolicy()
        sp.setRetainSizeWhenHidden(True)  # 消えても欄の幅は変えない
        clear.setSizePolicy(sp)
        self.clear_button = clear
        lay.setSpacing(4)
        lay.addWidget(self.edit, 1)
        lay.addWidget(clear)
        enable_calendar_hover(self.edit)
        cal = self.edit.calendarWidget()
        cal.clicked.connect(self._picked)
        cal.activated.connect(self._picked)
        self._popup = cal.window()
        self.edit.dateChanged.connect(self._changed)
        self.edit.dateChanged.connect(lambda _d: self._sync_clear())
        self._sync_clear()
        self._inputs = [self.edit] + self.edit.findChildren(QLineEdit)
        for w in self._inputs + [self._popup]:
            w.installEventFilter(self)

    # --- 値 ---
    def date(self) -> _dt.date | None:
        d = self.edit.date()
        if d == _NONE_DATE:
            return None
        return _dt.date(d.year(), d.month(), d.day())

    def set_date(self, d: _dt.date | None) -> None:
        self._provisional = False
        self._set(d)

    def _set(self, d: _dt.date | None) -> None:
        self._setting = True
        try:
            self.edit.setDate(_NONE_DATE if d is None else QDate(d.year, d.month, d.day))
        finally:
            self._setting = False

    # --- 未設定の欄を操作し始めたとき ---
    def _sync_clear(self) -> None:
        """日付が入っているときだけ「消す」ボタンを出す。"""
        self.clear_button.setVisible(self.date() is not None)

    def _start_from_today(self, provisional: bool) -> None:
        if self.date() is None:
            self._provisional = provisional
            self._set(self._today())

    def _changed(self, _d) -> None:
        if not self._setting:
            self._provisional = False  # 利用者が日付を変えた

    def _picked(self, d: QDate) -> None:
        self._provisional = False
        self.edit.setDate(d)

    def _revert_if_untouched(self) -> None:
        if self._provisional:
            self._provisional = False
            self._set(None)

    def eventFilter(self, obj, ev):
        t = ev.type()
        if obj is self._popup:
            if t == QEvent.Hide:  # カレンダーを閉じた（選んだ場合は先に _picked が呼ばれる）
                QTimer.singleShot(0, self._revert_if_untouched)
        elif t == QEvent.MouseButtonPress:
            self._start_from_today(provisional=True)
        elif t == QEvent.KeyPress and ev.key() not in self._NO_START_KEYS and self.date() is None:
            self._start_from_today(provisional=False)
            if ev.key() in (Qt.Key_Up, Qt.Key_Down, Qt.Key_PageUp, Qt.Key_PageDown):
                return True  # 最初の↑↓は「今日を表示する」だけにする（今日の1年後などにしない）
        elif t == QEvent.FocusOut and ev.reason() != Qt.PopupFocusReason and not self._popup.isVisible():
            self._revert_if_untouched()
        return super().eventFilter(obj, ev)


def _clear_icon() -> QIcon:
    """細い × の絵（文字の「×」より小さく、線の太さがそろう）。"""
    icon = QIcon()
    for color, mode in (("#7A8A99", QIcon.Normal), ("#0B5E8A", QIcon.Active)):
        pm = QPixmap(40, 40)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(color), 5, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(10, 10, 30, 30)
        p.drawLine(30, 10, 10, 30)
        p.end()
        icon.addPixmap(pm, mode)
    return icon


def row_label(text: str) -> QLabel:
    """ラジオボタン・バーの行の見出し（行の高さに合わせて上下中央にそろえる）。"""
    label = QLabel(text)
    label.setMinimumHeight(ROW_HEIGHT)
    label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    return label


class RadioChoice(QWidget):
    """横に並べたラジオボタンで1つ選ぶ（QComboBox と同じ currentText / setCurrentText で使える）。"""

    currentTextChanged = Signal(str)

    def __init__(self, items, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 4, 0, 4)
        lay.setSpacing(18)
        self.setMinimumHeight(ROW_HEIGHT)  # ほかの入力欄と同じ高さにして、行の間を詰めすぎない
        self.group = QButtonGroup(self)
        self.buttons: dict[str, QRadioButton] = {}
        for text in items:
            b = QRadioButton(text)
            self.group.addButton(b)
            self.buttons[text] = b
            lay.addWidget(b)
            b.toggled.connect(lambda on, t=text: on and self.currentTextChanged.emit(t))
        lay.addStretch()
        if items:
            self.buttons[items[0]].setChecked(True)

    def currentText(self) -> str:
        b = self.group.checkedButton()
        return b.text() if b else ""

    def setCurrentText(self, text: str) -> None:
        if text in self.buttons:
            self.buttons[text].setChecked(True)


class SegmentedChoice(QWidget):
    """つながったボタンで1つ選ぶ（[業務タスク|日常タスク|定期タスク] など）。

    QComboBox と同じ currentData / findData / setCurrentIndex / currentIndexChanged で使える。
    """

    currentIndexChanged = Signal(int)

    def __init__(self, items, parent=None):
        """items: (表示名, 値) の並び。"""
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self._values = []
        self.buttons: list[QToolButton] = []
        n = len(items)
        for i, (text, value) in enumerate(items):
            b = QToolButton()
            b.setText(text)
            b.setCheckable(True)
            b.setProperty("segment", "first" if i == 0 else "last" if i == n - 1 else "true")
            b.setCursor(Qt.PointingHandCursor)
            self.group.addButton(b, i)
            self.buttons.append(b)
            self._values.append(value)
            lay.addWidget(b)
        lay.addStretch()
        if items:
            self.buttons[0].setChecked(True)
        self.group.idToggled.connect(lambda i, on: on and self.currentIndexChanged.emit(i))

    def count(self) -> int:
        return len(self.buttons)

    def currentIndex(self) -> int:
        return self.group.checkedId()

    def currentData(self):
        i = self.currentIndex()
        return self._values[i] if 0 <= i < len(self._values) else None

    def findData(self, value) -> int:
        return self._values.index(value) if value in self._values else -1

    def setCurrentIndex(self, i: int) -> None:
        if 0 <= i < len(self.buttons):
            self.buttons[i].setChecked(True)


class ProgressBarInput(QWidget):
    """進捗率をバー（スライダー）か数値で入力する（0〜100、5刻み）。バーと数値の欄は連動する。

    数値の欄には 5 の倍数でない値も打てるが、確定したときに最も近い 5 の倍数に直す。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 4, 0, 4)
        lay.setSpacing(12)
        self.setMinimumHeight(ROW_HEIGHT)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, 20)  # 1目盛り = 5%
        self.slider.setPageStep(2)
        self.slider.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.slider.setAccessibleName("進捗率のバー")
        self.spin = QSpinBox()
        self.spin.setRange(0, 100)
        self.spin.setSingleStep(5)
        self.spin.setSuffix(" %")
        self.spin.setFixedWidth(96)
        self.spin.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.spin.setAccessibleName("進捗率")
        lay.addWidget(self.slider, 1)
        lay.addWidget(self.spin)
        self.slider.valueChanged.connect(self._from_slider)
        self.spin.valueChanged.connect(self._from_spin)
        self.spin.editingFinished.connect(lambda: self.spin.setValue(self.value5()))

    def _from_slider(self, v: int) -> None:
        if self.spin.value() // 5 != v or self.spin.value() % 5:
            self.spin.blockSignals(True)
            self.spin.setValue(v * 5)
            self.spin.blockSignals(False)

    def _from_spin(self, v: int) -> None:
        self.slider.blockSignals(True)
        self.slider.setValue(int(round(v / 5)))
        self.slider.blockSignals(False)

    def value(self) -> int:
        return self.spin.value()

    def value5(self) -> int:
        """5刻みに丸めた値（保存に使う）。"""
        return int(round(self.spin.value() / 5)) * 5

    def setValue(self, value: int) -> None:
        self.spin.setValue(int(value))


class TimeCombo(QComboBox):
    """15分刻みの時刻選択（00:00〜24:00）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        for m in range(0, tu.DAY_MINUTES + 1, tu.SNAP_MINUTES):
            self.addItem(tu.format_hhmm(m), m)
        self.setMaxVisibleItems(16)

    def minutes(self) -> int:
        return int(self.currentData())

    def set_minutes(self, m: int) -> None:
        self.setCurrentIndex(self.findData(m))


class _CalendarHover(QObject):
    """カレンダーの日付の上にマウスを置いたとき、その日（クリックすると選ばれる日）を淡く色づける。

    QCalendarWidget の日付のマスはスタイルシートの :hover が効かないので、マウスの位置の日付に
    文字の書式（背景色）を付け、離れたら戻す。
    """

    COLOR = QColor("#E3F2FB")

    def __init__(self, cal: QCalendarWidget):
        super().__init__(cal)
        self.cal = cal
        self.view = cal.findChild(QAbstractItemView)
        self.hovered: QDate | None = None
        if self.view is not None:
            self.view.setMouseTracking(True)
            self.view.viewport().setMouseTracking(True)
            self.view.viewport().installEventFilter(self)
        cal.currentPageChanged.connect(lambda _y, _m: self._set(None))

    def date_at(self, pos) -> QDate | None:
        """表示中のマス（pos はビューポートの座標）の日付。曜日・週番号の見出しは None。"""
        index = self.view.indexAt(pos)
        if not index.isValid():
            return None
        first_row = 0 if self.cal.horizontalHeaderFormat() == QCalendarWidget.NoHorizontalHeader else 1
        first_col = 0 if self.cal.verticalHeaderFormat() == QCalendarWidget.NoVerticalHeader else 1
        row, col = index.row() - first_row, index.column() - first_col
        if row < 0 or col < 0:
            return None
        try:
            day = int(index.data())
        except (TypeError, ValueError):
            return None
        shown = QDate(self.cal.yearShown(), self.cal.monthShown(), 1)
        if row <= 1 and day > 20:
            shown = shown.addMonths(-1)  # 前の月の末の日
        elif row >= 4 and day < 15:
            shown = shown.addMonths(1)  # 次の月の初めの日
        d = QDate(shown.year(), shown.month(), day)
        return d if d.isValid() else None

    def _set(self, d: QDate | None) -> None:
        if d == self.hovered:
            return
        if self.hovered is not None:
            self.cal.setDateTextFormat(self.hovered, QTextCharFormat())
        self.hovered = d
        if d is not None:
            fmt = QTextCharFormat()
            fmt.setBackground(self.COLOR)
            self.cal.setDateTextFormat(d, fmt)

    def eventFilter(self, obj, ev):
        t = ev.type()
        if t == QEvent.MouseMove:
            self._set(self.date_at(ev.position().toPoint()))
        elif t in (QEvent.Leave, QEvent.Hide):
            self._set(None)
        return False


def enable_calendar_hover(date_edit: QDateEdit) -> None:
    """日付欄のカレンダー（ポップアップ）で、マウスを置いた日を淡く色づけるようにする。"""
    cal = date_edit.calendarWidget()
    if cal is not None and not cal.property("_wc_hover"):
        cal.setProperty("_wc_hover", True)
        _CalendarHover(cal)


# --- カテゴリ ---------------------------------------------------------------
def iter_categories(tree, prefix=()):
    """カテゴリの木を上から順に (パス, 段の深さ0〜) で返す。"""
    for node in tree:
        path = (*prefix, node.name)
        yield path, len(prefix)
        yield from iter_categories(node.children, path)


class CategoryFilterCombo(QComboBox):
    """カテゴリの木を字下げして並べたプルダウン。currentData() はパス（tuple）。

    mode="pick": 先頭に「（なし）」（データ ()）。タスクの入力用。
    mode="filter": 先頭に「すべて」（データ None）、最後に「（未分類）」（データ ("（未分類）",)）。絞り込み用。
    """

    NONE_LABEL = "（なし）"
    ALL_LABEL = "すべて"
    UNCATEGORIZED = "（未分類）"

    def __init__(self, state, mode: str = "pick", parent=None):
        super().__init__(parent)
        self.state = state
        self.mode = mode
        self.setMaxVisibleItems(20)
        self.fill()

    def fill(self, select=None) -> None:
        cur = self.path() if select is None else tuple(select)
        self.blockSignals(True)
        self.clear()
        if self.mode == "filter":
            self.addItem(self.ALL_LABEL, None)
        else:
            self.addItem(self.NONE_LABEL, ())
        for path, depth in iter_categories(self.state.category_tree):
            if depth == 0:
                self.addItem(color_icon(self.state.category_color(path[0])), path[0], path)
            else:
                self.addItem("　" * depth + "└ " + path[-1], path)
            self.setItemData(self.count() - 1, category_label_text(path), Qt.ToolTipRole)
        if self.mode == "filter":
            self.addItem(self.UNCATEGORIZED, (self.UNCATEGORIZED,))
        self.blockSignals(False)
        self.set_path(cur)

    def path(self):
        return self.currentData()

    def display_text(self) -> str:
        """閉じているときに出す文字。字下げした名前ではなく、パス全体（例: 製品A ＞ 回路 ＞ 評価）。"""
        path = self.currentData()
        if path and path != (self.UNCATEGORIZED,):
            return category_label_text(path)
        return self.currentText()

    def paintEvent(self, ev):
        from PySide6.QtWidgets import QStyle, QStyleOptionComboBox, QStylePainter
        painter = QStylePainter(self)
        opt = QStyleOptionComboBox()
        self.initStyleOption(opt)
        opt.currentText = self.display_text()
        path = self.currentData()
        if path and path != (self.UNCATEGORIZED,):
            opt.currentIcon = color_icon(self.state.category_color(path[0]))
        painter.drawComplexControl(QStyle.CC_ComboBox, opt)
        painter.drawControl(QStyle.CE_ComboBoxLabel, opt)
        painter.end()

    def set_path(self, path) -> None:
        """path を選ぶ。木にないパス（他の人が消したカテゴリなど）は末尾に足して選ぶ。"""
        if path is None:
            self.setCurrentIndex(0)
            return
        path = tuple(path)
        for i in range(self.count()):
            if self.itemData(i) == path:
                self.setCurrentIndex(i)
                return
        if not path:
            self.setCurrentIndex(0)
            return
        self.addItem(category_label_text(path), path)
        self.setCurrentIndex(self.count() - 1)


def category_label_text(path) -> str:
    from ..core.models import category_label
    return category_label(path)


class CategoryPicker(QWidget):
    """カテゴリを選ぶと、その下の枝のプルダウンが横に順に出る入力欄（最大4段）。

    [● 次世代基板 ▾] → [回路 ▾] → [評価 ▾]
    枝のないところでは次のプルダウンを出さない。上の段を変えると下の段は「（枝なし）」に戻る。
    """

    changed = Signal()
    NONE_LABEL = "（なし）"
    NO_BRANCH = "（枝なし）"

    def __init__(self, state, parent=None):
        super().__init__(parent)
        from ..core.models import MAX_CATEGORY_DEPTH
        self.state = state
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.combos: list[QComboBox] = []
        self.arrows: list[QLabel] = []
        for k in range(MAX_CATEGORY_DEPTH):
            if k:
                arrow = QLabel("→")
                arrow.setStyleSheet("color: #7A8A99;")
                lay.addWidget(arrow)
                self.arrows.append(arrow)
            combo = QComboBox()
            combo.setMinimumWidth(96)
            combo.setSizeAdjustPolicy(QComboBox.AdjustToContents)
            combo.setAccessibleName("カテゴリ" if k == 0 else f"{k}段目の枝")
            combo.currentIndexChanged.connect(lambda _i, k=k: self._level_changed(k))
            lay.addWidget(combo)
            self.combos.append(combo)
        lay.addStretch()
        self._building = False
        self.set_path(())

    # --- 木 ---
    def _children(self, path) -> list:
        """path の下の枝（Branch）。path=() ならカテゴリ（Category）。"""
        nodes = self.state.category_tree
        for name in path:
            node = next((n for n in nodes if n.name == name), None)
            if node is None:
                return []
            nodes = node.children
        return list(nodes)

    def _fill(self, k: int, select) -> None:
        combo = self.combos[k]
        combo.blockSignals(True)
        combo.clear()
        prefix = self.path_to(k)
        if k == 0:
            combo.addItem(self.NONE_LABEL, None)
            for c in self._children(()):
                combo.addItem(color_icon(self.state.category_color(c.name)), c.name, c.name)
        else:
            combo.addItem(self.NO_BRANCH, None)
            for b in self._children(prefix):
                combo.addItem(b.name, b.name)
        if select and combo.findData(select) < 0:  # 木にない名前（他の人が消した枝など）も選べるように
            combo.addItem(select, select)
        combo.setCurrentIndex(max(0, combo.findData(select)) if select else 0)
        combo.blockSignals(False)

    def _show_level(self, k: int, visible: bool) -> None:
        self.combos[k].setVisible(visible)
        if k:
            self.arrows[k - 1].setVisible(visible)

    # --- 値 ---
    def path_to(self, k: int) -> tuple:
        """k 段目より上で選んでいるパス。"""
        out = []
        for combo in self.combos[:k]:
            name = combo.currentData() if combo.isVisibleTo(self) or combo is self.combos[0] else None
            if not name:
                break
            out.append(name)
        return tuple(out)

    def path(self) -> tuple:
        return self.path_to(len(self.combos))

    def set_path(self, path) -> None:
        path = tuple(path or ())
        self._building = True
        try:
            for k in range(len(self.combos)):
                if k == 0 or (len(path) >= k and (self._children(path[:k]) or len(path) > k)):
                    self._show_level(k, True)
                    self._fill(k, path[k] if k < len(path) else None)
                else:
                    self._show_level(k, False)
        finally:
            self._building = False
        self.changed.emit()

    def refresh(self) -> None:
        """カテゴリ・枝が増えたときに作り直す（選んでいるものはそのまま）。"""
        self.set_path(self.path())

    def _level_changed(self, k: int) -> None:
        if self._building:
            return
        self.set_path(self.path_to(k + 1))

    def display_text(self) -> str:
        return category_label_text(self.path())


# --- 色を選ぶ画面 -----------------------------------------------------------
class _ColorPreview(QWidget):
    """選んだ色で、作業バーがどう見えるかの見本（タイムラインと同じ描き方）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.color = "#3A84D9"
        self.setFixedHeight(52)
        self.setMinimumWidth(300)

    def set_color(self, color: str) -> None:
        self.color = color
        self.update()

    def paintEvent(self, _ev):
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QFont
        from ..core.colors import readable, tint_hex
        shown = readable(self.color)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(1, 2, self.width() - 2, self.height() - 4)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(tint_hex(shown)))
        p.drawRoundedRect(r, 10, 10)
        p.setBrush(QColor(shown))
        p.drawEllipse(QRectF(r.left() + 10, r.top() + 10, 9, 9))
        p.setPen(QColor("#1E2A36"))
        bold = QFont(self.font())
        bold.setBold(True)
        p.setFont(bold)
        p.drawText(QRectF(r.left() + 26, r.top() + 4, r.width() - 30, 20), Qt.AlignLeft | Qt.AlignVCenter,
                   "回路図レビュー")
        p.setFont(self.font())
        p.drawText(QRectF(r.left() + 26, r.top() + 24, r.width() - 30, 20), Qt.AlignLeft | Qt.AlignVCenter,
                   "2.0h  10:00〜12:00")
        p.end()


class ColorPickerDialog:
    """見やすいことを確かめた色（プリセット）から選ぶ画面。「その他の色…」で自由な色も選べる。"""

    @staticmethod
    def get_color(initial: str | None, parent=None, title: str = "色を選ぶ") -> str | None:
        """選んだ色（#RRGGBB）を返す。キャンセルなら None。"""
        dlg = _ColorPickerDialog(initial, parent, title)
        return dlg.selected if dlg.exec() else None


class _ColorPickerDialog(QDialog):
    COLUMNS = 8

    def __init__(self, initial: str | None, parent=None, title: str = "色を選ぶ"):
        super().__init__(parent)
        from ..core.colors import PRESET_COLORS
        self.setWindowTitle(title)
        self.selected = (initial or PRESET_COLORS[0][1]).upper()
        grid = QGridLayout()
        grid.setSpacing(8)
        self.swatches: dict[str, QToolButton] = {}
        for i, (name, color) in enumerate(PRESET_COLORS):
            b = QToolButton()
            b.setObjectName("swatch")
            b.setCheckable(True)
            b.setFixedSize(36, 36)
            b.setIcon(color_icon(color, 24))
            b.setIconSize(QSize(24, 24))
            b.setToolTip(f"{name}（{color}）")
            b.setAccessibleName(name)
            b.clicked.connect(lambda _c=False, c=color: self.choose(c))
            grid.addWidget(b, i // self.COLUMNS, i % self.COLUMNS)
            self.swatches[color] = b
        self.preview = _ColorPreview()
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.setStyleSheet("color: #5B6B7B;")
        other = QPushButton("その他の色…")
        other.clicked.connect(self._other)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("背景の上でも見やすい色から選べます"))
        lay.addLayout(grid)
        lay.addWidget(QLabel("見え方"))
        lay.addWidget(self.preview)
        row = QHBoxLayout()
        row.addWidget(other)
        row.addWidget(self.note, 1)
        lay.addLayout(row)
        lay.addWidget(buttons)
        self.choose(self.selected)

    def choose(self, color: str) -> None:
        from ..core.colors import is_readable
        self.selected = color.upper()
        for c, b in self.swatches.items():
            b.setChecked(c == self.selected)
        self.preview.set_color(self.selected)
        self.note.setText("" if is_readable(self.selected) else
                          "この色は背景に対して淡いため、画面では少し濃くして表示します。")

    def _other(self) -> None:
        c = QColorDialog.getColor(QColor(self.selected), self, "その他の色")
        if c.isValid():
            self.choose(c.name())
