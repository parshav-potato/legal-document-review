from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path

from spellchecker import SpellChecker

from .docx_parser import DocxParser
from .models import AnalysisResult, Clause, Document, Finding, Reference

STOP_WORDS = {
    "a", "an", "and", "any", "as", "at", "be", "by", "for", "from", "has", "have",
    "hereof", "in", "including", "is", "it", "may", "of", "on", "or", "shall", "such",
    "that", "the", "their", "this", "to", "under", "with", "without", "will",
    "agreement", "article", "clause", "document", "indenture", "memorandum", "paragraph",
    "provision", "section", "trust",
}
PLACEHOLDER_RE = re.compile(r"\[\s*[\u25cf\u2022]\s*\]|\bTBD\b|\bTBC\b|_{3,}|\.{5,}", re.IGNORECASE)
REPEATED_WORD_RE = re.compile(r"\b([A-Za-z]{3,})\s+\1\b", re.IGNORECASE)
TYPO_RULES = {
    "cluase": "clause",
    "cpital": "capital",
    "artical": "article",
    "referencing and capitalised terms finalisation": "reference and capitalised-term finalisation",
}
GRAMMAR_RULES = (
    (re.compile(r"\bincluding\s+not\s+limited\s+to\b", re.IGNORECASE), "including but not limited to"),
    (re.compile(r"\bwould\s+sought\b", re.IGNORECASE), "would be sought"),
    (re.compile(r"\bregulations\s+requires\b", re.IGNORECASE), "Regulations require"),
    (re.compile(r"\bin\s+accordance\s+to\b", re.IGNORECASE), "in accordance with"),
    (re.compile(r"\bcomprises?\s+of\b", re.IGNORECASE), "comprises"),
    (re.compile(r"\bagreement\s+hereof\b", re.IGNORECASE), "Agreement"),
    (re.compile(r"\bsubject\s+to\s+the\s+applicable\s+laws\b", re.IGNORECASE), "subject to Applicable Laws"),
    (re.compile(r"\bin\s+the\s+event\s+where\b", re.IGNORECASE), "in the event that"),
    (re.compile(r"\bshall\s+be\s+entitled\s+to\s+be\b", re.IGNORECASE), "shall be entitled to"),
    (re.compile(r"\bthe\s+same\s+shall\s+be\b", re.IGNORECASE), "it shall be"),
)
TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z'-]{2,}|\d+(?:\.\d+)*")
SPELLING_TOKEN_RE = re.compile(r"\b[A-Za-z][A-Za-z'-]{2,}\b")
NUMBER_RE = re.compile(r"(?:INR|Rs\.?|USD|\$)?\s*\d[\d,]*(?:\.\d+)?%?|\b(?:one|two|three|four|five|six|seven|eight|nine|ten|thirty|fifty)\b", re.IGNORECASE)
LEGAL_WORDS = {
    "adviser", "advisers", "advisory", "affiliate", "affiliates", "allotment", "annexure",
    "annexures", "appointee", "appointees", "arbitrator", "arbitration", "assign", "assigns",
    "authorisation", "authorisations", "authorise", "authorised", "beneficiary", "beneficiaries",
    "bona", "fide", "capitalisation", "capitalised", "capitalisation", "certificated", "circulars",
    "co-investment", "co-investments", "contributory", "contributor", "contributors", "custodian",
    "custodians", "dematerialised", "dematerialisation", "disbursal", "disbursement", "divestment",
    "divestments", "enforceability", "enforceable", "hereby", "herein", "hereinafter", "hereof",
    "hereto", "hereunder", "indemnified", "indemnify", "indemnity", "inter", "alia", "investee",
    "jurisdictional", "malfeasance", "memorandum", "mutatis", "mutandis", "non-binding",
    "notwithstanding", "pursuant", "reclassification", "reclassify", "reinstated", "remuneration",
    "severally", "subclass", "subclasses", "subsequent", "trustee", "trusteeship", "undertaking",
    "undertakings", "valuer", "valuers", "winding-up",
}


def _excerpt(text: str, limit: int = 500) -> str:
    compact = re.sub(r"\s+", " ", text).strip()
    return compact if len(compact) <= limit else compact[: limit - 1] + "\u2026"


