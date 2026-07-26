from PySide6.QtCore import Qt

from legal_review.ui import MainWindow


def test_preview_is_side_by_side(qtbot):
    window = MainWindow()
    qtbot.addWidget(window)

    assert window.tabs.count() == 2
    assert window.tabs.tabText(0) == "Review"
    assert window.tabs.tabText(1) == "Mapping"
    assert window.main_splitter.orientation() == Qt.Horizontal
    assert window.review_splitter.orientation() == Qt.Vertical
    assert window.main_splitter.widget(1) is window.preview
    assert "#0f172a" in window.preview.styleSheet()
    assert "#0f172a" in window.styleSheet()
    assert window.web_preview.parent() is not None
    assert window.mapping_preview.parent() is not None
    assert window.mapping_path.isReadOnly()
    assert window.mapping_export_button.isEnabled() is False
