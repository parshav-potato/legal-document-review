from __future__ import annotations

import re
import shutil
import tempfile
import zipfile
from collections import defaultdict
from pathlib import Path

from lxml import etree

from .models import AnalysisResult, Document, Finding

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
NS = {"w": W}
BLOCK_RE = re.compile(r"\bblock\s+(\d+)\b")
HIGHLIGHT_BY_SEVERITY = {
    "error": "red",
    "warning": "yellow",
    "info": "cyan",
}


def _visible_text(element: etree._Element, *, skip_textboxes: bool = False) -> str:
    parts: list[str] = []

    def visit(node: etree._Element) -> None:
        local = etree.QName(node).localname
        if local == "del":
            return
        if skip_textboxes and local == "txbxContent":
            return
        if local in {"t", "delText"} and node.text:
            parts.append(node.text)
        elif local == "tab":
            parts.append("\t")
        elif local in {"br", "cr"}:
            parts.append("\n")
        for child in node:
            visit(child)

    visit(element)
    return "".join(parts).strip()


def _main_document_blocks(root: etree._Element):
    body = root.find("w:body", NS)
    if body is None:
        return
    index = 0
    for child in body:
        local = etree.QName(child).localname
        if local == "p":
            if _visible_text(child, skip_textboxes=True):
                index += 1
                yield index, child, True
            for textbox in child.findall(".//w:txbxContent", NS):
                for paragraph in textbox.findall(".//w:p", NS):
                    if _visible_text(paragraph):
                        index += 1
                        yield index, paragraph, False
        elif local == "tbl":
            for row in child.findall("w:tr", NS):
                for cell in row.findall("w:tc", NS):
                    for paragraph in cell.findall(".//w:p", NS):
                        if _visible_text(paragraph, skip_textboxes=True):
                            index += 1
                            yield index, paragraph, True


def _highlight_paragraph(paragraph: etree._Element, colour: str, *, skip_textboxes: bool) -> None:
    for run in paragraph.findall(".//w:r", NS):
        if skip_textboxes and any(etree.QName(parent).localname == "txbxContent" for parent in run.iterancestors()):
            continue
        if any(etree.QName(parent).localname == "del" for parent in run.iterancestors()):
            continue
        if not _visible_text(run):
            continue
        properties = run.find("w:rPr", NS)
        if properties is None:
            properties = etree.Element(f"{{{W}}}rPr")
            run.insert(0, properties)
        highlight = properties.find("w:highlight", NS)
        if highlight is None:
            highlight = etree.SubElement(properties, f"{{{W}}}highlight")
        highlight.set(f"{{{W}}}val", colour)


def _block_severities(document: Document, findings: list[Finding]) -> dict[int, str]:
    priorities = {"info": 1, "warning": 2, "error": 3}
    output: dict[int, str] = {}
    for finding in findings:
        if finding.document != document.name:
            continue
        match = BLOCK_RE.search(finding.location)
        if not match:
            continue
        block_index = int(match.group(1))
        block = next((item for item in document.blocks if item.location.block_index == block_index), None)
        if block is None or block.location.part != "document":
            continue
        current = output.get(block_index)
        if current is None or priorities.get(finding.severity, 0) > priorities.get(current, 0):
            output[block_index] = finding.severity
    return output


def write_reviewed_docx(document: Document, findings: list[Finding], path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    severities = _block_severities(document, findings)
    with zipfile.ZipFile(document.path, "r") as source:
        xml = source.read("word/document.xml")
        root = etree.fromstring(xml)
        for block_index, paragraph, skip_textboxes in _main_document_blocks(root):
            severity = severities.get(block_index)
            if severity:
                _highlight_paragraph(
                    paragraph,
                    HIGHLIGHT_BY_SEVERITY.get(severity, "yellow"),
                    skip_textboxes=skip_textboxes,
                )
        updated = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
        with tempfile.NamedTemporaryFile(delete=False, suffix=".docx", dir=target.parent) as temp:
            temp_path = Path(temp.name)
        try:
            with zipfile.ZipFile(temp_path, "w") as output:
                for item in source.infolist():
                    output.writestr(item, updated if item.filename == "word/document.xml" else source.read(item.filename))
            shutil.move(str(temp_path), target)
        finally:
            temp_path.unlink(missing_ok=True)
    return target


def write_reviewed_documents(result: AnalysisResult, directory: str | Path) -> list[Path]:
    output = Path(directory) / "reviewed-documents"
    output.mkdir(parents=True, exist_ok=True)
    names: defaultdict[str, int] = defaultdict(int)
    paths: list[Path] = []
    for document in result.documents:
        safe_name = f"Reviewed - {document.path.name}"
        names[safe_name] += 1
        if names[safe_name] > 1:
            safe_name = f"{Path(safe_name).stem} ({names[safe_name]}){Path(safe_name).suffix}"
        paths.append(write_reviewed_docx(document, result.findings, output / safe_name))
    return paths
