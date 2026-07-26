from __future__ import annotations

import json

import legal_review.mapping as mapping_module
from legal_review.mapping import MappingEngine, SourceDocumentLoader, extract_concepts
from legal_review.mapping_reports import write_mapping_bundle


def test_extract_concepts_preserves_numbered_legal_items():
    concepts = extract_concepts(
        "(1) To appoint advisers and consultants.\n\n"
        "(2) The Investment Manager shall open and operate bank accounts."
    )

    assert [concept.id for concept in concepts] == ["c1", "c2"]
    assert concepts[0].label.startswith("1 ")
    assert concepts[1].actor == "investment manager"
    assert concepts[1].modality == "mandatory"


def test_mapping_finds_related_power_and_flags_actor_change(sample_docx):
    result = MappingEngine().map_path(
        sample_docx,
        "(1) The Investment Manager may appoint advisers.",
    )

    mapping = result.mappings[0]
    assert mapping.status in {"mapped", "partial"}
    assert mapping.matches
    assert mapping.matches[0].clause == "2.1.1"
    assert "appoint" in mapping.matches[0].matched_terms
    assert any("Trustee and Investment Manager" in item for item in mapping.matches[0].differences)


def test_mapping_report_contains_bidirectional_navigation(sample_docx, tmp_path):
    result = MappingEngine().map_path(
        sample_docx,
        "(1) The Investment Manager may appoint advisers.\n\n"
        "(2) The Investment Manager shall insure the property.",
    )
    html_path, json_path = write_mapping_bundle(result, tmp_path / "mapping")
    html = html_path.read_text(encoding="utf-8")
    payload = json.loads(json_path.read_text(encoding="utf-8"))

    assert payload["summary"]["concepts"] == 2
    assert "Legal Concept Mapping" in html
    assert "map-marker" in html
    assert "selectById" in html
    assert "overflow-y:scroll!important" in html
    assert "Not mapped" in html
    assert '<meta name="color-scheme" content="dark">' in html
    assert "background:#fff!important;color:var(--paper-ink)!important" in html


def test_pdf_loader_extracts_text_pages(monkeypatch, tmp_path):
    class FakePage:
        def extract_text(self):
            return "1. Power to borrow\nThe Trustee may borrow funds."

    class FakeReader:
        def __init__(self, _path):
            self.pages = [FakePage()]

    monkeypatch.setattr(mapping_module, "PdfReader", FakeReader)
    source = tmp_path / "source.pdf"
    source.write_bytes(b"%PDF-fake")

    document = SourceDocumentLoader().load(source)

    assert document.role == "PDF"
    assert document.metadata["pages"] == 1
    assert any("borrow" in block.text for block in document.blocks)
