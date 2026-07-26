import zipfile

from legal_review.analysis import ReviewEngine


def test_analysis_distinguishes_valid_and_missing_references(sample_docx):
    result = ReviewEngine().analyse_paths([sample_docx])
    missing_messages = [
        finding.message
        for finding in result.findings
        if finding.rule_id == "reference.missing"
    ]

    assert any("Article 9" in message for message in missing_messages)
    assert not any("Article 2.1.1" in message for message in missing_messages)
    assert any(finding.rule_id == "drafting.placeholder" for finding in result.findings)


def test_spell_and_grammar_checker_finds_high_confidence_issues(sample_docx, tmp_path):
    proofing_docx = tmp_path / "proofing.docx"
    with zipfile.ZipFile(sample_docx) as source, zipfile.ZipFile(proofing_docx, "w") as target:
        for item in source.infolist():
            payload = source.read(item.filename)
            if item.filename == "word/document.xml":
                payload = payload.replace(
                    b"The Trustee may appoint advisers under Article 2.1.1.",
                    b"The Trustee may appoint mispelled advisers including not limited to consultants.",
                )
            target.writestr(item, payload)

    result = ReviewEngine().analyse_paths([proofing_docx])
    spelling = [finding for finding in result.findings if finding.rule_id == "proofreading.spelling"]
    grammar = [finding for finding in result.findings if finding.rule_id == "proofreading.grammar"]

    assert any("'mispelled'" in finding.message for finding in spelling)
    assert any("misspelled" in finding.suggestion for finding in spelling)
    assert any("including not limited to" in finding.message for finding in grammar)
    assert all(finding.category == "Spelling & Grammar" for finding in spelling + grammar)
