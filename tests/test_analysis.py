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
