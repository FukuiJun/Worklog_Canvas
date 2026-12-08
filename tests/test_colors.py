"""作業バーの色: カテゴリ色、単発作業は灰色、カテゴリ未設定は茶色（F-02）。"""
import datetime as dt

from worklog_canvas.core.colors import ONEOFF_COLOR, UNCATEGORIZED_COLOR, worklog_color
from worklog_canvas.core.models import KIND_ONEOFF, SubItem, Task, Worklog

DAY = dt.date(2026, 11, 9)
COLORS = {"治具": "#F28E2B"}
TASKS = {"T-0001": Task("T-0001", "A", category="治具"), "T-0002": Task("T-0002", "B"),
         "T-0003": Task("T-0003", "C", category="消えたカテゴリ")}


def test_colors():
    assert worklog_color(Worklog("W", DAY, 600, 660, task_id="T-0001"), TASKS, COLORS) == "#F28E2B"
    assert worklog_color(Worklog("W", DAY, 600, 660, task_id="T-0002"), TASKS, COLORS) == UNCATEGORIZED_COLOR
    assert worklog_color(Worklog("W", DAY, 600, 660, task_id="T-0003"), TASKS, COLORS) == UNCATEGORIZED_COLOR
    oneoff = Worklog("W", DAY, 600, 660, kind=KIND_ONEOFF, title="会議", subs=[SubItem(task_id="T-0001")])
    assert worklog_color(oneoff, TASKS, COLORS) == ONEOFF_COLOR  # 色はメインで決める
    assert UNCATEGORIZED_COLOR != ONEOFF_COLOR



# --- 見やすい色（プリセット・自動で濃くする） ---
def test_presets_are_readable_on_white_and_tint():
    from worklog_canvas.core.colors import (
        CATEGORY_PALETTE, PRESET_COLORS, contrast_ratio, is_readable, tint_hex,
    )
    colors = [c for _, c in PRESET_COLORS]
    assert len(colors) == 16 and len(set(colors)) == 16
    assert len({n for n, _ in PRESET_COLORS}) == 16
    for name, c in PRESET_COLORS:
        assert contrast_ratio(c, "#FFFFFF") >= 3.0, name
        assert contrast_ratio(c, tint_hex(c)) >= 3.0, name  # 作業バーの淡い地の上でも見える
        assert is_readable(c), name
    assert set(CATEGORY_PALETTE) <= set(colors) and len(CATEGORY_PALETTE) == 8


def test_readable_darkens_only_pale_colors():
    from worklog_canvas.core.colors import contrast_ratio, readable, tint_hex
    for pale in ("#FFFF80", "#CCFF33", "#FFFFE0", "#9E9E9E"):
        c = readable(pale)
        assert c != pale and contrast_ratio(c, tint_hex(c)) >= 3.0
    assert readable("#2A78D6") == "#2A78D6"  # もともと濃い色はそのまま
    assert readable("#6d4c41") == "#6D4C41"
    # 色相は保つ（黄色は黄色系のまま: 赤と緑が同じくらい、青は少ない）
    r, g, b = (int(readable("#FFFF80")[i:i + 2], 16) for i in (1, 3, 5))
    assert abs(r - g) < 10 and b < r


def test_state_shows_pale_task_color_darker(sample_folder):
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from worklog_canvas.core.colors import readable
    from worklog_canvas.core.settings import Settings
    from worklog_canvas.ui.state import AppState
    QApplication.instance() or QApplication([])
    repo = sample_folder.user("fukui")
    t = repo.tasks[0]
    t.color = "#FFFF80"  # 保存する色はそのまま
    state = AppState(sample_folder, repo, Settings())
    assert state.task_color(t) == readable("#FFFF80") != "#FFFF80"
    assert t.color == "#FFFF80"


def test_color_picker_dialog(monkeypatch):
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import QApplication, QColorDialog
    from worklog_canvas.core.colors import PRESET_COLORS
    from worklog_canvas.ui.widgets import _ColorPickerDialog
    QApplication.instance() or QApplication([])
    dlg = _ColorPickerDialog("#3a84d9")
    assert dlg.selected == "#3A84D9" and dlg.swatches["#3A84D9"].isChecked()
    green = dict(PRESET_COLORS)["緑"]
    dlg.swatches[green].click()
    assert dlg.selected == green and dlg.preview.color == green and dlg.note.text() == ""
    assert not dlg.swatches["#3A84D9"].isChecked()
    monkeypatch.setattr(QColorDialog, "getColor", lambda *a, **k: QColor("#ffff80"))
    dlg._other()
    assert dlg.selected == "#FFFF80" and "少し濃く" in dlg.note.text()
    assert not any(b.isChecked() for b in dlg.swatches.values())