def _tokens(text: str) -> set[str]:
    return {token.lower() for token in TOKEN_RE.findall(text) if token.lower() not in STOP_WORDS}


def _normalise_title(text: str) -> str:
    return " ".join(sorted(_tokens(text)))


def _finding(
    rule_id: str,
    category: str,
    severity: str,
    confidence: float,
    message: str,
    document: Document,
    block_text: str,
    location: str,
    **extra: str,
) -> Finding:
    return Finding(
        rule_id=rule_id,
        category=category,
        severity=severity,
        confidence=round(confidence, 2),
        message=message,
        document=document.name,
        location=location,
        source_excerpt=_excerpt(block_text),
        **extra,
    )


class ReviewEngine:
    def __init__(self, parser: DocxParser | None = None) -> None:
        self.parser = parser or DocxParser()
        try:
            self.spellchecker: SpellChecker | None = SpellChecker(language="en")
        except (FileNotFoundError, OSError, ValueError):
            self.spellchecker = None

    def analyse_paths(self, paths: list[str | Path]) -> AnalysisResult:
        documents = [self.parser.parse(path) for path in paths]
        findings: list[Finding] = []
        for document in documents:
            findings.extend(self._document_state(document))
            findings.extend(self._references(document))
            findings.extend(self._definitions(document))
            findings.extend(self._proofread(document))
            findings.extend(self._structure(document))
        findings.extend(self._cross_document(documents))
        findings.sort(key=lambda item: ({"error": 0, "warning": 1, "info": 2}.get(item.severity, 3), item.document, item.location))
        return AnalysisResult(documents, findings, datetime.now(timezone.utc).isoformat())

    def _document_state(self, document: Document) -> list[Finding]:
        findings: list[Finding] = []
        meta = document.metadata
        first_text = document.blocks[0].text if document.blocks else document.name
        first_location = document.blocks[0].location.label() if document.blocks else "document"
        for key, label, severity in (
            ("tracked_insertions", "tracked insertions", "warning"),
            ("tracked_deletions", "tracked deletions", "warning"),
            ("comments", "unresolved comments", "warning"),
            ("dirty_fields", "fields marked for refresh", "info"),
        ):
            if meta.get(key):
                findings.append(_finding(
                    f"drafting.{key}", "Drafting artifacts", severity, 1.0,
                    f"Document contains {meta[key]} {label}. Review the final Word view before execution.",
                    document, first_text, first_location,
                ))
        if re.search(r"\bexecution version\b", document.name, re.IGNORECASE):
            incomplete = (
                meta.get("comments", 0)
                + meta.get("tracked_insertions", 0)
                + meta.get("tracked_deletions", 0)
                + meta.get("placeholders", 0)
            )
            if incomplete:
                findings.append(_finding(
                    "drafting.execution_version_incomplete", "Execution readiness", "error", 1.0,
                    f"File is labelled as an Execution Version but contains {incomplete} unresolved drafting artifact(s).",
                    document, first_text, first_location,
                    suggestion="Do not treat this file as execution-ready until all blanks, comments, and tracked changes are resolved.",
                ))
        for block in document.blocks:
            if block.location.part.startswith("comment:"):
                owner_match = re.match(
                    r"(?P<owner>Tax team|Trustee team|[A-Z][A-Za-z0-9& -]+ team|Respective parties)\b",
                    block.text,
                    re.IGNORECASE,
                )
                owner = owner_match.group("owner") if owner_match else ""
                findings.append(_finding(
                    "drafting.comment_action" if owner else "drafting.comment",
                    "Open actions" if owner else "Drafting artifacts",
                    "warning",
                    1.0,
                    f"Unresolved drafting action assigned to {owner}." if owner else "Unresolved drafting comment remains in the document.",
                    document, block.text, block.location.label(),
                    suggestion="Resolve or formally retain this comment before finalisation.",
                ))
            if PLACEHOLDER_RE.search(block.text):
                findings.append(_finding(
                    "drafting.placeholder", "Drafting artifacts", "warning", 0.98,
                    "Possible placeholder or incomplete drafting marker detected.",
                    document, block.text, block.location.label(),
                    suggestion="Replace the marker with final text or record that it is intentionally blank.",
                ))
        return findings

    def _references(self, document: Document) -> list[Finding]:
        findings: list[Finding] = []
        bookmark_names = {name for block in document.blocks for name in block.bookmarks}
        for block in document.blocks:
            for field_code in block.field_codes:
                field_match = re.search(r"\b(?:REF|PAGEREF|NOTEREF)\s+\"?([^\\\s\"]+)", field_code, re.IGNORECASE)
                if field_match and field_match.group(1) not in bookmark_names:
                    findings.append(_finding(
                        "reference.broken_field", "References", "error", 1.0,
                        f"Word cross-reference field targets missing bookmark '{field_match.group(1)}'.",
                        document, block.text, block.location.label(),
                        suggestion="Refresh or recreate the Word cross-reference field.",
                    ))
        by_id: dict[str, list[Clause]] = defaultdict(list)
        for clause in document.clauses:
            by_id[clause.id.casefold()].append(clause)
        for reference in document.references:
            block = document.block_by_id(reference.block_id)
            if block is None:
                continue
            candidates = by_id.get(reference.identifier.casefold(), [])
            candidates = self._constrain_candidates(reference, candidates)
            candidates = self._prefer_primary_candidates(document, reference, block.text, candidates)
            if not candidates:
                findings.append(_finding(
                    "reference.missing", "References", "error", 0.98,
                    f"{reference.raw} does not resolve to a unique target in this document.",
                    document, block.text, reference.location.label(),
                    suggestion="Confirm the identifier, reference type, and intended section.",
                ))
                continue
            if len(candidates) > 1:
                findings.append(_finding(
                    "reference.ambiguous", "References", "warning", 0.95,
                    f"{reference.raw} resolves to {len(candidates)} possible targets.",
                    document, block.text, reference.location.label(),
                    target_excerpt=" | ".join(_excerpt(candidate.title, 180) for candidate in candidates[:4]),
                    suggestion="Add the containing section or schedule to make the reference unambiguous.",
                ))
                continue
            target = candidates[0]
            reference.target_clause_id = target.id
            reference.resolution = "resolved"
            target_text = self._clause_text(document, target)
            if reference.expected_title:
                title_score = SequenceMatcher(None, _normalise_title(reference.expected_title), _normalise_title(target.title)).ratio()
                if title_score < 0.55:
                    findings.append(_finding(
                        "reference.title_mismatch", "References", "error", 0.94,
                        f"{reference.raw} names the target as '{reference.expected_title}', but the resolved target title is '{target.title}'.",
                        document, block.text, reference.location.label(),
                        target_excerpt=_excerpt(target_text),
                        suggestion="Correct the number or the stated target title.",
                    ))
                    continue
            if self._definition_reference_is_supported(block.text, target_text):
                continue
            if reference.identifier == "1.1" and re.search(
                r"\b(?:definitions?|words and expressions.{0,80}meanings)\b",
                target_text,
                re.IGNORECASE,
            ):
                continue
            score = self._relevance_score(block.text, f"{target.title} {target_text}")
            if score < 0.055 and len(_tokens(block.text)) >= 4 and len(_tokens(target_text)) >= 4:
                findings.append(_finding(
                    "reference.weak_relevance", "References", "warning", max(0.55, 1 - score),
                    f"{reference.raw} exists, but the referring text has weak topical overlap with the target.",
                    document, block.text, reference.location.label(),
                    target_excerpt=_excerpt(target_text),
                    suggestion="Review whether the target actually supports the statement. This is a lexical triage finding, not a legal conclusion.",
                ))
        return findings

    @staticmethod
    def _constrain_candidates(reference: Reference, candidates: list[Clause]) -> list[Clause]:
        if reference.expected_section:
            section_tokens = _tokens(reference.expected_section)
            constrained = [candidate for candidate in candidates if section_tokens & _tokens(candidate.section)]
            if constrained:
                candidates = constrained
        type_name = reference.ref_type.casefold()
        if type_name in {"section", "schedule", "annexure", "annex", "appendix"}:
            typed = [candidate for candidate in candidates if candidate.label.casefold() == type_name]
            if typed:
                candidates = typed
        return candidates

    def _prefer_primary_candidates(
        self,
        document: Document,
        reference: Reference,
        source_text: str,
        candidates: list[Clause],
    ) -> list[Clause]:
        if len(candidates) <= 1:
            return candidates
        same_section = [candidate for candidate in candidates if candidate.section == reference.location.section]
        if same_section:
            candidates = same_section
        if len(candidates) <= 1:
            return candidates
        if reference.ref_type in {"Clause", "Article"}:
            heading_candidates = []
            for candidate in candidates:
                block = document.block_by_id(candidate.block_ids[0])
                if block and block.style.casefold().startswith("heading"):
                    heading_candidates.append(candidate)
            if len(heading_candidates) == 1:
                return heading_candidates
            if heading_candidates:
                candidates = heading_candidates
        scored = sorted(
            ((self._relevance_score(source_text, f"{candidate.title} {self._clause_text(document, candidate)}"), candidate) for candidate in candidates),
            key=lambda item: item[0],
            reverse=True,
        )
        if len(scored) >= 2 and scored[0][0] >= scored[1][0] + 0.08:
            return [scored[0][1]]
        return candidates

    @staticmethod
    def _clause_text(document: Document, clause: Clause) -> str:
        ids = set(clause.block_ids)
        return " ".join(block.text for block in document.blocks if block.id in ids)

    @staticmethod
    def _relevance_score(source: str, target: str) -> float:
        source_tokens = _tokens(source)
        target_tokens = _tokens(target)
        if not source_tokens or not target_tokens:
            return 0.0
        overlap = source_tokens & target_tokens
        return len(overlap) / math.sqrt(len(source_tokens) * len(target_tokens))

    @staticmethod
    def _definition_reference_is_supported(source: str, target: str) -> bool:
        if not re.search(r"\b(?:has|have) the meaning (?:ascribed|assigned|given)\b", source, re.IGNORECASE):
            return False
        term_match = re.search(r"[\u201c\"]([^\u201d\"]{2,100})[\u201d\"]", source)
        if not term_match:
            term_match = re.search(
                r"^\W*([A-Za-z][A-Za-z0-9 /&()_-]{1,100}?)\W+\s+shall have the meaning",
                source,
                re.IGNORECASE,
            )
        if not term_match:
            return False
        term = term_match.group(1).casefold().strip()
        target_folded = target.casefold()
        variants = {term, term.rstrip("s"), f"{term}s"}
        return any(re.search(rf"(?<![a-z]){re.escape(variant)}(?![a-z])", target_folded) for variant in variants)

    def _definitions(self, document: Document) -> list[Finding]:
        findings: list[Finding] = []
        all_text = "\n".join(block.text for block in document.blocks if block.location.part == "document")
        grouped: dict[str, list] = defaultdict(list)
        definition_block_ids = {definition.block_id for definition in document.definitions}
        for definition in document.definitions:
            grouped[definition.term.casefold()].append(definition)
        for definitions in grouped.values():
            first = definitions[0]
            if len(definitions) > 1:
                findings.append(_finding(
                    "definition.duplicate", "Defined terms", "warning", 0.92,
                    f"'{first.term}' is defined {len(definitions)} times in the same document.",
                    document, first.text, first.location.label(),
                    suggestion="Retain one authoritative definition or make the intended scopes explicit.",
                ))
            usage_variants = {first.term}
            if first.term.endswith("Person"):
                usage_variants.add(f"{first.term}s")
            elif re.fullmatch(r"[A-Z]{2,}", first.term):
                usage_variants.add(f"{first.term}s")
            exact_count = sum(
                len(re.findall(rf"(?<![A-Za-z]){re.escape(variant)}(?![A-Za-z])", all_text))
                for variant in usage_variants
            )
            if exact_count <= 1:
                findings.append(_finding(
                    "definition.unused", "Defined terms", "info", 0.86,
                    f"Defined term '{first.term}' appears not to be used outside its definition.",
                    document, first.text, first.location.label(),
                ))
            mismatch_pattern = re.compile(rf"(?<![A-Za-z]){re.escape(first.term)}(?![A-Za-z])", re.IGNORECASE)
            emitted = 0
            for block in document.blocks:
                if block.id in definition_block_ids or block.location.part != "document":
                    continue
                for match in mismatch_pattern.finditer(block.text):
                    if match.group(0) == first.term or match.group(0).isupper():
                        continue
                    if self._is_generic_defined_term_use(first.term, block.text, match.start(), match.end()):
                        continue
                    findings.append(_finding(
                        "definition.capitalisation", "Defined terms", "warning", 0.92,
                        f"Possible capitalization mismatch for defined term '{first.term}': '{match.group(0)}'.",
                        document, block.text, block.location.label(),
                        suggestion=f"Use '{first.term}' if the defined meaning is intended.",
                    ))
                    emitted += 1
                    if emitted >= 8:
                        break
                if emitted >= 8:
                    break
        return findings

    @staticmethod
    def _is_generic_defined_term_use(term: str, text: str, start: int, end: int) -> bool:
        prefix = text[max(0, start - 35):start].casefold()
        suffix = text[end:end + 35].casefold()
        term_folded = term.casefold()
        previous_word = re.search(r"([a-z]+)\W*$", prefix)
        previous = previous_word.group(1) if previous_word else ""
        generic_determiners = {"a", "an", "any", "every", "other", "entire", "their", "natural"}
        if term_folded in {"agreement", "person"} and previous in generic_determiners:
            return True
        if term_folded == "person" and suffix.lstrip().startswith("by whom it is leviable"):
            return True
        if term_folded == "trust" and (previous == "other" or suffix.lstrip().startswith("companies")):
            return True
        if term_folded == "regulations" and previous == "other":
            return True
        if term_folded == "investment manager" and "capacity as trustee and" in prefix:
            return True
        if term_folded == "board" and suffix.lstrip().startswith("or committee"):
            return True
        return False

    def _proofread(self, document: Document) -> list[Finding]:
        findings: list[Finding] = []
        known_words = self._spelling_known_words(document)
        emitted_spellings: set[tuple[str, str]] = set()
        for block in document.blocks:
            if block.location.part.startswith("comment:"):
                continue
            text_lower = block.text.lower()
            for typo, correction in TYPO_RULES.items():
                if typo in text_lower:
                    findings.append(_finding(
                        "proofreading.typo", "Proofreading", "warning", 0.99,
                        f"Possible drafting typo or awkward phrase: '{typo}'.",
                        document, block.text, block.location.label(),
                        suggestion=f"Consider '{correction}'.",
                    ))
            if self.spellchecker is not None:
                for token in SPELLING_TOKEN_RE.findall(block.text):
                    normalised = token.casefold().strip("-'")
                    if not self._should_check_spelling(token, normalised, known_words):
                        continue
                    if normalised not in self.spellchecker.unknown([normalised]):
                        continue
                    key = (normalised, block.id)
                    if key in emitted_spellings:
                        continue
                    emitted_spellings.add(key)
                    suggestion = self.spellchecker.correction(normalised)
                    if not suggestion or suggestion == normalised:
                        continue
                    findings.append(_finding(
                        "proofreading.spelling", "Spelling & Grammar", "warning", 0.9,
                        f"Possible spelling mistake: '{token}'.",
                        document, block.text, block.location.label(),
                        suggestion=f"Consider '{suggestion}'. Confirm against the defined terms and intended legal names.",
                    ))
            repeated = REPEATED_WORD_RE.search(block.text)
            if repeated:
                findings.append(_finding(
                    "proofreading.repeated_word", "Proofreading", "warning", 0.99,
                    f"Repeated word '{repeated.group(1)}' detected.",
                    document, block.text, block.location.label(),
                    suggestion=f"Remove one occurrence of '{repeated.group(1)}'.",
                ))
            for pattern, replacement in GRAMMAR_RULES:
                match = pattern.search(block.text)
                if match:
                    findings.append(_finding(
                        "proofreading.grammar", "Spelling & Grammar", "warning", 0.96,
                        f"Possible grammar issue: '{match.group(0)}'.",
                        document, block.text, block.location.label(),
                        suggestion=f"Consider '{replacement}'.",
                    ))
            if block.text.count("(") != block.text.count(")"):
                if block.text.count("(") > block.text.count(")"):
                    issue = "A closing parenthesis appears to be missing."
                else:
                    issue = "An extra closing parenthesis appears to be present."
                findings.append(_finding(
                    "proofreading.parentheses", "Proofreading", "warning", 0.94,
                    issue,
                    document, block.text, block.location.label(),
                ))
            if re.search(r"\s+[,\.;:]", block.text):
                findings.append(_finding(
                    "proofreading.punctuation_spacing", "Proofreading", "info", 0.93,
                    "Unexpected space before punctuation.",
                    document, block.text, block.location.label(),
                    suggestion="Remove the space before the punctuation mark.",
                ))
            if re.search(r"\b(in accordance with|pursuant to) the provisions contained in\b", block.text, re.IGNORECASE) and len(block.text) > 700:
                findings.append(_finding(
                    "proofreading.long_sentence", "Proofreading", "info", 0.62,
                    "Very long legal sentence may be difficult to review and may conceal list or reference errors.",
                    document, block.text, block.location.label(),
                    suggestion="Consider splitting the sentence without changing legal effect.",
                ))
        return findings

    @staticmethod
    def _spelling_known_words(document: Document) -> set[str]:
        known = set(LEGAL_WORDS)
        known.update(token.casefold() for token in SPELLING_TOKEN_RE.findall(document.name))
        for definition in document.definitions:
            known.update(token.casefold() for token in SPELLING_TOKEN_RE.findall(definition.term))
        title_case_counts: Counter[str] = Counter()
        for block in document.blocks:
            if block.location.part.startswith("comment:"):
                continue
            for token in SPELLING_TOKEN_RE.findall(block.text):
                if token.isupper():
                    known.add(token.casefold())
                elif token[:1].isupper() and token[1:].islower() and len(token) > 3:
                    title_case_counts[token.casefold()] += 1
        known.update(token for token, count in title_case_counts.items() if count >= 2)
        return known

    @staticmethod
    def _should_check_spelling(token: str, normalised: str, known_words: set[str]) -> bool:
        if len(normalised) < 4 or normalised in known_words:
            return False
        if token.isupper() or any(character.isdigit() for character in token):
            return False
        if "-" in token or "'" in token:
            return False
        return True

    def _structure(self, document: Document) -> list[Finding]:
        findings: list[Finding] = []
        clause_locations: dict[tuple[str, str], list[Clause]] = defaultdict(list)
        for clause in document.clauses:
            if clause.label == "Clause":
                clause_locations[(clause.section, clause.id)].append(clause)
        for (section, identifier), clauses in clause_locations.items():
            if len(clauses) > 1:
                first = clauses[0]
                block = document.block_by_id(first.block_ids[0])
                findings.append(_finding(
                    "structure.duplicate_number", "Structure", "error", 0.98,
                    f"Clause identifier {identifier} is duplicated within {section or 'the document'}.",
                    document, block.text if block else first.title, first.location.label(),
                ))
        heading_numbers: list[tuple[int, object]] = []
        for clause in document.clauses:
            block = document.block_by_id(clause.block_ids[0])
            if (
                block
                and block.style.casefold() == "heading1"
                and clause.id.isdigit()
                and document.role in {"IMA", "Trust Deed"}
            ):
                heading_numbers.append((int(clause.id), block))
        for (left_number, left_block), (right_number, right_block) in zip(heading_numbers, heading_numbers[1:]):
            if right_number != left_number + 1:
                findings.append(_finding(
                    "structure.heading_sequence", "Structure", "error", 0.98,
                    f"Top-level numbering jumps from {left_number} to {right_number}.",
                    document, right_block.text, right_block.location.label(),
                    suggestion="Repair the Word multilevel list or confirm that the omitted Article is intentional.",
                ))
        return findings

    def _cross_document(self, documents: list[Document]) -> list[Finding]:
        findings: list[Finding] = []
        definitions: dict[str, list[tuple[Document, object]]] = defaultdict(list)
        for document in documents:
            for definition in document.definitions:
                definitions[definition.term.casefold()].append((document, definition))
        for entries in definitions.values():
            if len({document.name for document, _ in entries}) < 2:
                continue
            for index, (left_doc, left) in enumerate(entries):
                for right_doc, right in entries[index + 1:]:
                    if left_doc.name == right_doc.name:
                        continue
                    ratio = SequenceMatcher(None, self._normalise_definition(left.text), self._normalise_definition(right.text)).ratio()
                    if ratio < 0.72:
                        findings.append(_finding(
                            "cross_document.definition_drift", "Cross-document", "warning", max(0.65, 1 - ratio),
                            f"Definition of '{left.term}' differs materially between {left_doc.role} and {right_doc.role}.",
                            left_doc, left.text, left.location.label(),
                            target_excerpt=_excerpt(right.text),
                            related_document=right_doc.name,
                            suggestion="Confirm whether the difference is intentional and compatible across the fund documents.",
                        ))
        findings.extend(self._filename_years(documents))
        findings.extend(self._version_state_mismatch(documents))
        findings.extend(self._missing_related_documents(documents))
        findings.extend(self._entity_name_drift(documents))
        findings.extend(self._numeric_drift(documents))
        return findings

    @staticmethod
    def _normalise_definition(text: str) -> str:
        return re.sub(r"\s+", " ", re.sub(r"[^\w%]+", " ", text.casefold())).strip()

    def _filename_years(self, documents: list[Document]) -> list[Finding]:
        years = defaultdict(list)
        for document in documents:
            compact_dates = re.findall(r"(?<!\d)\d{4}(20\d{2})(?!\d)", document.name)
            standalone = re.findall(r"(?<!\d)(20\d{2})(?!\d)", document.name)
            for year in dict.fromkeys(compact_dates + standalone):
                years[year].append(document)
        if len(years) <= 1:
            return []
        findings = []
        summary = ", ".join(f"{year}: {', '.join(doc.role for doc in docs)}" for year, docs in sorted(years.items()))
        for docs in years.values():
            document = docs[0]
            block = document.blocks[0] if document.blocks else None
            findings.append(_finding(
                "cross_document.filename_year", "Cross-document", "info", 0.9,
                f"Selected document filenames contain different years ({summary}).",
                document, block.text if block else document.name, block.location.label() if block else "document",
                suggestion="Confirm that all selected drafts belong to the same transaction version.",
            ))
            break
        return findings

    def _missing_related_documents(self, documents: list[Document]) -> list[Finding]:
        available = {document.role for document in documents}
        expected = {
            "Investment Management Agreement": "IMA",
            "Private Placement Memorandum": "PPM",
            "Memorandum": "PPM",
            "Indenture": "Trust Deed",
            "Trust Deed": "Trust Deed",
        }
        findings: list[Finding] = []
        emitted: set[tuple[str, str]] = set()
        for document in documents:
            text = "\n".join(block.text for block in document.blocks if block.location.part == "document")
            for phrase, role in expected.items():
                key = (document.name, role)
                if role not in available and key not in emitted and re.search(rf"\b{re.escape(phrase)}\b", text, re.IGNORECASE):
                    emitted.add(key)
                    block = next(block for block in document.blocks if re.search(rf"\b{re.escape(phrase)}\b", block.text, re.IGNORECASE))
                    findings.append(_finding(
                        "cross_document.missing_document", "Cross-document", "warning", 0.95,
                        f"The document refers to a {role}, but no document with that role was selected.",
                        document, block.text, block.location.label(),
                        suggestion=f"Add the related {role} to the project or confirm that it is intentionally out of scope.",
                    ))
        return findings

    def _version_state_mismatch(self, documents: list[Document]) -> list[Finding]:
        execution = [document for document in documents if re.search(r"\bexecution version\b", document.name, re.IGNORECASE)]
        drafts = [document for document in documents if re.search(r"\bdraft\b", document.name, re.IGNORECASE)]
        if not execution or not drafts:
            return []
        execution_doc = execution[0]
        draft_doc = drafts[0]
        block = execution_doc.blocks[0] if execution_doc.blocks else None
        return [_finding(
            "cross_document.version_state", "Cross-document", "warning", 0.97,
            f"Execution-version document is being reviewed alongside draft document '{draft_doc.name}'.",
            execution_doc,
            block.text if block else execution_doc.name,
            block.location.label() if block else "document",
            related_document=draft_doc.name,
            suggestion="Confirm that both documents are from the same approved execution set.",
        )]

    def _entity_name_drift(self, documents: list[Document]) -> list[Finding]:
        patterns = {
            "scheme/s": re.compile(r"\bincluding,\s*[‘'“\"]?(.+?)[’'”\"]?,?\s+being\b", re.IGNORECASE),
            "trust": re.compile(r"\bmeans\s+[‘'“\"]([^’'”\"]+)[’'”\"]", re.IGNORECASE),
            "investment manager": re.compile(r"\bmeans\s+(.+?)\s+or such Person\b", re.IGNORECASE),
            "settlor": re.compile(r"\bmeans\s+(.+?),\s+who\b", re.IGNORECASE),
        }
        found: dict[str, list[tuple[Document, object, str]]] = defaultdict(list)
        for document in documents:
            for definition in document.definitions:
                pattern = patterns.get(definition.term.casefold())
                if not pattern:
                    continue
                match = pattern.search(definition.text)
                if match:
                    found[definition.term.casefold()].append((document, definition, match.group(1).strip()))
        findings: list[Finding] = []
        for entries in found.values():
            for index, (left_doc, left_definition, left_name) in enumerate(entries):
                for right_doc, _, right_name in entries[index + 1:]:
                    if left_doc.name == right_doc.name or left_name == right_name:
                        continue
                    left_normal = re.sub(r"[^a-z0-9]", "", left_name.casefold())
                    right_normal = re.sub(r"[^a-z0-9]", "", right_name.casefold())
                    confidence = 0.98 if left_normal == right_normal else 0.9
                    findings.append(_finding(
                        "cross_document.entity_name", "Cross-document", "error", confidence,
                        f"Related documents use different exact names: '{left_name}' and '{right_name}'.",
                        left_doc, left_definition.text, left_definition.location.label(),
                        target_excerpt=right_name,
                        related_document=right_doc.name,
                        suggestion="Confirm the authoritative legal name and use it identically in every fund document.",
                    ))
        return findings

    def _numeric_drift(self, documents: list[Document]) -> list[Finding]:
        findings: list[Finding] = []
        candidates: list[tuple[Document, object, set[str], tuple[str, ...]]] = []
        for document in documents:
            for block in document.blocks:
                if block.location.part != "document" or len(block.text) < 80:
                    continue
                numbers = tuple(value.casefold().replace(",", "").strip() for value in NUMBER_RE.findall(block.text))
                tokens = _tokens(block.text)
                if numbers and len(tokens) >= 7:
                    candidates.append((document, block, tokens, numbers))
        emitted: set[tuple[str, str]] = set()
        for index, (left_doc, left, left_tokens, left_numbers) in enumerate(candidates):
            for right_doc, right, right_tokens, right_numbers in candidates[index + 1:]:
                if left_doc.name == right_doc.name or left_numbers == right_numbers:
                    continue
                left_term = re.match(r"^[\u201c\"]([^\u201d\"]+)[\u201d\"]", left.text)
                right_term = re.match(r"^[\u201c\"]([^\u201d\"]+)[\u201d\"]", right.text)
                if left_term and right_term and left_term.group(1).casefold() != right_term.group(1).casefold():
                    continue
                key = tuple(sorted((left_doc.name, right_doc.name)))
                overlap = len(left_tokens & right_tokens) / max(1, len(left_tokens | right_tokens))
                text_ratio = SequenceMatcher(
                    None,
                    NUMBER_RE.sub("#", left.text.casefold()),
                    NUMBER_RE.sub("#", right.text.casefold()),
                ).ratio()
                if overlap >= 0.55 and text_ratio >= 0.72 and key not in emitted:
                    emitted.add(key)
                    findings.append(_finding(
                        "cross_document.numeric_drift", "Cross-document", "warning", min(0.97, (overlap + text_ratio) / 2),
                        f"Similar provisions in {left_doc.role} and {right_doc.role} contain different numeric values.",
                        left_doc, left.text, left.location.label(),
                        target_excerpt=_excerpt(right.text),
                        related_document=right_doc.name,
                        suggestion=f"Compare values {left_numbers} with {right_numbers}.",
                    ))
                    if len(findings) >= 30:
                        return findings
        return findings
