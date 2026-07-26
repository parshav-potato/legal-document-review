from __future__ import annotations

import hashlib
import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path

from pypdf import PdfReader

from .docx_parser import DocxParser
from .models import (
    Clause,
    ConceptMapping,
    ContentBlock,
    Document,
    Location,
    MappingConcept,
    MappingMatch,
    MappingResult,
)

TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z'-]{2,}|\d+(?:\.\d+)*")
NUMBERED_RE = re.compile(
    r"^\s*(?P<label>(?:\d+(?:\.\d+)*[.)]?|\(\d+\)|\([a-zivxlcdm]+\)|[a-zivxlcdm]+[.)]))\s+",
    re.IGNORECASE,
)
PAGE_MARKER_RE = re.compile(r"^\s*(?:page\s+\d+(?:\s+of\s+\d+)?|\d+)\s*$", re.IGNORECASE)
MODALITY_RE = re.compile(r"\b(shall not|must not|may not|shall|must|required to|may|can|will)\b", re.IGNORECASE)
NEGATION_RE = re.compile(r"\b(?:not|never|no right|prohibited|shall not|must not|may not)\b", re.IGNORECASE)

STOP_WORDS = {
    "a", "an", "and", "any", "as", "at", "be", "been", "being", "by", "each", "for",
    "from", "has", "have", "herein", "hereof", "if", "in", "including", "into", "is", "it",
    "its", "of", "on", "or", "other", "such", "that", "the", "their", "thereof", "this", "to",
    "under", "with", "within", "without", "agreement", "article", "clause", "document",
    "indenture", "paragraph", "provision", "schedule", "section",
}

ACTORS = (
    "investment manager",
    "trustee",
    "settlor",
    "contributors",
    "contributor",
    "investors",
    "investor",
    "auditor",
    "scheme",
    "trust",
)

SYNONYM_GROUPS = (
    ("appoint", "employ", "engage", "retain", "nominate"),
    ("operate", "operating", "operation", "open", "opening"),
    ("close", "closing"),
    ("authorise", "authorize", "authorised", "authorized", "authorising", "authorizing"),
    ("execute", "execution", "sign", "signing"),
    ("document", "documents", "form", "forms", "instrument", "instruments"),
    ("power", "powers", "authority", "authorities", "right", "rights", "privilege", "privileges"),
    ("manage", "management", "administer", "administration"),
    ("fund", "funds", "money", "monies"),
    ("terminate", "remove", "discharge", "resign", "replace"),
    ("invest", "investment", "acquire", "subscribe", "purchase"),
    ("sell", "sale", "divest", "dispose", "realise", "realize", "transfer"),
    ("borrow", "borrowing", "leverage"),
    ("distribute", "distribution", "pay", "payment"),
    ("reserve", "retain", "withhold"),
    ("tax", "taxes", "duty", "duties", "levy", "levies", "cess"),
    ("account", "accounts", "book", "books", "record", "records"),
    ("report", "reports", "disclose", "disclosure", "information"),
    ("commence", "initiate", "institute", "prosecute", "pursue"),
    ("proceeding", "proceedings", "action", "actions", "suit", "suits", "claim", "claims"),
    ("compromise", "settle", "settlement", "compound"),
    ("insure", "insurance"),
    ("delegate", "authorise", "authorize", "constitute"),
    ("issue", "allot", "issuance"),
    ("redeem", "redemption"),
    ("forfeit", "cancel", "write-off", "writeoff"),
    ("classify", "reclassify"),
    ("drawdown", "call", "capital"),
    ("bank", "demat", "custody"),
    ("adviser", "advisers", "advisor", "advisors", "consultant", "consultants"),
    ("custodian", "custodians", "nominee", "nominees"),
    ("float", "launch", "create"),
    ("merge", "merger"),
    ("value", "valuation", "valuer"),
    ("complaint", "complaints", "grievance", "grievances"),
    ("comply", "compliance", "regulatory", "regulation", "regulations"),
    ("meeting", "meetings", "vote", "voting"),
    ("co-investment", "coinvestment", "co-invest"),
    ("temporary", "liquid"),
    ("rule", "rules", "policy", "policies", "procedure", "procedures"),
    ("expense", "expenses", "fee", "fees", "cost", "costs"),
)

CANONICAL: dict[str, str] = {}
for group in SYNONYM_GROUPS:
    canonical = group[0]
    for term in group:
        CANONICAL[term] = canonical

