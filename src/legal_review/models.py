from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


@dataclass(slots=True)
class Location:
    part: str
    block_index: int
    kind: str = "paragraph"
    section: str = ""
    clause: str = ""
    table_row: int | None = None
    table_col: int | None = None

    def label(self) -> str:
        pieces = [self.part]
        if self.section:
            pieces.append(self.section)
        if self.clause:
            pieces.append(f"clause {self.clause}")
        if self.table_row is not None:
            pieces.append(f"table r{self.table_row + 1}c{(self.table_col or 0) + 1}")
        pieces.append(f"block {self.block_index}")
        return " / ".join(pieces)


@dataclass(slots=True)
class ContentBlock:
    id: str
    text: str
    style: str
    location: Location
    numbering: str = ""
    field_codes: list[str] = field(default_factory=list)
    bookmarks: list[str] = field(default_factory=list)


@dataclass(slots=True)
class Clause:
    id: str
    label: str
    title: str
    block_ids: list[str]
    location: Location
    section: str = ""


@dataclass(slots=True)
class Definition:
    term: str
    text: str
    block_id: str
    location: Location


@dataclass(slots=True)
class Reference:
    raw: str
    ref_type: str
    identifier: str
    block_id: str
    location: Location
    expected_title: str = ""
    expected_section: str = ""
    target_clause_id: str = ""
    resolution: str = "unresolved"


@dataclass(slots=True)
class Document:
    path: Path
    name: str
    role: str
    sha256: str
    blocks: list[ContentBlock]
    clauses: list[Clause]
    references: list[Reference]
    definitions: list[Definition]
    metadata: dict[str, Any] = field(default_factory=dict)

    def block_by_id(self, block_id: str) -> ContentBlock | None:
        return next((block for block in self.blocks if block.id == block_id), None)


@dataclass(slots=True)
class Finding:
    rule_id: str
    category: str
    severity: str
    confidence: float
    message: str
    document: str
    location: str
    source_excerpt: str
    target_excerpt: str = ""
    suggestion: str = ""
    related_document: str = ""
    status: str = "open"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class AnalysisResult:
    documents: list[Document]
    findings: list[Finding]
    generated_at: str
    version: str = "1.0"

    def summary(self) -> dict[str, Any]:
        by_severity: dict[str, int] = {}
        by_category: dict[str, int] = {}
        for finding in self.findings:
            by_severity[finding.severity] = by_severity.get(finding.severity, 0) + 1
            by_category[finding.category] = by_category.get(finding.category, 0) + 1
        return {
            "documents": len(self.documents),
            "findings": len(self.findings),
            "by_severity": by_severity,
            "by_category": by_category,
        }


@dataclass(slots=True)
class MappingConcept:
    id: str
    label: str
    text: str
    actor: str = ""
    modality: str = ""
    negated: bool = False


@dataclass(slots=True)
class MappingMatch:
    block_ids: list[str]
    location: str
    clause: str
    excerpt: str
    score: float
    matched_terms: list[str] = field(default_factory=list)
    missing_terms: list[str] = field(default_factory=list)
    actor: str = ""
    modality: str = ""
    differences: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class ConceptMapping:
    concept: MappingConcept
    status: str
    confidence: float
    matches: list[MappingMatch] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "concept": asdict(self.concept),
            "status": self.status,
            "confidence": self.confidence,
            "matches": [match.to_dict() for match in self.matches],
        }


@dataclass(slots=True)
class MappingResult:
    document: Document
    source_text: str
    mappings: list[ConceptMapping]
    generated_at: str
    version: str = "1.0"

    def summary(self) -> dict[str, Any]:
        by_status = {"mapped": 0, "partial": 0, "not-mapped": 0}
        for mapping in self.mappings:
            by_status[mapping.status] = by_status.get(mapping.status, 0) + 1
        covered = by_status.get("mapped", 0) + by_status.get("partial", 0)
        total = len(self.mappings)
        return {
            "concepts": total,
            "covered": covered,
            "coverage": round(covered / total, 4) if total else 0.0,
            "by_status": by_status,
        }
