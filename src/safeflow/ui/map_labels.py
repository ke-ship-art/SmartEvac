"""Lay out door labels in screen space, in lanes outside each wall."""

from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF


LANE_GAP = 4


@dataclass(frozen=True)
class DoorAnnotation:
    exit_id: str
    text: str
    rect: QRectF
    outset: int
    leader: tuple[QPointF, ...]


def layout_wall_labels(side, labels, viewport, label_height, wall_gap):
    """Place the sorted labels in the closest available lane on one wall."""
    horizontal = side in ('top', 'bottom')
    direction = -1 if side in ('top', 'left') else 1
    lo, hi = (viewport.left(), viewport.right()) if horizontal else (viewport.top(), viewport.bottom())

    def tangent(point):
        return point.x() if horizontal else point.y()

    def screen_point(anchor, along, outward):
        if horizontal:
            return QPointF(along, anchor.y() + direction * outward)
        return QPointF(anchor.x() + direction * outward, along)

    # Each slot uses distance along and away from the wall as its two axes.
    packed = []
    for exit_id, text, anchor, width in sorted(labels, key=lambda label: tangent(label[2])):
        span, thickness = (width, label_height) if horizontal else (label_height, width)
        if hi - lo < span:
            start = lo
        else:
            start = max(lo, min(tangent(anchor) - span / 2, hi - span))
        end = start + span
        depth = wall_gap
        overlaps = [slot for _, _, _, slot in packed
                    if start < slot.right() and end > slot.left()]
        for slot in sorted(overlaps, key=lambda rect: rect.top()):
            if depth + thickness + LANE_GAP <= slot.top():
                break
            depth = max(depth, int(slot.bottom()) + LANE_GAP)
        packed.append((exit_id, text, anchor, QRectF(start, depth, span, thickness)))

    channels = []
    for exit_id, text, anchor, slot in packed:
        rect = QRectF(screen_point(anchor, slot.left(), slot.top()),
                      screen_point(anchor, slot.right(), slot.bottom())).normalized()
        leader = ()
        if slot.top() > wall_gap:
            centre = tangent(anchor)
            # Route through the nearest clear channel past the closer labels.
            blocks = [(other.left() - 2, other.right() + 2) for _, _, _, other in packed
                      if other.top() < slot.top() and other.bottom() > wall_gap / 2]
            obstacles = blocks + channels
            candidates = [centre, *(edge for bounds in obstacles for edge in bounds)]
            clear = [x for x in candidates if lo <= x <= hi and not any(a < x < b for a, b in obstacles)]
            fallback_channel = max(lo, min(centre, hi)) if hi >= lo else lo
            channel = min(clear, key=lambda x: abs(x - centre), default=fallback_channel)
            channels.append((channel - 3, channel + 3))
            tip_inset = min(3.0, slot.width() / 2)
            tip = max(slot.left() + tip_inset, min(channel, slot.right() - tip_inset))
            if centre == channel == tip:
                leader = (anchor, screen_point(anchor, tip, slot.top()))
            else:
                leader = (anchor, screen_point(anchor, channel, wall_gap / 2),
                          screen_point(anchor, channel, slot.top() - LANE_GAP / 2),
                          screen_point(anchor, tip, slot.top()))
        yield DoorAnnotation(exit_id, text, rect, int(slot.bottom()), leader)
