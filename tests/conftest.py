"""Release the native Qt application before Python tears down extension modules."""
import sys
import pytest


@pytest.fixture(scope='session',autouse=True)
def release_native_gui_after_tests():
    yield
    if 'PySide6.QtWidgets' not in sys.modules:
        return
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import QCoreApplication,QEvent
    from PySide6.QtTest import QTest
    app=QApplication.instance()
    if app is not None:
        app.closeAllWindows()
        QTest.qWait(200)
        QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete)
        app.processEvents()
        # QApplication owns graphics wrappers still referenced by pytest's
        # reports. Let the binding release its singleton at interpreter exit;
        # explicit shutdown/delete can double-destroy these retained wrappers.
