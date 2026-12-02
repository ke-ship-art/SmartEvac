"""Keep the selected workbench content readable when window space is limited."""

from PySide6.QtCore import QEvent, QObject, QSignalBlocker, Qt, Signal


class WorkbenchViews(QObject):
    compact_changed = Signal(bool)
    columns_changed = Signal(bool)

    def __init__(self, window, overview, tabs, splitter, details, sections, *, curve_tab, diagnostic_tab):
        super().__init__(window)
        self.overview = overview
        self.tabs = tabs
        self.splitter = splitter
        self.details = details
        self.sections = sections
        self.curve_tab = curve_tab
        self.diagnostic_tab = diagnostic_tab
        self.compact = None
        self.columns = None
        self._custom_split = False
        self._last_extent = None
        splitter.splitterMoved.connect(self._mark_custom_split)
        details.toggled.connect(self.toggle_details)
        sections.currentIndexChanged.connect(self.select_section)
        tabs.currentChanged.connect(self.sync_tab)
        window.installEventFilter(self)
        self.resize(window.size())

    def _mark_custom_split(self, *_):
        self._custom_split = True

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Resize:
            self.resize(event.size())
        return False

    def resize(self, size):
        columns = size.width() >= 1500
        minimum_height = 560 if columns else 640
        compact = size.width() < 950 or size.height() < minimum_height
        columns = columns and not compact
        orientation = Qt.Orientation.Horizontal if columns else Qt.Orientation.Vertical
        orientation_changed = orientation != self.splitter.orientation()
        compact_changed = compact != self.compact
        columns_changed = columns != self.columns
        if orientation_changed:
            self.splitter.setOrientation(orientation)
        if compact_changed:
            self.compact = compact
            with QSignalBlocker(self.details):
                self.details.setChecked(not compact)
            self.compact_changed.emit(compact)
            self.update_visibility()
        if columns_changed:
            self.columns = columns
            self.columns_changed.emit(columns)
        if orientation_changed or compact_changed:
            self._custom_split = False
        extent = size.width() if columns else size.height()
        if not compact and not self._custom_split and self.details.isChecked() and (
            orientation_changed or compact_changed or extent != self._last_extent
        ):
            overview_extent = extent * (55 if columns else 64) // 100
            self.splitter.setSizes([overview_extent, extent - overview_extent])
            self._last_extent = extent
        elif compact:
            self._last_extent = None

    def update_visibility(self):
        show_map = self.sections.currentIndex() == 0
        self.details.setVisible(not self.compact)
        self.sections.setVisible(self.compact)
        self.overview.setVisible(not self.compact or show_map)
        self.tabs.setVisible(not show_map if self.compact else self.details.isChecked())

    def toggle_details(self, visible):
        if self.compact:
            self.sections.setCurrentIndex(self.section_for_tab(self.tabs.currentIndex()) if visible else 0)
        else:
            self.update_visibility()

    def select_section(self, index):
        if self.compact and index > 0:
            self.tabs.setCurrentIndex(self.diagnostic_tab if index == 2 else self.curve_tab)
        self.update_visibility()

    def section_for_tab(self, index):
        return 2 if index == self.diagnostic_tab else 1

    def sync_tab(self, index):
        if self.compact and self.sections.currentIndex() > 0:
            with QSignalBlocker(self.sections):
                self.sections.setCurrentIndex(self.section_for_tab(index))

    def show_tab(self, index):
        if self.compact:
            with QSignalBlocker(self.sections):
                self.sections.setCurrentIndex(self.section_for_tab(index))
        else:
            self.details.setChecked(True)
        self.tabs.setCurrentIndex(index)
        self.update_visibility()
