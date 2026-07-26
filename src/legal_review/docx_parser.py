from __future__ import annotations

import hashlib
import re
import zipfile
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree as ET

from .models import Clause, ContentBlock, Definition, Document, Location, Reference

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS = {"w": W, "r": R}
W_TAG = f"{{{W}}}"

REFERENCE_RE = re.compile(
    r"\b(?P<type>Clause|Article|Section|Schedule|Annexure|Annex|Appendix|Paragraph)"
    r"\s+(?P<id>(?:[A-Z]{1,4}|\d+(?:\.\d+)*(?:\([a-z0-9ivxlcdm]+\))*))",
    re.IGNORECASE,
)
TITLE_RE = re.compile(r"\btitled\s+[\u201c\u201d\"'](?P<title>[^\u201c\u201d\"']+)", re.IGNORECASE)
SECTION_RE = re.compile(r"\bunder\s+[\u201c\u201d\"']?(?P<section>SECTION\s+[IVXLCDM]+[^,\.;]*)", re.IGNORECASE)
MANUAL_NUMBER_RE = re.compile(r"^\s*(?P<num>\d+(?:\.\d+)+)\s+")
SECTION_HEADING_RE = re.compile(r"^\s*SECTION\s+([IVXLCDM]+|\d+)\s*[:\-]\s*(.+)$", re.IGNORECASE)
SCHEDULE_HEADING_RE = re.compile(r"^\s*(SCHEDULE|ANNEXURE|ANNEX|APPENDIX)\s+([A-Z0-9]+)\b(.*)$", re.IGNORECASE)


def _attr(element: ET.Element | None, name: str, namespace: str = W) -> str:
    return element.get(f"{{{namespace}}}{name}", "") if element is not None else ""


def _tag(name: str) -> str:
    return f"{W_TAG}{name}"


def _visible_text(element: ET.Element, *, skip_textboxes: bool = False) -> str:
    parts: list[str] = []

    def visit(node: ET.Element) -> None:
        local = node.tag.rsplit("}", 1)[-1]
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


def _roman(value: int) -> str:
    pairs = (
        (1000, "M"), (900, "CM"), (500, "D"), (400, "CD"), (100, "C"),
        (90, "XC"), (50, "L"), (40, "XL"), (10, "X"), (9, "IX"),
        (5, "V"), (4, "IV"), (1, "I"),
    )
    output = []
    for number, token in pairs:
        while value >= number:
            output.append(token)
            value -= number
    return "".join(output)


def _letters(value: int) -> str:
    output = []
    while value:
        value, remainder = divmod(value - 1, 26)
        output.append(chr(65 + remainder))
    return "".join(reversed(output))


@dataclass(slots=True)
class NumberLevel:
    start: int = 1
    fmt: str = "decimal"
    text: str = "%1"


