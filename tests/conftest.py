from __future__ import annotations

import zipfile
from pathlib import Path

import pytest


W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def paragraph(text: str, *, style: str = "", num_id: str = "", level: int = 0) -> str:
    properties = []
    if style:
        properties.append(f'<w:pStyle w:val="{style}"/>')
    if num_id:
        properties.append(
            f'<w:numPr><w:ilvl w:val="{level}"/><w:numId w:val="{num_id}"/></w:numPr>'
        )
    ppr = f"<w:pPr>{''.join(properties)}</w:pPr>" if properties else ""
    return f"<w:p>{ppr}<w:r><w:t>{text}</w:t></w:r></w:p>"


@pytest.fixture
def sample_docx(tmp_path: Path) -> Path:
    document = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="{W}"><w:body>
{paragraph("Definitions", style="Heading1", num_id="4", level=0)}
{paragraph("Capital Commitment", style="DefinitionTerm")}
{paragraph("means the amount committed by a Contributor.", style="Hanging1")}
{paragraph("Trustee", style="Heading1", num_id="4", level=0)}
{paragraph("Powers of the Trustee:", num_id="2", level=1)}
{paragraph("Power to appoint advisers.", num_id="2", level=2)}
{paragraph("The Trustee may appoint advisers under Article 2.1.1.")}
{paragraph("The Trustee may act under Article 9.")}
{paragraph("Section 7 of the IBC applies externally.")}
{paragraph("A [\u25cf] placeholder remains.")}
</w:body></w:document>"""
    styles = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="{W}">
<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:pPr>
<w:numPr><w:ilvl w:val="0"/><w:numId w:val="4"/></w:numPr></w:pPr></w:style>
</w:styles>"""
    levels = "".join(
        f'<w:lvl w:ilvl="{index}"><w:start w:val="1"/><w:numFmt w:val="decimal"/>'
        f'<w:lvlText w:val="{".".join(f"%{part + 1}" for part in range(index + 1))}"/></w:lvl>'
        for index in range(3)
    )
    numbering = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:numbering xmlns:w="{W}">
<w:abstractNum w:abstractNumId="1">{levels}</w:abstractNum>
<w:num w:numId="2"><w:abstractNumId w:val="1"/></w:num>
<w:num w:numId="4"><w:abstractNumId w:val="1"/></w:num>
</w:numbering>"""
    target = tmp_path / "sample.docx"
    with zipfile.ZipFile(target, "w") as package:
        package.writestr("word/document.xml", document)
        package.writestr("word/styles.xml", styles)
        package.writestr("word/numbering.xml", numbering)
    return target
