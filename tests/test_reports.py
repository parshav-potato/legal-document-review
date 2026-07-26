import json

from legal_review.analysis import ReviewEngine
from legal_review.reports import write_report_bundle


def test_report_bundle_contains_matching_findings(sample_docx, tmp_path):
    result = ReviewEngine().analyse_paths([sample_docx])
    html_path, json_path, reviewed_paths = write_report_bundle(result, tmp_path / "reports")

    payload = json.loads(json_path.read_text(encoding="utf-8"))
    html = html_path.read_text(encoding="utf-8")
    assert payload["schema_version"] == "1.0"
    assert len(payload["findings"]) == len(result.findings)
    assert "Legal Document Review" in html
    assert "Article 9" in html
    assert "document-preview" in html
    assert "grid-template-rows:auto minmax(0,1fr)" in html
    assert "overflow-y:scroll!important" in html
    assert "flex:0 0 auto;display:block" in html
    assert "findingsPane.addEventListener('wheel'" in html
    assert "scrollPaneToElement" in html
    assert "issue-marker" in html
    assert "selectFindingById" in html
    assert "Download review decisions" in html
    assert "localStorage.getItem" in html
    assert '<meta name="color-scheme" content="dark">' in html
    assert "background:#fff!important;color:var(--paper-ink)!important" in html
    assert "--bg:#0f172a" in html
    assert "grid-template-columns:minmax(0,1fr) clamp(340px,38vw,430px)" in html
    assert "height:auto;display:block" not in html
    assert len(reviewed_paths) == 1
