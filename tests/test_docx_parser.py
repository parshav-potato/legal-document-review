from legal_review.docx_parser import DocxParser


def test_parser_resolves_cross_list_legal_numbering(sample_docx):
    document = DocxParser().parse(sample_docx)

    clause_ids = {clause.id for clause in document.clauses}
    assert {"1", "2", "2.1", "2.1.1"} <= clause_ids
    assert any(reference.identifier == "2.1.1" for reference in document.references)
    assert not any(reference.raw == "Section 7" for reference in document.references)


def test_parser_extracts_adjacent_glossary_definition(sample_docx):
    document = DocxParser().parse(sample_docx)

    definition = next(item for item in document.definitions if item.term == "Capital Commitment")
    assert definition.text == "means the amount committed by a Contributor."
    assert document.metadata["placeholders"] == 1