@dataclass(slots=True)
class NumberingResolver:
    levels: dict[tuple[str, int], NumberLevel]
    style_numbers: dict[str, tuple[str, int]]
    counters: dict[str, list[int]] = field(default_factory=lambda: defaultdict(lambda: [0] * 9))

    @classmethod
    def from_package(cls, package: zipfile.ZipFile) -> "NumberingResolver":
        style_numbers: dict[str, tuple[str, int]] = {}
        if "word/styles.xml" in package.namelist():
            styles = ET.fromstring(package.read("word/styles.xml"))
            for style in styles.findall("w:style", NS):
                style_id = _attr(style, "styleId")
                num_pr = style.find("w:pPr/w:numPr", NS)
                if num_pr is None:
                    continue
                num_id = _attr(num_pr.find("w:numId", NS), "val")
                level = int(_attr(num_pr.find("w:ilvl", NS), "val") or 0)
                if num_id and num_id != "0":
                    style_numbers[style_id] = (num_id, level)

        levels: dict[tuple[str, int], NumberLevel] = {}
        if "word/numbering.xml" not in package.namelist():
            return cls(levels, style_numbers)
        root = ET.fromstring(package.read("word/numbering.xml"))
        abstracts: dict[str, dict[int, NumberLevel]] = {}
        for abstract in root.findall("w:abstractNum", NS):
            abstract_id = _attr(abstract, "abstractNumId")
            abstract_levels: dict[int, NumberLevel] = {}
            for level in abstract.findall("w:lvl", NS):
                index = int(_attr(level, "ilvl") or 0)
                abstract_levels[index] = NumberLevel(
                    start=int(_attr(level.find("w:start", NS), "val") or 1),
                    fmt=_attr(level.find("w:numFmt", NS), "val") or "decimal",
                    text=_attr(level.find("w:lvlText", NS), "val") or f"%{index + 1}",
                )
            abstracts[abstract_id] = abstract_levels
        for number in root.findall("w:num", NS):
            num_id = _attr(number, "numId")
            abstract_id = _attr(number.find("w:abstractNumId", NS), "val")
            for level_index, definition in abstracts.get(abstract_id, {}).items():
                levels[(num_id, level_index)] = NumberLevel(definition.start, definition.fmt, definition.text)
            for override in number.findall("w:lvlOverride", NS):
                level_index = int(_attr(override, "ilvl") or 0)
                start_override = override.find("w:startOverride", NS)
                if start_override is not None:
                    current = levels.get((num_id, level_index), NumberLevel())
                    levels[(num_id, level_index)] = NumberLevel(
                        int(_attr(start_override, "val") or current.start),
                        current.fmt,
                        current.text,
                    )
        return cls(levels, style_numbers)

    def paragraph_number(self, paragraph: ET.Element, style: str) -> str:
        num_pr = paragraph.find("w:pPr/w:numPr", NS)
        pair: tuple[str, int] | None = None
        if num_pr is not None:
            num_id = _attr(num_pr.find("w:numId", NS), "val")
            level = int(_attr(num_pr.find("w:ilvl", NS), "val") or 0)
            if num_id and num_id != "0":
                pair = (num_id, level)
        if pair is None:
            pair = self.style_numbers.get(style)
        if pair is None:
            return ""
        num_id, level = pair
        definition = self.levels.get((num_id, level), NumberLevel(text=f"%{level + 1}"))
        counters = self.counters[num_id]
        if counters[level] == 0:
            counters[level] = definition.start
        else:
            counters[level] += 1
        for deeper in range(level + 1, len(counters)):
            counters[deeper] = 0
        for parent in range(level):
            if counters[parent] == 0:
                counters[parent] = self.levels.get((num_id, parent), NumberLevel()).start
        rendered = definition.text
        for index in range(9):
            rendered = rendered.replace(f"%{index + 1}", self._format(counters[index], self.levels.get((num_id, index), NumberLevel()).fmt))
        self._synchronise_hierarchical_lists(num_id, level, style)
        return rendered.strip()

    def _synchronise_hierarchical_lists(self, source_num_id: str, level: int, style: str) -> None:
        if level == 0 and not style.casefold().startswith("heading"):
            return
        source_definition = self.levels.get((source_num_id, level))
        if source_definition is None or source_definition.fmt != "decimal":
            return
        expected = "".join(f"%{index + 1}" for index in range(level + 1))
        actual = re.sub(r"[^%0-9]", "", source_definition.text)
        if actual != expected:
            return
        source_counters = self.counters[source_num_id]
        num_ids = {num_id for num_id, _ in self.levels}
        for num_id in num_ids:
            definition = self.levels.get((num_id, level))
            if definition is None or definition.fmt != "decimal":
                continue
            candidate = re.sub(r"[^%0-9]", "", definition.text)
            if candidate != expected:
                continue
            counters = self.counters[num_id]
            counters[: level + 1] = source_counters[: level + 1]
            for deeper in range(level + 1, len(counters)):
                counters[deeper] = 0

    @staticmethod
    def _format(value: int, fmt: str) -> str:
        if value <= 0:
            return ""
        if fmt == "lowerLetter":
            return _letters(value).lower()
        if fmt == "upperLetter":
            return _letters(value)
        if fmt == "lowerRoman":
            return _roman(value).lower()
        if fmt == "upperRoman":
            return _roman(value)
        if fmt == "bullet":
            return ""
        return str(value)


