"""Light palette, crisp widgets, vector icons, and perceptual color ramps."""
import math
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPalette, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QApplication, QCheckBox, QStyle, QStyleOptionButton

_DENSITY_STOPS = (
    (0.0, (254, 240, 138, 115)),
    (1.3, (250, 204, 21, 145)),
    (2.6, (251, 146, 60, 170)),
    (4.0, (220, 38, 38, 190)),
)

DENSITY_GRADIENT_CSS = (
    'qlineargradient(x1:0,y1:0,x2:1,y2:0,'
    'stop:0 rgba(254,240,138,115),'
    'stop:0.325 rgba(250,204,21,145),'
    'stop:0.65 rgba(251,146,60,170),'
    'stop:1 rgba(220,38,38,190))'
)


class WorkbenchCheckBox(QCheckBox):
    """CheckBox that paints a crisp white checkmark inside Fusion's styled indicator."""

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.isChecked():
            return
        option = QStyleOptionButton()
        self.initStyleOption(option)
        rect = self.style().subElementRect(QStyle.SubElement.SE_CheckBoxIndicator, option, self)
        if rect.isEmpty():
            return
        center = QRectF(rect).center()
        cx, cy = center.x(), center.y()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor('#ffffff'), 1.7)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.drawPolyline(QPolygonF([
            QPointF(cx - 3.6, cy + 0.1),
            QPointF(cx - 1.0, cy + 2.8),
            QPointF(cx + 3.8, cy - 2.7),
        ]))
        painter.end()


def readable_label_color(color_hex: str) -> QColor:
    """Return color_hex when its WCAG contrast against white is >= 4.5:1, else #17243b."""
    color = QColor(color_hex)
    if not color.isValid():
        return QColor('#17243b')

    def linearize(channel: float) -> float:
        return channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4

    luminance = (
        0.2126 * linearize(color.redF())
        + 0.7152 * linearize(color.greenF())
        + 0.0722 * linearize(color.blueF())
    )
    if 1.05 / (luminance + 0.05) < 4.5:
        return QColor('#17243b')
    return color


def density_color(value: float) -> QColor:
    """Map crowd density (people/m^2) to a perceptual YlOrRd translucent color."""
    numeric = float(value)
    if math.isnan(numeric) or numeric <= _DENSITY_STOPS[0][0]:
        return QColor(*_DENSITY_STOPS[0][1])
    if numeric >= _DENSITY_STOPS[-1][0]:
        return QColor(*_DENSITY_STOPS[-1][1])
    for (v0, c0), (v1, c1) in zip(_DENSITY_STOPS, _DENSITY_STOPS[1:]):
        if numeric <= v1:
            ratio = (numeric - v0) / (v1 - v0)
            return QColor(*(round(a + (b - a) * ratio) for a, b in zip(c0, c1)))
    return QColor(*_DENSITY_STOPS[-1][1])


