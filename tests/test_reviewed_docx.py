import zipfile

from lxml import etree

from legal_review.analysis import ReviewEngine
from legal_review.reviewed_docx import write_reviewed_documents


def test_reviewed_copy_highlights_problem_blocks(sample_docx, tmp_path):
    result = ReviewEngine().analyse_paths([sample_docx])
    paths = write_reviewed_documents(result, tmp_path)

    assert paths[0] != sample_docx
    with zipfile.ZipFile(paths[0]) as package:
        root = etree.fromstring(package.read("word/document.xml"))
    highlights = root.findall(
        ".//w:highlight",
        {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"},
    )
    colours = {
        item.get("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}val")
        for item in highlights
    }
    assert "red" in colours or "yellow" in colours