class DocxParser:
    def parse(self, path: str | Path) -> Document:
        source = Path(path)
        if source.suffix.lower() != ".docx":
            raise ValueError(f"Unsupported file type: {source.suffix or '(none)'}")
        with zipfile.ZipFile(source) as package:
            if "word/document.xml" not in package.namelist():
                raise ValueError(f"{source.name} is not a valid Word document")
            resolver = NumberingResolver.from_package(package)
            blocks: list[ContentBlock] = []
            metadata = {
                "comments": 0,
                "tracked_insertions": 0,
                "tracked_deletions": 0,
                "fields": 0,
                "bookmarks": 0,
                "placeholders": 0,
                "dirty_fields": 0,
            }
            main_root = ET.fromstring(package.read("word/document.xml"))
            metadata["tracked_insertions"] = len(main_root.findall(".//w:ins", NS))
            metadata["tracked_deletions"] = len(main_root.findall(".//w:del", NS))
            metadata["dirty_fields"] = len(main_root.findall(".//*[@w:dirty='true']", NS))
            self._extract_container(main_root.find("w:body", NS), "document", blocks, resolver)
            self._extract_auxiliary_parts(package, blocks, resolver)
            comments = self._extract_comments(package, blocks, resolver)
            metadata["comments"] = comments
            metadata["fields"] = sum(len(block.field_codes) for block in blocks)
            metadata["bookmarks"] = sum(len(block.bookmarks) for block in blocks)
            metadata["placeholders"] = sum(
                bool(re.search(r"\[\s*[\u25cf\u2022]\s*\]|\bTBD\b|\bTBC\b|_{3,}|\.{5,}", block.text, re.IGNORECASE))
                for block in blocks
            )
        self._assign_structure(blocks)
        clauses = self._build_clauses(blocks)
        references = self._extract_references(blocks)
        definitions = self._extract_definitions(blocks)
        return Document(
            path=source,
            name=source.name,
            role=self._detect_role(source.name, blocks),
            sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
            blocks=blocks,
            clauses=clauses,
            references=references,
            definitions=definitions,
            metadata=metadata,
        )

    def _extract_auxiliary_parts(
        self, package: zipfile.ZipFile, blocks: list[ContentBlock], resolver: NumberingResolver
    ) -> None:
        names = package.namelist()
        selected = [
            name for name in names
            if re.fullmatch(r"word/(?:header|footer)\d+\.xml", name)
        ]
        selected += [name for name in ("word/footnotes.xml", "word/endnotes.xml") if name in names]
        for name in sorted(selected):
            root = ET.fromstring(package.read(name))
            self._extract_container(root, name.removeprefix("word/").removesuffix(".xml"), blocks, resolver)

    def _extract_comments(
        self, package: zipfile.ZipFile, blocks: list[ContentBlock], resolver: NumberingResolver
    ) -> int:
        if "word/comments.xml" not in package.namelist():
            return 0
        root = ET.fromstring(package.read("word/comments.xml"))
        comments = root.findall("w:comment", NS)
        for comment in comments:
            comment_id = _attr(comment, "id")
            self._extract_container(comment, f"comment:{comment_id}", blocks, resolver)
        return len(comments)

    def _extract_container(
        self,
        container: ET.Element | None,
        part: str,
        blocks: list[ContentBlock],
        resolver: NumberingResolver,
    ) -> None:
        if container is None:
            return
        for child in container:
            local = child.tag.rsplit("}", 1)[-1]
            if local == "p":
                self._append_paragraph(child, part, blocks, resolver, kind="paragraph")
                for textbox in child.findall(".//w:txbxContent", NS):
                    for paragraph in textbox.findall(".//w:p", NS):
                        self._append_paragraph(paragraph, part, blocks, resolver, kind="textbox")
            elif local == "tbl":
                for row_index, row in enumerate(child.findall("w:tr", NS)):
                    for col_index, cell in enumerate(row.findall("w:tc", NS)):
                        for paragraph in cell.findall(".//w:p", NS):
                            self._append_paragraph(
                                paragraph,
                                part,
                                blocks,
                                resolver,
                                kind="table-cell",
                                table_row=row_index,
                                table_col=col_index,
                            )
            elif local in {"footnote", "endnote", "comment", "sdt", "sdtContent"}:
                self._extract_container(child, part, blocks, resolver)

    def _append_paragraph(
        self,
        paragraph: ET.Element,
        part: str,
        blocks: list[ContentBlock],
        resolver: NumberingResolver,
        *,
        kind: str,
        table_row: int | None = None,
        table_col: int | None = None,
    ) -> None:
        text = _visible_text(paragraph, skip_textboxes=kind != "textbox")
        if not text:
            return
        style = _attr(paragraph.find("w:pPr/w:pStyle", NS), "val")
        numbering = resolver.paragraph_number(paragraph, style)
        fields = [
            (field.text or "").strip()
            for field in paragraph.findall(".//w:instrText", NS)
            if (field.text or "").strip()
        ]
        fields += [
            _attr(field, "instr")
            for field in paragraph.findall(".//w:fldSimple", NS)
            if _attr(field, "instr")
        ]
        bookmarks = [
            _attr(bookmark, "name")
            for bookmark in paragraph.findall(".//w:bookmarkStart", NS)
            if _attr(bookmark, "name")
        ]
        index = len(blocks) + 1
        blocks.append(
            ContentBlock(
                id=f"b{index}",
                text=text,
                style=style,
                numbering=numbering,
                field_codes=fields,
                bookmarks=bookmarks,
                location=Location(
                    part=part,
                    block_index=index,
                    kind=kind,
                    table_row=table_row,
                    table_col=table_col,
                ),
            )
        )

    @staticmethod
    def _assign_structure(blocks: list[ContentBlock]) -> None:
        current_section = ""
        current_clause = ""
        for block in blocks:
            if block.location.part != "document":
                continue
            is_toc = block.style.casefold().startswith("toc")
            section_match = SECTION_HEADING_RE.match(block.text)
            schedule_match = SCHEDULE_HEADING_RE.match(block.text)
            if section_match and not is_toc:
                current_section = f"SECTION {section_match.group(1).upper()}: {section_match.group(2).strip()}"
                current_clause = ""
            elif schedule_match and not is_toc:
                current_section = f"{schedule_match.group(1).upper()} {schedule_match.group(2).upper()}{schedule_match.group(3)}".strip()
                current_clause = ""
            number = block.numbering.strip().strip(".()")
            manual = MANUAL_NUMBER_RE.match(block.text)
            if manual:
                number = manual.group("num")
            if number and re.fullmatch(r"\d+(?:\.\d+)*", number):
                current_clause = number
            block.location.section = current_section
            block.location.clause = current_clause

    @staticmethod
    def _build_clauses(blocks: list[ContentBlock]) -> list[Clause]:
        grouped: dict[tuple[str, str], list[ContentBlock]] = defaultdict(list)
        heading_by_key: dict[tuple[str, str], ContentBlock] = {}
        standalone: list[Clause] = []
        for block in blocks:
            if block.location.part != "document":
                continue
            is_toc = block.style.casefold().startswith("toc")
            section_match = SECTION_HEADING_RE.match(block.text)
            schedule_match = SCHEDULE_HEADING_RE.match(block.text)
            if section_match and not is_toc:
                identifier = section_match.group(1).upper()
                standalone.append(Clause(identifier, "Section", section_match.group(2).strip(), [block.id], block.location, block.location.section))
            elif schedule_match and not is_toc:
                identifier = schedule_match.group(2).upper()
                standalone.append(Clause(identifier, schedule_match.group(1).title(), schedule_match.group(3).strip(" :-"), [block.id], block.location, block.location.section))
            if block.location.clause:
                key = (block.location.section, block.location.clause)
                grouped[key].append(block)
                if key not in heading_by_key and (
                    block.style.lower().startswith("heading") or block.numbering or MANUAL_NUMBER_RE.match(block.text)
                ):
                    heading_by_key[key] = block
        clauses = list(standalone)
        for (section, identifier), clause_blocks in grouped.items():
            heading = heading_by_key.get((section, identifier), clause_blocks[0])
            title = heading.text
            if heading.numbering and title.startswith(heading.numbering):
                title = title[len(heading.numbering):].strip(" .:-")
            manual = MANUAL_NUMBER_RE.match(title)
            if manual:
                title = title[manual.end():].strip(" .:-")
            clauses.append(Clause(identifier, "Clause", title[:240], [block.id for block in clause_blocks], heading.location, section))
        return clauses

    @staticmethod
    def _extract_references(blocks: list[ContentBlock]) -> list[Reference]:
        references: list[Reference] = []
        for block in blocks:
            if block.style.casefold().startswith("toc"):
                continue
            for match in REFERENCE_RE.finditer(block.text):
                ref_type = match.group("type").title()
                identifier = match.group("id").strip().strip(".")
                if ref_type in {"Clause", "Article", "Paragraph"} and not identifier[0].isdigit():
                    continue
                if ref_type == "Section" and not (
                    identifier[0].isdigit() or re.fullmatch(r"[IVXLCDM]+", identifier, re.IGNORECASE)
                ):
                    continue
                if ref_type in {"Schedule", "Annexure", "Annex", "Appendix"} and not (
                    identifier[0].isdigit()
                    or len(identifier) == 1
                    or re.fullmatch(r"[IVXLCDM]+", identifier, re.IGNORECASE)
                ):
                    continue
                tail = block.text[match.end():match.end() + 180]
                external_tail = block.text[match.end():match.end() + 100]
                if re.search(
                    r"\bof\s+(?:the\s+)?(?:[A-Z][A-Za-z&(),.' -]{0,70}\s+)?"
                    r"(?:Act|Rules|Regulations|Code|Constitution|Circular)\b",
                    external_tail,
                ):
                    continue
                if re.search(r"\bof\s+the\s+[A-Z]{2,12}\b", external_tail):
                    continue
                title_match = TITLE_RE.search(tail)
                section_match = SECTION_RE.search(tail)
                references.append(
                    Reference(
                        raw=match.group(0),
                        ref_type=ref_type,
                        identifier=identifier,
                        block_id=block.id,
                        location=block.location,
                        expected_title=title_match.group("title").strip() if title_match else "",
                        expected_section=section_match.group("section").strip(" \u201d\"'") if section_match else "",
                    )
                )
        return references

    @staticmethod
    def _extract_definitions(blocks: list[ContentBlock]) -> list[Definition]:
        definitions: list[Definition] = []
        same_block = re.compile(
            r"^[\u201c\"](?P<term>[^\u201d\"]{2,100})[\u201d\"]\s+"
            r"(?P<definition>(?:means|shall mean|has the meaning).+)",
            re.IGNORECASE,
        )
        for index, block in enumerate(blocks):
            match = same_block.match(block.text.strip())
            if match:
                definitions.append(Definition(match.group("term").strip(), match.group("definition").strip(), block.id, block.location))
                continue
            if index + 1 >= len(blocks):
                continue
            following = blocks[index + 1]
            if (
                block.location.part == following.location.part
                and len(block.text) <= 120
                and re.match(r"^(?:means|shall mean|has the meaning|with respect to)", following.text, re.IGNORECASE)
                and ("hanging" in following.style.lower() or block.location.kind == "table-cell")
            ):
                definitions.append(Definition(block.text.strip(" \u201c\u201d\""), following.text, block.id, block.location))
        return definitions

    @staticmethod
    def _detect_role(name: str, blocks: list[ContentBlock]) -> str:
        upper = name.upper()
        if "PPM" in upper or "PRIVATE PLACEMENT MEMORANDUM" in upper:
            return "PPM"
        if "IMA" in upper or "INVESTMENT MANAGEMENT AGREEMENT" in upper:
            return "IMA"
        if re.search(r"\bTD\b", upper) or "TRUST DEED" in upper or "INDENTURE" in " ".join(block.text[:200] for block in blocks[:30]).upper():
            return "Trust Deed"
        return "Other"
