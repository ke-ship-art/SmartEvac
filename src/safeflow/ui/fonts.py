"""Use an installed CJK font when the offscreen platform has no font database."""
import os
from pathlib import Path
from PySide6.QtGui import QFont, QFontDatabase


def ensure_font(app):
    if app is None:
        return
    if not QFontDatabase.families():
        font_path = Path(os.environ.get('WINDIR', 'C:/Windows'))/'Fonts'/'msyh.ttc'
        if font_path.is_file():
            QFontDatabase.addApplicationFont(str(font_path))
    families = QFontDatabase.families()
    for family in ('Microsoft YaHei UI', 'Microsoft YaHei', 'Noto Sans CJK SC'):
        if family in families:
            app.setFont(QFont(family, 9))
            break
