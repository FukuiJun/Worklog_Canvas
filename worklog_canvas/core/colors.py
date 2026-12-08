"""作業バーの表示色（F-02）。"""
from __future__ import annotations

from typing import Mapping

from .models import KIND_ONEOFF, Task, Worklog

ONEOFF_COLOR = "#8A8A8A"  # 単発作業（灰色。白い背景・淡い地の上でも見える濃さ）
# カテゴリ未設定（またはカテゴリが categories.json に無い）タスクの色。
# 単発作業の灰色・既定のカテゴリ色8色のいずれとも、色覚の違いを含めて見分けられる濃い茶色
# （色の検証スクリプトで確認済み）。
UNCATEGORIZED_COLOR = "#6D4C41"

# 色を選ぶ画面に並べる色（プリセット）。白い背景と作業バーの淡い地（TINT_AMOUNT）の両方に対して
# コントラスト比 3:1 以上（WCAG の図形の基準）になることを確かめた16色。色相と明るさがばらけるように並べる。
PRESET_COLORS: list[tuple[str, str]] = [
    ("青", "#3A84D9"), ("水色", "#148CB8"), ("藍", "#3B4AB0"), ("紫", "#8B66CC"),
    ("赤紫", "#C15AC1"), ("ピンク", "#DA4E8F"), ("赤", "#DE515B"), ("朱", "#B2421F"),
    ("橙", "#CE660B"), ("黄土", "#AA7B0E"), ("オリーブ", "#828922"), ("緑", "#2C963A"),
    ("深緑", "#15653D"), ("青緑", "#159189"), ("茶", "#784A33"), ("灰青", "#70869C"),
]
_PRESET = dict(PRESET_COLORS)

# 新しいカテゴリに提案する色（この順に、まだ使われていない色を選ぶ）。プリセットから、隣り合う色が見分けやすい8色。
CATEGORY_PALETTE = [_PRESET[n] for n in ("青", "橙", "青緑", "黄土", "ピンク", "緑", "紫", "赤")]

TINT_AMOUNT = 0.14  # 作業バーの地: 色を白にこの割合で混ぜる（ui/theme.tint と同じ）
MIN_CONTRAST = 3.0  # 点・進捗の塗りなど、色そのものを描くときに必要なコントラスト比


# --- 見やすさ（コントラスト） ---------------------------------------------------
def _rgb(color: str) -> tuple[int, int, int]:
    c = color.lstrip("#")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def _hex(rgb) -> str:
    return "#%02X%02X%02X" % tuple(max(0, min(255, round(v))) for v in rgb)


def relative_luminance(color: str) -> float:
    def lin(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = _rgb(color)
    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)


def contrast_ratio(a: str, b: str) -> float:
    la, lb = sorted((relative_luminance(a), relative_luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def tint_hex(color: str, amount: float = TINT_AMOUNT) -> str:
    """色を白に混ぜた淡い色（作業バーの地）。"""
    return _hex(255 * (1 - amount) + v * amount for v in _rgb(color))


def is_readable(color: str, min_ratio: float = MIN_CONTRAST) -> bool:
    """白い背景と、その色の淡い地の両方に対して十分なコントラストがあるか。"""
    return contrast_ratio(color, tint_hex(color)) >= min_ratio  # 地は白より暗いので、地で足りれば白でも足りる


_READABLE_CACHE: dict[str, str] = {}


def readable(color: str, min_ratio: float = MIN_CONTRAST) -> str:
    """表示用の色。淡すぎる色（例: 薄い黄色）は、色相を変えずに明るさだけ下げて見やすくする。

    保存してある色は変えない（表示のときだけ使う）。もともと十分濃い色はそのまま返す。
    """
    key = f"{color.upper()}/{min_ratio}"
    if key in _READABLE_CACHE:
        return _READABLE_CACHE[key]
    import colorsys
    out = color.upper()
    if not is_readable(out, min_ratio):
        r, g, b = (v / 255 for v in _rgb(out))
        h, lum, sat = colorsys.rgb_to_hls(r, g, b)
        while lum > 0 and not is_readable(out, min_ratio):
            lum = max(0.0, lum - 0.01)
            out = _hex(v * 255 for v in colorsys.hls_to_rgb(h, lum, sat))
    _READABLE_CACHE[key] = out
    return out


def next_category_color(used: set[str]) -> str:
    used_upper = {c.upper() for c in used}
    for c in CATEGORY_PALETTE:
        if c not in used_upper:
            return c
    return CATEGORY_PALETTE[len(used) % len(CATEGORY_PALETTE)]


def task_color(task: Task | None, category_colors: Mapping[str, str]) -> str:
    """タスクの色。タスクに色を選んであればそれ、なければカテゴリの色（カテゴリなしは茶色）。"""
    if task is not None and task.color:
        return task.color
    if task is None or not task.category:
        return UNCATEGORIZED_COLOR
    return category_colors.get(task.category, UNCATEGORIZED_COLOR)


def worklog_color(w: Worklog, tasks_by_id: Mapping[str, Task], category_colors: Mapping[str, str]) -> str:
    """作業バーの色はメインで決める（メインが単発作業なら灰色）。"""
    if w.kind == KIND_ONEOFF:
        return ONEOFF_COLOR
    return task_color(tasks_by_id.get(w.task_id), category_colors)
