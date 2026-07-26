from __future__ import annotations

import html
import json
import re
from pathlib import Path

from .models import AnalysisResult
from .reviewed_docx import write_reviewed_documents

BLOCK_RE = re.compile(r"\bblock\s+(\d+)\b")


def result_to_dict(result: AnalysisResult) -> dict:
    return {
        "schema_version": result.version,
        "generated_at": result.generated_at,
        "summary": result.summary(),
        "documents": [
            {
                "name": document.name,
                "path": str(document.path),
                "role": document.role,
                "sha256": document.sha256,
                "metadata": document.metadata,
                "counts": {
                    "blocks": len(document.blocks),
                    "clauses": len(document.clauses),
                    "references": len(document.references),
                    "definitions": len(document.definitions),
                },
            }
            for document in result.documents
        ],
        "findings": [finding.to_dict() for finding in result.findings],
    }


def write_json(result: AnalysisResult, path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(result_to_dict(result), indent=2, ensure_ascii=False), encoding="utf-8")
    return target


def write_html(result: AnalysisResult, path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    summary = result.summary()
    doc_ids = {document.name: f"doc-{index}" for index, document in enumerate(result.documents)}
    priorities = {"info": 1, "warning": 2, "error": 3}
    block_findings: dict[tuple[str, int], list] = {}
    block_severity: dict[tuple[str, int], str] = {}
    for finding_index, finding in enumerate(result.findings):
        match = BLOCK_RE.search(finding.location)
        if not match:
            continue
        key = (finding.document, int(match.group(1)))
        block_findings.setdefault(key, []).append((finding_index, finding))
        current = block_severity.get(key)
        if current is None or priorities.get(finding.severity, 0) > priorities.get(current, 0):
            block_severity[key] = finding.severity

    preview_documents = []
    for document in result.documents:
        rendered_blocks = []
        for block in document.blocks:
            if block.location.part != "document":
                continue
            key = (document.name, block.location.block_index)
            severity = block_severity.get(key, "")
            classes = ["doc-block", severity] if severity else ["doc-block"]
            style = block.style.casefold()
            if style.startswith("heading"):
                classes.append("heading")
            if block.location.kind == "table-cell":
                classes.append("table-cell")
            linked_findings = block_findings.get(key, [])
            if linked_findings:
                classes.append("has-issues")
            markers = ""
            if linked_findings:
                marker_buttons = "".join(
                    f"<button type='button' class='issue-marker {html.escape(linked_finding.severity)}' "
                    f"data-finding-id='{finding_index}' title='{html.escape(linked_finding.message, quote=True)}'>"
                    f"{finding_index + 1}</button>"
                    for finding_index, linked_finding in linked_findings
                )
                markers = f"<span class='issue-markers'>{marker_buttons}</span>"
            finding_ids = ",".join(str(finding_index) for finding_index, _ in linked_findings)
            rendered_blocks.append(
                f"<div id='{doc_ids[document.name]}-b{block.location.block_index}' "
                f"class='{' '.join(classes)}' data-block='{block.location.block_index}' "
                f"data-finding-ids='{finding_ids}'>"
                f"{markers}{html.escape(block.text)}</div>"
            )
        preview_documents.append(
            f"<article id='{doc_ids[document.name]}' class='document-preview'>"
            f"<header><strong>{html.escape(document.role)}</strong><span>{html.escape(document.name)}</span></header>"
            f"<div class='paper'>{''.join(rendered_blocks)}</div></article>"
        )

    cards = []
    project_key = "-".join(document.sha256[:12] for document in result.documents)
    for index, finding in enumerate(result.findings):
        match = BLOCK_RE.search(finding.location)
        anchor = (
            f"{doc_ids.get(finding.document, '')}-b{match.group(1)}"
            if match and finding.document in doc_ids else ""
        )
        cards.append(
            f"<article class='finding-card {html.escape(finding.severity)}' tabindex='0' role='button' "
            f"data-finding-id='{index}' data-status='open' "
            f"data-search='{html.escape((finding.document + ' ' + finding.category + ' ' + finding.message + ' ' + finding.source_excerpt).casefold(), quote=True)}' "
            f"data-severity='{html.escape(finding.severity)}' data-category='{html.escape(finding.category, quote=True)}' "
            f"data-doc='{html.escape(doc_ids.get(finding.document, ''), quote=True)}' data-anchor='{html.escape(anchor, quote=True)}'>"
            f"<span class='finding-top'><span class='pill'>{html.escape(finding.severity)}</span>"
            f"<span>{html.escape(finding.category)}</span><span class='review-status'>open</span><span>{finding.confidence:.0%}</span></span>"
            f"<strong>{html.escape(finding.message)}</strong>"
            f"<small>{html.escape(finding.document)} \u00b7 {html.escape(finding.location)}</small>"
            f"<span class='finding-evidence'>{html.escape(finding.source_excerpt)}"
            f"{'<br><b>Compared with:</b> ' + html.escape(finding.target_excerpt) if finding.target_excerpt else ''}"
            f"{'<br><b>Suggestion:</b> ' + html.escape(finding.suggestion) if finding.suggestion else ''}"
            f"<span class='review-actions'><button type='button' data-decision='confirmed'>Confirm</button>"
            f"<button type='button' data-decision='legal-review'>Needs legal review</button>"
            f"<button type='button' data-decision='dismissed'>Dismiss</button></span></span>"
            f"</article>"
        )
    categories = "".join(
        f"<option>{html.escape(category)}</option>"
        for category in sorted({finding.category for finding in result.findings})
    )
    body = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="dark">
<title>Legal Document Review</title>
<style>
:root{{color-scheme:dark;--bg:#0f172a;--panel:#182230;--card:#1f2937;--ink:#f2f4f7;--paper-ink:#202632;--muted:#98a2b3;--line:#344054;--blue:#528bff;--error:#f97066;--warning:#fdb022;--info:#53b1fd}}
*{{box-sizing:border-box;forced-color-adjust:none}} html,body{{background:var(--bg)!important;color:var(--ink)!important}} body{{font-family:Segoe UI,Arial,sans-serif;margin:0;overflow:hidden}}
.topbar{{height:86px;background:#0b1220;color:white;padding:14px 22px;display:flex;align-items:center;gap:22px;border-bottom:1px solid #344054}}
.topbar h1{{font-size:20px;margin:0}} .topbar p{{margin:4px 0 0;color:#cbd5e1;font-size:12px}} .stat{{font-size:13px;color:#e2e8f0}} .stat b{{font-size:19px;color:white}}
.workspace{{position:fixed;top:86px;right:0;bottom:0;left:0;min-height:0;display:grid;grid-template-columns:minmax(0,1fr) clamp(340px,38vw,430px);gap:0}}
.preview-pane{{height:100%;min-height:0;overflow-y:auto;overflow-x:hidden;padding:22px;overscroll-behavior:contain;background:var(--bg)}} .review-pane{{height:100%;min-height:0;background:var(--panel);border-left:1px solid var(--line);display:flex;flex-direction:column;min-width:0;overflow:hidden}}
.review-pane{{display:grid;grid-template-rows:auto minmax(0,1fr)}}
.filters{{padding:14px;border-bottom:1px solid var(--line);display:grid;grid-template-columns:1fr 1fr;gap:8px;background:var(--panel);z-index:2}} input,select,.filters button{{padding:9px;border:1px solid #475467;border-radius:6px;background:#101828;color:var(--ink)}}
.filters #search,.filters #category,.filters #download-decisions{{grid-column:1/-1}} .filters button{{cursor:pointer;background:#263244;font-weight:600}}
.findings{{height:100%;min-height:0;overflow-y:scroll!important;overflow-x:hidden;overscroll-behavior:contain;padding:10px;display:flex;flex-direction:column;gap:8px;scrollbar-gutter:stable}}
.findings::-webkit-scrollbar{{width:14px}} .findings::-webkit-scrollbar-track{{background:#101828;border-left:1px solid #344054}} .findings::-webkit-scrollbar-thumb{{background:#667085;border:3px solid #101828;border-radius:9px}} .findings::-webkit-scrollbar-thumb:hover{{background:#98a2b3}}
.finding-card{{flex:0 0 auto;display:block;text-align:left;border:1px solid var(--line);border-left:4px solid var(--info);background:var(--card);border-radius:7px;padding:10px;cursor:pointer;color:var(--ink);outline:none}}
.finding-card.warning{{border-left-color:var(--warning)}} .finding-card.error{{border-left-color:var(--error)}} .finding-card:hover,.finding-card.active{{box-shadow:0 0 0 2px #528bff;background:#253550}}
.finding-card[data-status='confirmed']{{opacity:.82;border-right:5px solid #039855}} .finding-card[data-status='dismissed']{{opacity:.58;border-right:5px solid #98a2b3}} .finding-card[data-status='legal-review']{{border-right:5px solid #7a5af8}}
.finding-top{{display:flex;gap:8px;align-items:center;color:var(--muted);font-size:11px;margin-bottom:7px}} .finding-top span:last-child{{margin-left:auto}} .pill{{border-radius:10px;padding:2px 7px;color:#101828;background:var(--info)}} .error .pill{{background:var(--error)}} .warning .pill{{background:var(--warning)}} .review-status{{padding:1px 6px;border-radius:8px;background:#344054;color:#d0d5dd}}
.finding-card strong{{display:block;font-size:13px;line-height:1.35}} .finding-card small{{display:block;color:var(--muted);margin-top:6px}} .finding-evidence{{display:none;margin-top:9px;font-size:12px;line-height:1.45;border-top:1px solid var(--line);padding-top:8px}} .finding-card.active .finding-evidence{{display:block}}
.review-actions{{display:flex;gap:6px;flex-wrap:wrap;margin-top:10px}} .review-actions button{{border:1px solid #475467;border-radius:5px;padding:5px 8px;background:#101828;color:var(--ink);cursor:pointer;font-size:11px}} .review-actions button:hover{{background:#344054}}
.document-preview{{display:none;max-width:900px;margin:0 auto}} .document-preview.active{{display:block}} .document-preview>header{{display:flex;justify-content:space-between;gap:18px;margin-bottom:10px;color:var(--muted);font-size:12px}} .document-preview>header strong{{color:var(--ink)}}
.paper{{background:#fff!important;color:var(--paper-ink)!important;min-height:1050px;padding:64px 72px;box-shadow:0 4px 24px #000a;border-radius:2px;font-family:Arial,sans-serif;font-size:13px;line-height:1.55;color-scheme:light}}
.doc-block{{position:relative;padding:2px 6px;margin:2px -6px;border-radius:2px;white-space:pre-wrap}} .doc-block.has-issues{{padding-right:46px;cursor:pointer}} .doc-block.heading{{font-size:16px;font-weight:700;margin-top:19px}} .doc-block.table-cell{{border-left:2px solid #d7dce5;padding-left:10px}}
.doc-block.info{{background:#dbeafe}} .doc-block.warning{{background:#fef0c7}} .doc-block.error{{background:#fee4e2}} .doc-block.focus{{outline:3px solid #528bff;scroll-margin-top:30px}}
.issue-markers{{position:absolute;right:4px;top:2px;display:flex;flex-direction:column;gap:3px;z-index:1}} .issue-marker{{width:30px;height:20px;border:0;border-radius:10px;background:#175cd3;color:white;font:10px/20px Segoe UI;cursor:pointer;padding:0}} .issue-marker.warning{{background:#b54708}} .issue-marker.error{{background:#b42318}} .issue-marker:hover{{outline:2px solid #344054}}
@media(max-width:1050px){{.paper{{padding:42px 34px}}.preview-pane{{padding:14px}}.topbar{{padding-left:14px;gap:14px}}}}
@media(prefers-color-scheme:light){{.paper{{background:#fff!important;color:#202632!important}}}}
</style>
</head>
<body>
<header class="topbar"><div><h1>Legal Document Review</h1><p>Generated {html.escape(result.generated_at)} \u00b7 local deterministic review aid</p></div>
<div class="stat"><b>{summary['documents']}</b><br>documents</div><div class="stat"><b>{summary['findings']}</b><br>findings</div>
<div class="stat"><b>{summary['by_severity'].get('error', 0)}</b><br>errors</div><div class="stat"><b>{summary['by_severity'].get('warning', 0)}</b><br>warnings</div></header>
<main class="workspace"><section class="preview-pane">{''.join(preview_documents)}</section>
<aside class="review-pane"><div class="filters"><input id="search" placeholder="Search findings"><select id="severity"><option value="">All severities</option><option>error</option><option>warning</option><option>info</option></select>
<select id="status"><option value="">All review statuses</option><option value="open">Open</option><option value="confirmed">Confirmed</option><option value="legal-review">Needs legal review</option><option value="dismissed">Dismissed</option></select>
<select id="category"><option value="">All categories</option>{categories}</select><button id="download-decisions" type="button">Download review decisions</button></div><div id="findings" class="findings">{''.join(cards)}</div></aside></main>
<script>
const cards=[...document.querySelectorAll('.finding-card')], docs=[...document.querySelectorAll('.document-preview')], previewPane=document.querySelector('.preview-pane'), findingsPane=document.querySelector('.findings');
const storageKey='legal-review-decisions:{project_key}';
let decisions={{}};
try{{decisions=JSON.parse(localStorage.getItem(storageKey)||'{{}}');}}catch(error){{decisions={{}};}}
function showDocument(id){{docs.forEach(d=>d.classList.toggle('active',d.id===id));}}
function scrollPaneToElement(pane,element,behavior='smooth'){{
 const paneRect=pane.getBoundingClientRect(),elementRect=element.getBoundingClientRect();
 pane.scrollTo({{top:pane.scrollTop+elementRect.top-paneRect.top-(pane.clientHeight/2)+(elementRect.height/2),behavior}});
}}
function selectCard(card,scrollPreview=true,scrollSidebar=false){{
 cards.forEach(c=>c.classList.remove('active')); document.querySelectorAll('.doc-block.focus').forEach(b=>b.classList.remove('focus'));
 card.classList.add('active'); showDocument(card.dataset.doc);
 if(scrollSidebar)scrollPaneToElement(findingsPane,card);
 if(card.dataset.anchor){{requestAnimationFrame(()=>{{const block=document.getElementById(card.dataset.anchor);if(block){{block.classList.add('focus');if(scrollPreview)scrollPaneToElement(previewPane,block);}}}});}}
}}
function selectFindingById(id,fromDocument=false){{
 const card=cards.find(item=>item.dataset.findingId===String(id));if(!card)return;
 if(getComputedStyle(card).display==='none'){{document.getElementById('search').value='';document.getElementById('severity').value='';document.getElementById('category').value='';document.getElementById('status').value='';filterRows();}}
 selectCard(card,!fromDocument,true);
}}
function setDecision(card,status,persist=true){{
 card.dataset.status=status; card.querySelector('.review-status').textContent=status.replace('-',' ');
 if(status==='open')delete decisions[card.dataset.findingId];else decisions[card.dataset.findingId]={{status,updated_at:new Date().toISOString()}};
 if(persist)localStorage.setItem(storageKey,JSON.stringify(decisions));
 filterRows();
}}
cards.forEach(card=>{{
 const saved=decisions[card.dataset.findingId];if(saved)setDecision(card,saved.status,false);
 card.addEventListener('click',()=>selectCard(card,true,false));
 card.addEventListener('keydown',event=>{{if(event.key==='Enter'||event.key===' '){{event.preventDefault();selectCard(card);}}}});
 card.querySelectorAll('[data-decision]').forEach(button=>button.addEventListener('click',event=>{{event.stopPropagation();setDecision(card,button.dataset.decision);}}));
}});
document.querySelectorAll('.issue-marker').forEach(marker=>marker.addEventListener('click',event=>{{event.stopPropagation();selectFindingById(marker.dataset.findingId,true);}}));
document.querySelectorAll('.doc-block.has-issues').forEach(block=>block.addEventListener('click',event=>{{if(event.target.closest('.issue-marker'))return;const ids=block.dataset.findingIds.split(',').filter(Boolean);if(ids.length===1)selectFindingById(ids[0],true);}}));
function filterRows(){{
 const q=document.getElementById('search').value.toLowerCase(), s=document.getElementById('severity').value, cat=document.getElementById('category').value, status=document.getElementById('status').value;
 cards.forEach(card=>card.style.display=(!q||card.dataset.search.includes(q))&&(!s||card.dataset.severity===s)&&(!cat||card.dataset.category===cat)&&(!status||card.dataset.status===status)?'':'none');
}}
document.getElementById('search').addEventListener('input',filterRows);
document.getElementById('severity').addEventListener('change',filterRows);
document.getElementById('category').addEventListener('change',filterRows);
document.getElementById('status').addEventListener('change',filterRows);
findingsPane.addEventListener('wheel',event=>{{if(findingsPane.scrollHeight>findingsPane.clientHeight){{event.preventDefault();findingsPane.scrollTop+=event.deltaY;}}}},{{passive:false}});
document.getElementById('download-decisions').addEventListener('click',()=>{{
 const reviewed=cards.filter(card=>card.dataset.status!=='open').map(card=>({{finding_id:Number(card.dataset.findingId),status:card.dataset.status,severity:card.dataset.severity,category:card.dataset.category,message:card.querySelector('strong').textContent,document:card.querySelector('small').textContent}}));
 const blob=new Blob([JSON.stringify({{schema_version:'1.0',project_key:'{project_key}',exported_at:new Date().toISOString(),decisions:reviewed}},null,2)],{{type:'application/json'}});
 const link=document.createElement('a');link.href=URL.createObjectURL(blob);link.download='legal-review-decisions.json';link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000);
}});
if(cards.length)selectCard(cards[0],true,false);else if(docs.length)showDocument(docs[0].id);
</script></body></html>"""
    target.write_text(body, encoding="utf-8")
    return target


def write_report_bundle(result: AnalysisResult, directory: str | Path) -> tuple[Path, Path, list[Path]]:
    output = Path(directory)
    output.mkdir(parents=True, exist_ok=True)
    return (
        write_html(result, output / "legal-review.html"),
        write_json(result, output / "legal-review.json"),
        write_reviewed_documents(result, output),
    )