def vector_icon(name, color='#17243b', size=14) -> QIcon:
    """Render a crisp @2x DPR vector icon for toolbar and panel controls."""
    logical = max(8, int(size))
    dpr = 2.0
    pixmap = QPixmap(round(logical * dpr), round(logical * dpr))
    pixmap.fill(Qt.GlobalColor.transparent)
    pixmap.setDevicePixelRatio(dpr)

    k = logical / 14.0
    ink = QColor(color)
    stroke = QPen(ink, max(1.2, 1.55 * k), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)

    def pt(x: float, y: float) -> QPointF:
        return QPointF(x * k, y * k)

    def rc(x: float, y: float, w: float, h: float) -> QRectF:
        return QRectF(x * k, y * k, w * k, h * k)

    def poly(points) -> QPolygonF:
        return QPolygonF([pt(x, y) for x, y in points])

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    try:
        if name == 'play':
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(ink)
            painter.drawPolygon(poly(((3.4, 2.2), (11.6, 7.0), (3.4, 11.8))))
        elif name == 'pause':
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(ink)
            painter.drawRoundedRect(rc(3.0, 2.5, 2.6, 9.0), 0.8 * k, 0.8 * k)
            painter.drawRoundedRect(rc(8.4, 2.5, 2.6, 9.0), 0.8 * k, 0.8 * k)
        elif name == 'step':
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(ink)
            painter.drawPolygon(poly(((2.4, 2.6), (8.6, 7.0), (2.4, 11.4))))
            painter.drawRoundedRect(rc(9.9, 2.6, 1.9, 8.8), 0.7 * k, 0.7 * k)
        elif name == 'end':
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(ink)
            painter.drawPolygon(poly(((1.4, 3.0), (6.0, 7.0), (1.4, 11.0))))
            painter.drawPolygon(poly(((5.8, 3.0), (10.4, 7.0), (5.8, 11.0))))
            painter.drawRoundedRect(rc(11.1, 2.6, 1.8, 8.8), 0.7 * k, 0.7 * k)
        elif name == 'compare':
            painter.setPen(stroke)
            painter.drawLine(pt(2.2, 4.3), pt(11.4, 4.3))
            painter.drawPolyline(poly(((9.0, 2.0), (11.6, 4.3), (9.0, 6.6))))
            painter.drawLine(pt(11.8, 9.7), pt(2.6, 9.7))
            painter.drawPolyline(poly(((5.0, 7.4), (2.4, 9.7), (5.0, 12.0))))
        elif name == 'more':
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(ink)
            for cx in (2.8, 7.0, 11.2):
                painter.drawEllipse(pt(cx, 7.0), 1.3 * k, 1.3 * k)
        elif name == 'fit':
            painter.setPen(stroke)
            for corner in (
                ((2.2, 5.0), (2.2, 2.2), (5.0, 2.2)),
                ((9.0, 2.2), (11.8, 2.2), (11.8, 5.0)),
                ((2.2, 9.0), (2.2, 11.8), (5.0, 11.8)),
                ((9.0, 11.8), (11.8, 11.8), (11.8, 9.0)),
            ):
                painter.drawPolyline(poly(corner))
        elif name in ('zoom_in', 'zoom_out'):
            painter.setPen(stroke)
            painter.drawEllipse(rc(1.5, 1.5, 8.6, 8.6))
            painter.drawLine(pt(8.9, 8.9), pt(12.2, 12.2))
            inner = QPen(ink, max(1.4, 1.45 * k), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            painter.setPen(inner)
            painter.drawLine(pt(3.8, 5.8), pt(7.8, 5.8))
            if name == 'zoom_in':
                painter.drawLine(pt(5.8, 3.8), pt(5.8, 7.8))
        elif name == 'diagnostics':
            painter.setPen(stroke)
            painter.drawPolyline(poly(((1.6, 7.4), (3.9, 7.4), (5.5, 2.7), (8.3, 11.3), (10.0, 7.4), (12.4, 7.4))))
        elif name == 'export':
            painter.setPen(stroke)
            painter.drawLine(pt(7.0, 8.9), pt(7.0, 2.2))
            painter.drawPolyline(poly(((4.4, 4.8), (7.0, 2.1), (9.6, 4.8))))
            painter.drawPolyline(poly(((2.2, 8.8), (2.2, 11.8), (11.8, 11.8), (11.8, 8.8))))
        elif name == 'return':
            painter.setPen(stroke)
            painter.drawPolyline(poly(((5.1, 2.3), (2.4, 4.8), (5.1, 7.3))))
            path = QPainterPath(pt(2.6, 4.8))
            path.lineTo(pt(8.7, 4.8))
            path.arcTo(rc(5.7, 4.8, 6.0, 6.0), 90.0, -180.0)
            path.lineTo(pt(4.5, 10.8))
            painter.drawPath(path)
        elif name == 'new_run':
            painter.setPen(stroke)
            painter.drawEllipse(rc(2.1, 2.1, 9.8, 9.8))
            painter.drawLine(pt(4.6, 7.0), pt(9.4, 7.0))
            painter.drawLine(pt(7.0, 4.6), pt(7.0, 9.4))
        else:
            raise ValueError(f'Unknown vector icon name: {name}')
    finally:
        painter.end()

    icon = QIcon()
    icon.addPixmap(pixmap)
    return icon


def apply_light_theme(widget):
    app = QApplication.instance()
    palette = QPalette()
    colors = {
        QPalette.ColorRole.Window: '#f3f6fb',
        QPalette.ColorRole.WindowText: '#17243b',
        QPalette.ColorRole.Base: '#ffffff',
        QPalette.ColorRole.AlternateBase: '#edf2fa',
        QPalette.ColorRole.Text: '#17243b',
        QPalette.ColorRole.Button: '#ffffff',
        QPalette.ColorRole.ButtonText: '#17243b',
        QPalette.ColorRole.Highlight: '#2463eb',
        QPalette.ColorRole.HighlightedText: '#ffffff',
        QPalette.ColorRole.ToolTipBase: '#ffffff',
        QPalette.ColorRole.ToolTipText: '#17243b',
    }
    for role, color in colors.items():
        palette.setColor(role, QColor(color))
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor('#334155'))
    if app is not None:
        # Native Windows controls can retain dark-mode colors despite a widget palette.
        # Fusion paints all states consistently using the palette specified here.
        if app.style().objectName().lower() != 'fusion':
            app.setStyle('Fusion')
        app.setPalette(palette)
    widget.setPalette(palette)
    widget.setStyleSheet('''
        QWidget { color: #17243b; font-size: 13px; }
        QMainWindow { background: #f3f6fb; }
        QLabel, QCheckBox, QGroupBox { color: #17243b; background: transparent; }
        QGroupBox { font-weight: 600; }
        QPushButton { color: #17243b; background: #ffffff; border: 1px solid #bac7d8; border-radius: 5px; padding: 7px; }
        QPushButton:hover { background: #e8efff; border-color: #7298ed; }
        QPushButton:pressed { background: #dbe7ff; }
        QPushButton:disabled { color: #334155; background: #e9eef5; border-color: #ced7e3; }
        QLabel:disabled, QCheckBox:disabled, QGroupBox:disabled { color: #17243b; }
        QCheckBox { spacing: 6px; padding: 2px; }
        QCheckBox::indicator { width: 13px; height: 13px; background: #ffffff; border: 1px solid #64748b; border-radius: 3px; }
        QCheckBox::indicator:unchecked { background: #ffffff; border: 1px solid #64748b; }
        QCheckBox::indicator:unchecked:hover { border-color: #2459b6; }
        QCheckBox::indicator:checked { background: #2459b6; border-color: #2459b6; }
        QCheckBox::indicator:checked:hover { background: #1e4c9c; border-color: #1e4c9c; }
        QCheckBox::indicator:disabled, QCheckBox::indicator:unchecked:disabled { background: #e9eef5; border-color: #94a3b8; }
        QCheckBox::indicator:checked:disabled { background: #64748b; border-color: #64748b; }
        QComboBox, QSpinBox { color: #17243b; background: white; padding: 5px; border: 1px solid #bac7d8; border-radius: 4px; }
        QComboBox:disabled, QSpinBox:disabled { color: #334155; background: #e9eef5; }
        QComboBox QAbstractItemView { color: #17243b; background: white; selection-background-color: #dbe7ff; selection-color: #17243b; }
        QTabWidget::pane { border: 1px solid #d8e3f0; border-radius: 6px; background: #ffffff; top: -1px; }
        QTabBar::tab {
            color: #475569; background: #e9eff8; border: 1px solid #d8e3f0;
            border-bottom-color: #d8e3f0; border-top-left-radius: 5px; border-top-right-radius: 5px;
            min-height: 28px; padding: 0 16px; margin-right: 2px;
        }
        QTabBar::tab:hover { color: #17243b; background: #edf4ff; }
        QTabBar::tab:selected { color: #17243b; background: #ffffff; font-weight: 600; border-bottom-color: #ffffff; }
        QTableWidget { color: #17243b; background: white; gridline-color: #d7e0ec; }
        QHeaderView::section { color: #17243b; background: #e9eff8; padding: 5px; border: 1px solid #d7e0ec; }
        QStatusBar { color: #17243b; background: #e9eff8; }
        QScrollArea { border: 1px solid #d7e0ec; background: #f3f6fb; }
    ''')
