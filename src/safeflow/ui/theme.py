"""An explicit light palette keeps text legible under Windows dark mode."""
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication


def apply_light_theme(widget):
    app = QApplication.instance()
    # Native Windows controls can retain dark-mode colors despite a widget palette.
    # Fusion paints all states consistently using the palette specified here.
    if app.style().objectName().lower() != 'fusion':
        app.setStyle('Fusion')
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
        QComboBox, QSpinBox { color: #17243b; background: white; padding: 5px; border: 1px solid #bac7d8; border-radius: 4px; }
        QComboBox:disabled, QSpinBox:disabled { color: #334155; background: #e9eef5; }
        QComboBox QAbstractItemView { color: #17243b; background: white; selection-background-color: #dbe7ff; selection-color: #17243b; }
        QTableWidget { color: #17243b; background: white; gridline-color: #d7e0ec; }
        QHeaderView::section { color: #17243b; background: #e9eff8; padding: 5px; border: 1px solid #d7e0ec; }
        QStatusBar { color: #17243b; background: #e9eff8; }
        QScrollArea { border: 1px solid #d7e0ec; background: #f3f6fb; }
    ''')
