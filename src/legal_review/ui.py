from __future__ import annotations

import html
import re
import tempfile
import traceback
from pathlib import Path

from PySide6.QtCore import QObject, QThread, Qt, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QComboBox,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)
from PySide6.QtWebEngineWidgets import QWebEngineView

from .analysis import ReviewEngine
from .mapping import MappingEngine
from .mapping_reports import write_mapping_bundle, write_mapping_html
from .models import AnalysisResult, Finding, MappingResult
from .reports import write_html, write_report_bundle

BLOCK_RE = re.compile(r"\bblock\s+(\d+)\b")


class AnalysisWorker(QObject):
    completed = Signal(object)
    failed = Signal(str)

    def __init__(self, paths: list[str]) -> None:
        super().__init__()
        self.paths = paths

    def run(self) -> None:
        try:
            self.completed.emit(ReviewEngine().analyse_paths(self.paths))
        except Exception:
            self.failed.emit(traceback.format_exc())


class MappingWorker(QObject):
    completed = Signal(object)
    failed = Signal(str)

    def __init__(self, path: str, source_text: str) -> None:
        super().__init__()
        self.path = path
        self.source_text = source_text

    def run(self) -> None:
        try:
            self.completed.emit(MappingEngine().map_path(self.path, self.source_text))
        except Exception:
            self.failed.emit(traceback.format_exc())


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Legal Document Analysis")
        self.resize(1280, 800)
        self.result: AnalysisResult | None = None
        self.findings: list[Finding] = []
        self.thread: QThread | None = None
        self.worker: AnalysisWorker | None = None
        self.mapping_result: MappingResult | None = None
        self.mapping_thread: QThread | None = None
        self.mapping_worker: MappingWorker | None = None
        self.preview_cache = tempfile.TemporaryDirectory(prefix="legal-review-preview-")
        self._apply_dark_theme()
        self._build_ui()

    def _apply_dark_theme(self) -> None:
        self.setStyleSheet(
            """
            QMainWindow, QWidget {
                background: #0f172a;
                color: #f2f4f7;
            }
            QTabWidget::pane {
                border: 1px solid #344054;
                background: #101828;
            }
            QTabBar::tab {
                background: #182230;
                color: #98a2b3;
                border: 1px solid #344054;
                border-bottom: none;
                padding: 9px 24px;
                margin-right: 2px;
            }
            QTabBar::tab:selected {
                background: #253550;
                color: #ffffff;
                border-top: 2px solid #53b1fd;
            }
            QPushButton {
                background: #263244;
                color: #f2f4f7;
                border: 1px solid #475467;
                border-radius: 5px;
                padding: 7px 12px;
            }
            QPushButton:hover { background: #344054; }
            QPushButton:pressed { background: #1d2939; }
            QPushButton:disabled { color: #667085; background: #1d2939; }
            QLineEdit, QPlainTextEdit, QListWidget, QTableWidget, QTextBrowser, QComboBox {
                background: #101828;
                color: #f2f4f7;
                border: 1px solid #344054;
                selection-background-color: #175cd3;
            }
            QHeaderView::section {
                background: #182230;
                color: #d0d5dd;
                border: 1px solid #344054;
                padding: 5px;
            }
            QProgressBar {
                background: #101828;
                color: #f2f4f7;
                border: 1px solid #344054;
                border-radius: 4px;
                text-align: center;
            }
            QProgressBar::chunk { background: #175cd3; }
            QSplitter::handle { background: #344054; }
            QScrollBar:vertical {
                background: #101828;
                width: 13px;
                margin: 0;
            }
            QScrollBar::handle:vertical {
                background: #667085;
                min-height: 24px;
                border-radius: 6px;
                margin: 2px;
            }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
            """
        )

    def _build_ui(self) -> None:
        root = QWidget()
        layout = QVBoxLayout(root)
        title = QLabel(
            "<h2>Local Legal Document Analysis</h2>"
            "<p>Review related legal documents or map pasted legal concepts to a DOCX/PDF source. "
            "All processing stays on this computer.</p>"
        )
        title.setWordWrap(True)
        layout.addWidget(title)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_review_tab(), "Review")
        self.tabs.addTab(self._build_mapping_tab(), "Mapping")
        layout.addWidget(self.tabs, 1)
        self.setCentralWidget(root)

    def _build_review_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        file_buttons = QHBoxLayout()
        add_button = QPushButton("Add DOCX files")
        add_button.clicked.connect(self.add_files)
        remove_button = QPushButton("Remove selected")
        remove_button.clicked.connect(self.remove_files)
        self.analyse_button = QPushButton("Analyse")
        self.analyse_button.clicked.connect(self.analyse)
        file_buttons.addWidget(add_button)
        file_buttons.addWidget(remove_button)
        file_buttons.addStretch()
        file_buttons.addWidget(self.analyse_button)
        layout.addLayout(file_buttons)

        self.file_list = QListWidget()
        self.file_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.file_list.setMaximumHeight(130)
        layout.addWidget(self.file_list)

        self.progress = QProgressBar()
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        layout.addWidget(self.progress)

        filters = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter findings")
        self.search.textChanged.connect(self.apply_filters)
        self.severity_filter = QComboBox()
        self.severity_filter.addItems(["All severities", "error", "warning", "info"])
        self.severity_filter.currentTextChanged.connect(self.apply_filters)
        self.category_filter = QComboBox()
        self.category_filter.addItem("All categories")
        self.category_filter.currentTextChanged.connect(self.apply_filters)
        filters.addWidget(self.search, 1)
        filters.addWidget(self.severity_filter)
        filters.addWidget(self.category_filter)

        self.main_splitter = QSplitter(Qt.Horizontal)
        self.review_splitter = QSplitter(Qt.Vertical)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["Severity", "Category", "Document", "Location", "Finding", "Confidence"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSortingEnabled(True)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        self.table.itemSelectionChanged.connect(self.show_selected)
        self.review_splitter.addWidget(self.table)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setPlaceholderText("Select a finding to view its evidence and suggested correction.")
        self.review_splitter.addWidget(self.detail)
        self.review_splitter.setSizes([520, 220])
        self.main_splitter.addWidget(self.review_splitter)
        self.preview = QTextBrowser()
        self.preview.setOpenExternalLinks(False)
        self.preview.setStyleSheet(
            "QTextBrowser { background: #0f172a; color: #f2f4f7; border: 1px solid #344054; }"
        )
        self.main_splitter.addWidget(self.preview)
        self.main_splitter.setStretchFactor(0, 1)
        self.main_splitter.setStretchFactor(1, 1)
        self.main_splitter.setSizes([640, 640])
        self.web_preview = QWebEngineView()
        self.web_preview.setHtml(
            "<html><body style='font-family:Segoe UI;background:#0f172a;color:#f2f4f7;"
            "display:flex;align-items:center;justify-content:center;height:100vh;margin:0'>"
            "<div style='background:#1f2937;padding:30px 40px;border:1px solid #344054'>"
            "<h2>Document review preview</h2><p>Add DOCX files and run analysis.</p></div>"
            "</body></html>"
        )
        layout.addWidget(self.web_preview, 1)

        report_buttons = QHBoxLayout()
        self.export_button = QPushButton("Export review package")
        self.export_button.setEnabled(False)
        self.export_button.clicked.connect(self.export_reports)
        report_buttons.addStretch()
        report_buttons.addWidget(self.export_button)
        layout.addLayout(report_buttons)
        return tab

    def _build_mapping_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        instructions = QLabel(
            "<b>Concept mapping</b> compares each concept in pasted text with the selected legal document. "
            "It reports direct coverage, partial coverage, missing concepts, and differences in actor, "
            "obligation strength, prohibition, or omitted elements."
        )
        instructions.setWordWrap(True)
        layout.addWidget(instructions)

        self.mapping_input_panel = QSplitter(Qt.Horizontal)
        source_panel = QWidget()
        source_layout = QVBoxLayout(source_panel)
        source_layout.addWidget(QLabel("<b>1. Reference document</b><br>Select one DOCX or text-based PDF."))
        source_row = QHBoxLayout()
        self.mapping_path = QLineEdit()
        self.mapping_path.setReadOnly(True)
        self.mapping_path.setPlaceholderText("No reference document selected")
        source_button = QPushButton("Select DOCX or PDF")
        source_button.clicked.connect(self.select_mapping_source)
        source_row.addWidget(self.mapping_path, 1)
        source_row.addWidget(source_button)
        source_layout.addLayout(source_row)
        source_layout.addStretch()

        text_panel = QWidget()
        text_layout = QVBoxLayout(text_panel)
        text_layout.addWidget(QLabel("<b>2. Concepts or comparison text</b>"))
        self.mapping_text = QPlainTextEdit()
        self.mapping_text.setPlaceholderText(
            "Paste powers, duties, restrictions, clauses, a checklist, or text from another agreement.\n\n"
            "Numbered items are treated as separate concepts."
        )
        text_layout.addWidget(self.mapping_text, 1)
        self.mapping_input_panel.addWidget(source_panel)
        self.mapping_input_panel.addWidget(text_panel)
        self.mapping_input_panel.setStretchFactor(0, 1)
        self.mapping_input_panel.setStretchFactor(1, 1)
        self.mapping_input_panel.setSizes([500, 700])
        self.mapping_input_panel.setMaximumHeight(245)
        layout.addWidget(self.mapping_input_panel)

        action_row = QHBoxLayout()
        self.mapping_inputs_button = QPushButton("Hide inputs")
        self.mapping_inputs_button.clicked.connect(self.toggle_mapping_inputs)
        self.mapping_progress = QProgressBar()
        self.mapping_progress.setRange(0, 1)
        self.mapping_progress.setValue(0)
        self.mapping_button = QPushButton("Map concepts")
        self.mapping_button.clicked.connect(self.run_mapping)
        self.mapping_export_button = QPushButton("Export mapping package")
        self.mapping_export_button.setEnabled(False)
        self.mapping_export_button.clicked.connect(self.export_mapping)
        action_row.addWidget(self.mapping_inputs_button)
        action_row.addWidget(self.mapping_progress, 1)
        action_row.addWidget(self.mapping_button)
        action_row.addWidget(self.mapping_export_button)
        layout.addLayout(action_row)

        self.mapping_preview = QWebEngineView()
        self.mapping_preview.setHtml(
            "<html><body style='font-family:Segoe UI;background:#0f172a;color:#f2f4f7;"
            "display:flex;align-items:center;justify-content:center;height:100vh;margin:0'>"
            "<div style='background:#1f2937;padding:30px 40px;border:1px solid #344054;max-width:620px'>"
            "<h2>Legal concept mapping</h2><p>Select a reference document, paste the concepts to compare, "
            "then choose <b>Map concepts</b>.</p></div></body></html>"
        )
        layout.addWidget(self.mapping_preview, 1)
        return tab

    def toggle_mapping_inputs(self) -> None:
        visible = not self.mapping_input_panel.isHidden()
        self.mapping_input_panel.setVisible(not visible)
        self.mapping_inputs_button.setText("Show inputs" if visible else "Hide inputs")

    def add_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Select legal documents", "", "Word documents (*.docx)")
        existing = {self.file_list.item(index).text() for index in range(self.file_list.count())}
        for path in paths:
            if path not in existing:
                self.file_list.addItem(path)

    def remove_files(self) -> None:
        for item in self.file_list.selectedItems():
            self.file_list.takeItem(self.file_list.row(item))

    def select_mapping_source(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select mapping reference document",
            "",
            "Legal documents (*.docx *.pdf);;Word documents (*.docx);;PDF documents (*.pdf)",
        )
        if path:
            self.mapping_path.setText(path)
            self.mapping_result = None
            self.mapping_export_button.setEnabled(False)

    def run_mapping(self) -> None:
        path = self.mapping_path.text().strip()
        source_text = self.mapping_text.toPlainText().strip()
        if not path:
            QMessageBox.information(self, "No reference document", "Select one DOCX or PDF reference document.")
            return
        if not source_text:
            QMessageBox.information(self, "No concepts", "Paste the concepts or comparison text to map.")
            return
        self.mapping_button.setEnabled(False)
        self.mapping_export_button.setEnabled(False)
        self.mapping_progress.setRange(0, 0)
        self.mapping_preview.setHtml(
            "<html><body style='font-family:Segoe UI;background:#0f172a;color:#f2f4f7;"
            "display:flex;align-items:center;justify-content:center;height:100vh;margin:0'>"
            "<h2>Mapping concepts...</h2></body></html>"
        )
        self.mapping_thread = QThread(self)
        self.mapping_worker = MappingWorker(path, source_text)
        self.mapping_worker.moveToThread(self.mapping_thread)
        self.mapping_thread.started.connect(self.mapping_worker.run)
        self.mapping_worker.completed.connect(self.mapping_completed)
        self.mapping_worker.failed.connect(self.mapping_failed)
        self.mapping_worker.completed.connect(self.mapping_thread.quit)
        self.mapping_worker.failed.connect(self.mapping_thread.quit)
        self.mapping_thread.finished.connect(self.mapping_worker.deleteLater)
        self.mapping_thread.finished.connect(self.mapping_thread.deleteLater)
        self.mapping_thread.start()

    def mapping_completed(self, result: MappingResult) -> None:
        self.mapping_result = result
        preview_path = Path(self.preview_cache.name) / "legal-concept-mapping.html"
        write_mapping_html(result, preview_path)
        self.mapping_preview.load(QUrl.fromLocalFile(str(preview_path)))
        self.mapping_progress.setRange(0, 1)
        self.mapping_progress.setValue(1)
        self.mapping_button.setEnabled(True)
        self.mapping_export_button.setEnabled(True)

    def mapping_failed(self, trace: str) -> None:
        self.mapping_progress.setRange(0, 1)
        self.mapping_progress.setValue(0)
        self.mapping_button.setEnabled(True)
        self.mapping_preview.setHtml(
            "<html><body style='font-family:Segoe UI;background:#0f172a;color:#f97066;padding:30px'>"
            f"<h2>Mapping failed</h2><pre>{html.escape(trace)}</pre></body></html>"
        )
        QMessageBox.critical(self, "Mapping failed", trace.splitlines()[-1] if trace else "Unknown error")

    def export_mapping(self) -> None:
        if self.mapping_result is None:
            return
        directory = QFileDialog.getExistingDirectory(self, "Choose mapping report folder")
        if not directory:
            return
        html_path, json_path = write_mapping_bundle(self.mapping_result, directory)
        message = QMessageBox(self)
        message.setWindowTitle("Mapping exported")
        message.setText(
            f"Created interactive mapping:\n{html_path}\n\n"
            f"Machine-readable mapping:\n{json_path}"
        )
        open_button = message.addButton("Open HTML", QMessageBox.AcceptRole)
        message.addButton(QMessageBox.Close)
        message.exec()
        if message.clickedButton() is open_button:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(html_path)))

    def analyse(self) -> None:
        paths = [self.file_list.item(index).text() for index in range(self.file_list.count())]
        if not paths:
            QMessageBox.information(self, "No documents", "Add at least one DOCX file.")
            return
        self.analyse_button.setEnabled(False)
        self.export_button.setEnabled(False)
        self.progress.setRange(0, 0)
        self.detail.setPlainText("Analysing documents...")
        self.web_preview.setHtml(
            "<html><body style='font-family:Segoe UI;background:#0f172a;color:#f2f4f7;"
            "display:flex;align-items:center;justify-content:center;height:100vh;margin:0'>"
            "<h2>Analysing documents...</h2></body></html>"
        )
        self.thread = QThread(self)
        self.worker = AnalysisWorker(paths)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.completed.connect(self.analysis_completed)
        self.worker.failed.connect(self.analysis_failed)
        self.worker.completed.connect(self.thread.quit)
        self.worker.failed.connect(self.thread.quit)
        self.thread.finished.connect(self.worker.deleteLater)
        self.thread.finished.connect(self.thread.deleteLater)
        self.thread.start()

    def analysis_completed(self, result: AnalysisResult) -> None:
        self.result = result
        self.findings = result.findings
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(self.findings))
        for row, finding in enumerate(self.findings):
            values = [
                finding.severity,
                finding.category,
                finding.document,
                finding.location,
                finding.message,
                f"{finding.confidence:.0%}",
            ]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setData(Qt.UserRole, finding)
                self.table.setItem(row, column, item)
        self.table.setSortingEnabled(True)
        self.category_filter.blockSignals(True)
        self.category_filter.clear()
        self.category_filter.addItem("All categories")
        self.category_filter.addItems(sorted({finding.category for finding in self.findings}))
        self.category_filter.blockSignals(False)
        self.apply_filters()
        self.render_preview()
        preview_path = Path(self.preview_cache.name) / "legal-review.html"
        write_html(result, preview_path)
        self.web_preview.load(QUrl.fromLocalFile(str(preview_path)))
        self.progress.setRange(0, 1)
        self.progress.setValue(1)
        self.analyse_button.setEnabled(True)
        self.export_button.setEnabled(True)
        summary = result.summary()
        self.detail.setPlainText(
            f"Analysis complete: {summary['findings']} findings across {summary['documents']} documents."
        )

    def analysis_failed(self, trace: str) -> None:
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.analyse_button.setEnabled(True)
        self.detail.setPlainText(trace)
        self.web_preview.setHtml(
            "<html><body style='font-family:Segoe UI;background:#0f172a;color:#f97066;padding:30px'>"
            f"<h2>Analysis failed</h2><pre>{html.escape(trace)}</pre></body></html>"
        )
        QMessageBox.critical(self, "Analysis failed", trace.splitlines()[-1] if trace else "Unknown error")

    def show_selected(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return
        finding = self.table.item(rows[0].row(), 0).data(Qt.UserRole)
        detail = [
            finding.message,
            "",
            f"Rule: {finding.rule_id}",
            f"Severity: {finding.severity}",
            f"Confidence: {finding.confidence:.0%}",
            f"Document: {finding.document}",
            f"Location: {finding.location}",
            "",
            "Source evidence:",
            finding.source_excerpt,
        ]
        if finding.target_excerpt:
            detail += ["", "Compared with:", finding.target_excerpt]
        if finding.suggestion:
            detail += ["", "Suggestion:", finding.suggestion]
        self.detail.setPlainText("\n".join(detail))
        match = BLOCK_RE.search(finding.location)
        if match:
            document_index = next(
                (index for index, document in enumerate(self.result.documents) if document.name == finding.document),
                0,
            )
            self.preview.scrollToAnchor(f"d{document_index}-b{match.group(1)}")

    def apply_filters(self) -> None:
        query = self.search.text().casefold().strip()
        severity = self.severity_filter.currentText()
        category = self.category_filter.currentText()
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is None:
                continue
            finding = item.data(Qt.UserRole)
            searchable = " ".join((
                finding.document,
                finding.category,
                finding.message,
                finding.location,
                finding.source_excerpt,
            )).casefold()
            visible = (
                (not query or query in searchable)
                and (severity == "All severities" or finding.severity == severity)
                and (category == "All categories" or finding.category == category)
            )
            self.table.setRowHidden(row, not visible)

    def export_reports(self) -> None:
        if self.result is None:
            return
        directory = QFileDialog.getExistingDirectory(self, "Choose report folder")
        if not directory:
            return
        html_path, json_path, reviewed_paths = write_report_bundle(self.result, directory)
        message = QMessageBox(self)
        message.setWindowTitle("Reports exported")
        message.setText(
            f"Created rendered review:\n{html_path}\n\n"
            f"Machine-readable results:\n{json_path}\n\n"
            f"Highlighted Word copies: {len(reviewed_paths)}\n{Path(directory) / 'reviewed-documents'}"
        )
        open_button = message.addButton("Open HTML", QMessageBox.AcceptRole)
        message.addButton(QMessageBox.Close)
        message.exec()
        if message.clickedButton() is open_button:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(html_path)))

    def render_preview(self) -> None:
        if self.result is None:
            self.preview.clear()
            return
        priorities = {"info": 1, "warning": 2, "error": 3}
        severities: dict[tuple[str, int], str] = {}
        counts: dict[tuple[str, int], int] = {}
        for finding in self.result.findings:
            match = BLOCK_RE.search(finding.location)
            if not match:
                continue
            key = (finding.document, int(match.group(1)))
            counts[key] = counts.get(key, 0) + 1
            current = severities.get(key)
            if current is None or priorities.get(finding.severity, 0) > priorities.get(current, 0):
                severities[key] = finding.severity
        colours = {"error": "#fee4e2", "warning": "#fef0c7", "info": "#dbeafe"}
        sections = []
        for document_index, document in enumerate(self.result.documents):
            blocks = []
            for block in document.blocks:
                if block.location.part != "document":
                    continue
                key = (document.name, block.location.block_index)
                colour = colours.get(severities.get(key, ""), "transparent")
                heading = block.style.casefold().startswith("heading")
                weight = "font-weight:700;font-size:15px;margin-top:16px;" if heading else ""
                marker = f"<b>[{counts[key]}]</b> " if key in counts else ""
                blocks.append(
                    f"<p><a name='d{document_index}-b{block.location.block_index}'></a>"
                    f"<span style='background:{colour};{weight}'>{marker}{html.escape(block.text)}</span></p>"
                )
            sections.append(
                f"<h2>{html.escape(document.role)}: {html.escape(document.name)}</h2>{''.join(blocks)}"
            )
        self.preview.setHtml(
            "<html><head><meta name='color-scheme' content='dark'></head>"
            "<body style='font-family:Arial;font-size:12px;line-height:1.45;"
            "background:#0f172a;color:#f2f4f7;padding:20px'>"
            "<div style='background:white;color:#202632;border:1px solid #d8dde6;padding:24px;"
            "box-shadow:0 2px 8px #0008'>"
            "<p><b>Highlight legend:</b> "
            "<span style='background:#fee4e2'>error</span> "
            "<span style='background:#fef0c7'>warning</span> "
            "<span style='background:#dbeafe'>information</span></p>"
            + "".join(sections)
            + "</div></body></html>"
        )


def run() -> int:
    application = QApplication.instance() or QApplication([])
    window = MainWindow()
    window.show()
    return application.exec()
