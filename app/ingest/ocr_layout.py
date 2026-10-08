"""仅排列识别文字框；不纠正、补写或删除识别文字。"""

from __future__ import annotations

from dataclasses import dataclass
from statistics import median


@dataclass
class OcrBox:
    text: str
    score: float
    polygon: list[list[float]]

    @property
    def bounds(self) -> tuple[float, float, float, float]:
        xs, ys = zip(*self.polygon, strict=True)
        return min(xs), min(ys), max(xs), max(ys)

    @property
    def center_y(self) -> float:
        _, top, _, bottom = self.bounds
        return (top + bottom) / 2


def inverse_polygon(
    polygon: list[list[float]],
    rotation: int,
    original_size: tuple[int, int],
) -> list[list[float]]:
    """识别框从矫正页面映射回原始扫描页像素坐标（边界坐标）。"""
    width, height = original_size
    restored = []
    for x, y in polygon:
        if rotation == 90:
            x, y = width - y, x
        elif rotation == 180:
            x, y = width - x, height - y
        elif rotation == 270:
            x, y = y, height - x
        restored.append([round(max(0, min(width, x)), 2), round(max(0, min(height, y)), 2)])
    return restored


def rows(boxes: list[OcrBox]) -> list[list[OcrBox]]:
    if not boxes:
        return []
    height = median(max(1, b.bounds[3] - b.bounds[1]) for b in boxes)
    grouped: list[list[OcrBox]] = []
    for box in sorted(boxes, key=lambda b: (b.center_y, b.bounds[0])):
        if grouped and abs(box.center_y - median(b.center_y for b in grouped[-1])) < height * 0.6:
            grouped[-1].append(box)
        else:
            grouped.append([box])
    return [sorted(row, key=lambda b: b.bounds[0]) for row in grouped]


def order_boxes(
    boxes: list[OcrBox],
    page_width: int,
    *,
    table_grid: bool = False,
) -> tuple[list[list[OcrBox]], str]:
    """有线表格保持逐行；仅对存在单一明显纵向空隙的双栏先左后右。"""
    if table_grid or len(boxes) < 6:
        return rows(boxes), "rows"
    height = median(max(1, b.bounds[3] - b.bounds[1]) for b in boxes)
    narrow = [b for b in boxes if b.bounds[2] - b.bounds[0] < page_width * 0.55]
    intervals: list[list[float]] = []
    for box in sorted(narrow, key=lambda b: b.bounds[0]):
        left, _, right, _ = box.bounds
        if intervals and left <= intervals[-1][1]:
            intervals[-1][1] = max(intervals[-1][1], right)
        else:
            intervals.append([left, right])
    gaps = [
        (a[1], b[0])
        for a, b in zip(intervals, intervals[1:], strict=False)
        if b[0] - a[1] > max(height * 2, page_width * 0.06)
    ]
    if len(gaps) != 1:
        return rows(boxes), "rows"
    split = sum(gaps[0]) / 2
    left = [b for b in boxes if b.bounds[2] < split]
    right = [b for b in boxes if b.bounds[0] > split]
    spanning = [b for b in boxes if b not in left and b not in right]
    if min(len(left), len(right)) < 3:
        return rows(boxes), "rows"
    # 两列各行都必须只有一个识别框，避免把多列流水拆成两列正文。
    if any(len(row) != 1 for side in (left, right) for row in rows(side)):
        return rows(boxes), "rows"
    result: list[list[OcrBox]] = []
    for band in rows(spanning):
        boundary = min(b.center_y for b in band)
        for side in (left, right):
            before = [b for b in side if b.center_y < boundary]
            result.extend(rows(before))
            side[:] = [b for b in side if b.center_y >= boundary]
        result.append(band)
    result.extend(rows(left))
    result.extend(rows(right))
    return result, "two_columns"