ACTION_TERMS = {
    "appoint", "operate", "close", "authorise", "execute", "terminate", "sell",
    "borrow", "distribute", "reserve", "report", "commence", "compromise", "insure",
    "delegate", "issue", "redeem", "forfeit", "classify", "drawdown", "float", "merge",
    "value",
}


def _compact(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _stem(token: str) -> str:
    token = token.casefold().strip("-'")
    if token in CANONICAL:
        return CANONICAL[token]
    if token.endswith("ies") and len(token) > 5:
        token = token[:-3] + "y"
    elif token.endswith("ing") and len(token) > 6:
        token = token[:-3]
    elif token.endswith("ed") and len(token) > 5:
        token = token[:-2]
    elif token.endswith("es") and len(token) > 5:
        token = token[:-2]
    elif token.endswith("s") and len(token) > 4:
        token = token[:-1]
    return CANONICAL.get(token, token)


def _tokens(text: str) -> list[str]:
    return [
        _stem(token)
        for token in TOKEN_RE.findall(text)
        if token.casefold() not in STOP_WORDS
        and token.casefold() not in {"shall", "must", "may", "will", "can"}
        and not re.fullmatch(r"\d+(?:\.\d+)+", token)
    ]


def _actor(text: str) -> str:
    lowered = text.casefold()
    opening = re.match(
        r"^\s*(?:\d+(?:\.\d+)*[.)]?\s+)?(?:the\s+)?(" + "|".join(re.escape(actor) for actor in ACTORS) + r")\b",
        lowered,
    )
    if opening:
        return opening.group(1)
    for actor in ACTORS:
        if re.search(
            rf"\b{re.escape(actor)}\b(?:\s+\w+){{0,3}}\s+(?:shall|must|may|will|can|is|required to)\b",
            lowered,
        ):
            return actor
    return ""


def _modality(text: str) -> str:
    match = None
    for candidate in MODALITY_RE.finditer(text):
        tail = text[candidate.end():candidate.end() + 30].casefold()
        if candidate.group(1).casefold() == "may" and re.match(r"\s+be\s+(?:necessary|required|applicable|permitted)", tail):
            continue
        match = candidate
        break
    if match is None:
        return ""
    value = match.group(1).casefold()
    if value in {"shall", "must", "required to", "will"}:
        return "mandatory"
    if value in {"shall not", "must not"}:
        return "prohibited"
    if value == "may not":
        return "restricted"
    return "discretionary"


def _concept_label(label: str, text: str, index: int) -> str:
    prefix = f"{label} " if label else ""
    words = _compact(text).split()
    title = " ".join(words[:10])
    if len(words) > 10:
        title += "..."
    return f"{prefix}{title}".strip() or f"Concept {index}"


def extract_concepts(source_text: str) -> list[MappingConcept]:
    text = source_text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return []
    concepts: list[tuple[str, str]] = []
    current_label = ""
    current_lines: list[str] = []

    def flush() -> None:
        nonlocal current_label, current_lines
        content = _compact(" ".join(current_lines))
        if content and len(_tokens(content)) >= 2:
            concepts.append((current_label, content))
        current_label = ""
        current_lines = []

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            flush()
            continue
        if PAGE_MARKER_RE.match(line):
            continue
        numbered = NUMBERED_RE.match(line)
        if numbered:
            flush()
            current_label = numbered.group("label").strip("()")
            current_lines = [line[numbered.end():]]
            continue
        if current_lines:
            current_lines.append(line)
        else:
            current_lines = [line]
    flush()

    if len(concepts) == 1 and len(concepts[0][1]) > 900:
        label, content = concepts.pop()
        sentences = re.split(r"(?<=[.;])\s+(?=[A-Z(])", content)
        concepts.extend((label if index == 0 else "", sentence) for index, sentence in enumerate(sentences) if len(_tokens(sentence)) >= 2)

    output = []
    for index, (label, content) in enumerate(concepts, start=1):
        output.append(
            MappingConcept(
                id=f"c{index}",
                label=_concept_label(label, content, index),
                text=content,
                actor=_actor(content),
                modality=_modality(content),
                negated=bool(NEGATION_RE.search(content)),
            )
        )
    return output


class SourceDocumentLoader:
    def __init__(self, docx_parser: DocxParser | None = None) -> None:
        self.docx_parser = docx_parser or DocxParser()

    def load(self, path: str | Path) -> Document:
        source = Path(path)
        if source.suffix.casefold() == ".docx":
            return self.docx_parser.parse(source)
        if source.suffix.casefold() == ".pdf":
            return self._load_pdf(source)
        raise ValueError(f"Unsupported mapping document type: {source.suffix or '(none)'}")

    @staticmethod
    def _load_pdf(source: Path) -> Document:
        reader = PdfReader(str(source))
        blocks: list[ContentBlock] = []
        clauses: list[Clause] = []
        current_clause = ""
        for page_index, page in enumerate(reader.pages, start=1):
            page_text = page.extract_text() or ""
            paragraphs = [part for part in re.split(r"\n\s*\n", page_text) if _compact(part)]
            if len(paragraphs) <= 1:
                paragraphs = [line for line in page_text.splitlines() if _compact(line)]
            for paragraph in paragraphs:
                text = _compact(paragraph)
                numbered = NUMBERED_RE.match(text)
                if numbered:
                    current_clause = numbered.group("label").strip("()").rstrip(".")
                block_index = len(blocks) + 1
                location = Location(
                    part=f"page {page_index}",
                    block_index=block_index,
                    clause=current_clause,
                )
                block = ContentBlock(
                    id=f"b{block_index}",
                    text=text,
                    style="",
                    location=location,
                    numbering=current_clause if numbered else "",
                )
                blocks.append(block)
                clauses.append(
                    Clause(
                        id=current_clause or f"page-{page_index}-block-{block_index}",
                        label="Clause" if current_clause else "Passage",
                        title=text[:240],
                        block_ids=[block.id],
                        location=location,
                    )
                )
        if not blocks:
            raise ValueError(f"No extractable text was found in {source.name}. Scanned PDFs require OCR before mapping.")
        return Document(
            path=source,
            name=source.name,
            role="PDF",
            sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
            blocks=blocks,
            clauses=clauses,
            references=[],
            definitions=[],
            metadata={"pages": len(reader.pages), "source_type": "pdf"},
        )


@dataclass(slots=True)
class _Passage:
    block_ids: list[str]
    location: Location
    clause: str
    text: str
    tokens: list[str]
    actor: str
    modality: str
    negated: bool


class MappingEngine:
    def __init__(self, loader: SourceDocumentLoader | None = None) -> None:
        self.loader = loader or SourceDocumentLoader()

    def map_path(self, path: str | Path, source_text: str) -> MappingResult:
        if not source_text.strip():
            raise ValueError("Paste the concepts or legal text to map.")
        document = self.loader.load(path)
        concepts = extract_concepts(source_text)
        if not concepts:
            raise ValueError("No substantive concepts could be extracted from the pasted text.")
        passages = self._passages(document)
        document_frequency = Counter(token for passage in passages for token in set(passage.tokens))
        mappings = [self._map_concept(concept, passages, document_frequency) for concept in concepts]
        return MappingResult(
            document=document,
            source_text=source_text,
            mappings=mappings,
            generated_at=datetime.now(timezone.utc).isoformat(),
        )

    @staticmethod
    def _passages(document: Document) -> list[_Passage]:
        passages: list[_Passage] = []
        used_blocks: set[str] = set()
        for clause in document.clauses:
            clause_blocks = [document.block_by_id(block_id) for block_id in clause.block_ids]
            clause_blocks = [block for block in clause_blocks if block is not None]
            if not clause_blocks:
                continue
            text = _compact(" ".join(block.text for block in clause_blocks))
            if len(text) > 3500:
                continue
            used_blocks.update(block.id for block in clause_blocks)
            passages.append(
                _Passage(
                    block_ids=[block.id for block in clause_blocks],
                    location=clause.location,
                    clause=clause.id,
                    text=text,
                    tokens=_tokens(f"{clause.title} {text}"),
                    actor=_actor(text),
                    modality=_modality(text),
                    negated=bool(NEGATION_RE.search(text)),
                )
            )
        for block in document.blocks:
            if block.location.part != "document" and not block.location.part.startswith("page "):
                continue
            if block.id in used_blocks or len(_tokens(block.text)) < 2:
                continue
            passages.append(
                _Passage(
                    block_ids=[block.id],
                    location=block.location,
                    clause=block.location.clause,
                    text=block.text,
                    tokens=_tokens(block.text),
                    actor=_actor(block.text),
                    modality=_modality(block.text),
                    negated=bool(NEGATION_RE.search(block.text)),
                )
            )
        return passages

    def _map_concept(
        self,
        concept: MappingConcept,
        passages: list[_Passage],
        document_frequency: Counter[str],
    ) -> ConceptMapping:
        concept_tokens = _tokens(concept.text)
        scored: list[tuple[float, _Passage, list[str], list[str]]] = []
        for passage in passages:
            score, matched, missing = self._score(concept.text, concept_tokens, passage, document_frequency)
            if score >= 0.2:
                scored.append((score, passage, matched, missing))
        scored.sort(key=lambda item: item[0], reverse=True)
        top_score = scored[0][0] if scored else 0.0
        selected = [
            item for item in scored[:5]
            if item[0] >= max(0.22, top_score - 0.3)
        ]
        concept_token_set = set(concept_tokens)
        collective_tokens = {
            token
            for _, passage, _, _ in selected
            for token in passage.tokens
        }
        collective_coverage = (
            len(concept_token_set & collective_tokens) / len(concept_token_set)
            if concept_token_set else 0.0
        )
        if top_score >= 0.52 or (top_score >= 0.3 and collective_coverage >= 0.7):
            status = "mapped"
        elif top_score >= 0.3:
            status = "partial"
        else:
            status = "not-mapped"
        matches: list[MappingMatch] = []
        for score, passage, matched, missing in selected:
            differences = self._differences(concept, passage, missing)
            matches.append(
                MappingMatch(
                    block_ids=passage.block_ids,
                    location=passage.location.label(),
                    clause=passage.clause,
                    excerpt=passage.text[:900],
                    score=round(score, 2),
                    matched_terms=matched[:16],
                    missing_terms=missing[:12],
                    actor=passage.actor,
                    modality=passage.modality,
                    differences=differences,
                )
            )
        confidence = max(top_score, collective_coverage * 0.82 if selected else 0.0)
        return ConceptMapping(concept, status, round(min(confidence, 1.0), 2), matches)

    @staticmethod
    def _score(
        source_text: str,
        source_tokens: list[str],
        passage: _Passage,
        document_frequency: Counter[str],
    ) -> tuple[float, list[str], list[str]]:
        source_set = set(source_tokens)
        target_set = set(passage.tokens)
        if not source_set or not target_set:
            return 0.0, [], sorted(source_set)
        matched = source_set & target_set
        missing = source_set - target_set
        weights = {token: 1.0 / (1.0 + 0.18 * max(document_frequency[token] - 1, 0)) for token in source_set}
        coverage = sum(weights[token] for token in matched) / sum(weights.values())
        core_set = set(source_tokens[:10])
        core_coverage = len(core_set & target_set) / len(core_set) if core_set else 0.0
        union = source_set | target_set
        jaccard = len(matched) / len(union)
        source_normal = " ".join(source_tokens)
        target_normal = " ".join(passage.tokens)
        sequence = SequenceMatcher(None, source_normal, target_normal).ratio()
        source_actions = [token for token in source_tokens if token in ACTION_TERMS]
        action_overlap = bool(set(source_actions) & target_set)
        action_bonus = 1.0 if action_overlap else 0.0
        score = (
            (0.34 * coverage)
            + (0.32 * core_coverage)
            + (0.12 * jaccard)
            + (0.1 * sequence)
            + (0.12 * action_bonus)
        )
        if source_actions and source_actions[0] in passage.tokens[:8]:
            score += 0.08
        if source_actions and not action_overlap:
            score *= 0.4
        return min(score, 1.0), sorted(matched), sorted(missing)

    @staticmethod
    def _differences(concept: MappingConcept, passage: _Passage, missing: list[str]) -> list[str]:
        differences: list[str] = []
        if concept.actor and passage.actor and concept.actor != passage.actor:
            if {concept.actor, passage.actor} == {"trustee", "investment manager"}:
                differences.append(
                    "Actor changes between Trustee and Investment Manager; confirm that the delegation and retained powers align."
                )
            else:
                differences.append(f"Actor changes from {concept.actor} to {passage.actor}.")
        if concept.modality and passage.modality and concept.modality != passage.modality:
            differences.append(f"Modality changes from {concept.modality} to {passage.modality}.")
        if concept.negated != passage.negated:
            differences.append("The source and mapped passage differ on prohibition or negation.")
        if missing:
            differences.append("Potentially omitted elements: " + ", ".join(missing[:8]) + ".")
        return differences
