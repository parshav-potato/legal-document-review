from __future__ import annotations

import html
import json
from pathlib import Path

from .models import MappingResult


def mapping_to_dict(result: MappingResult) -> dict:
    return {
        "schema_version": result.version,
        "generated_at": result.generated_at,
        "summary": result.summary(),
        "document": {
            "name": result.document.name,
            "path": str(result.document.path),
            "role": result.document.role,
            "sha256": result.document.sha256,
            "metadata": result.document.metadata,
        },
        "source_text": result.source_text,
        "mappings": [mapping.to_dict() for mapping in result.mappings],
    }


def write_mapping_json(result: MappingResult, path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(mapping_to_dict(result), indent=2, ensure_ascii=False), encoding="utf-8")
    return target


def write_mapping_html(result: MappingResult, path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    summary = result.summary()
    block_mappings: dict[str, list[tuple[int, str]]] = {}
    for mapping_index, mapping in enumerate(result.mappings):
        if not mapping.matches:
            continue
        for block_id in mapping.matches[0].block_ids:
            block_mappings.setdefault(block_id, []).append((mapping_index, mapping.status))

    rendered_blocks = []
    last_part = ""
    for block in result.document.blocks:
        if block.location.part != "document" and not block.location.part.startswith("page "):
            continue
        if block.location.part != last_part and block.location.part.startswith("page "):
            rendered_blocks.append(f"<h3 class='page-label'>{html.escape(block.location.part.title())}</h3>")
            last_part = block.location.part
        linked = block_mappings.get(block.id, [])
        classes = ["doc-block"]
        if linked:
            classes.extend(("has-maps", linked[0][1]))
        if block.style.casefold().startswith("heading"):
            classes.append("heading")
        markers = "".join(
            f"<button class='map-marker {status}' data-map-id='{index}' title='Open concept {index + 1}'>{index + 1}</button>"
            for index, status in linked
        )
        rendered_blocks.append(
            f"<div id='block-{html.escape(block.id)}' class='{' '.join(classes)}' "
            f"data-map-ids='{','.join(str(index) for index, _ in linked)}'>"
            f"<span class='markers'>{markers}</span>{html.escape(block.text)}</div>"
        )

    cards = []
    for index, mapping in enumerate(result.mappings):
        top_match = mapping.matches[0] if mapping.matches else None
        anchor = top_match.block_ids[0] if top_match and top_match.block_ids else ""
        alternatives = ""
        if mapping.matches:
            match_sections = []
            for match_index, match in enumerate(mapping.matches):
                differences = "".join(f"<li>{html.escape(item)}</li>" for item in match.differences)
                match_sections.append(
                    f"<div class='candidate{' primary' if match_index == 0 else ''}'>"
                    f"<b>{'Best match' if match_index == 0 else 'Alternative'}"
                    f"{' · clause ' + html.escape(match.clause) if match.clause else ''} · {match.score:.0%}</b>"
                    f"<small>{html.escape(match.location)}</small><p>{html.escape(match.excerpt)}</p>"
                    f"{'<ul>' + differences + '</ul>' if differences else ''}</div>"
                )
            alternatives = "".join(match_sections)
        else:
            alternatives = "<div class='candidate empty'>No sufficiently similar passage was found.</div>"
        cards.append(
            f"<article class='map-card {mapping.status}' tabindex='0' data-map-id='{index}' "
            f"data-status='{mapping.status}' data-anchor='{html.escape(anchor)}' "
            f"data-search='{html.escape((mapping.concept.label + ' ' + mapping.concept.text + ' ' + alternatives).casefold(), quote=True)}'>"
            f"<div class='card-top'><span class='pill'>{html.escape(mapping.status)}</span>"
            f"<span>{mapping.confidence:.0%} confidence</span></div>"
            f"<strong>{html.escape(mapping.concept.label)}</strong>"
            f"<p class='source-concept'>{html.escape(mapping.concept.text)}</p>"
            f"<div class='matches'>{alternatives}</div></article>"
        )

    body = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="dark"><title>Legal Concept Mapping</title>
<style>
:root{{color-scheme:dark;--bg:#0f172a;--panel:#182230;--card:#1f2937;--ink:#f2f4f7;--paper-ink:#202632;--muted:#98a2b3;--line:#344054;--mapped:#32d583;--partial:#fdb022;--missing:#f97066}}
*{{box-sizing:border-box}} html,body{{margin:0;background:var(--bg);color:var(--ink);font-family:Segoe UI,Arial,sans-serif;overflow:hidden}}
.topbar{{height:88px;background:#0b1220;color:white;padding:14px 22px;display:flex;align-items:center;gap:24px;border-bottom:1px solid #344054}} h1{{font-size:20px;margin:0}} .topbar p{{font-size:12px;color:#cbd5e1;margin:4px 0 0}} .stat b{{font-size:19px}} .stat{{font-size:12px;color:#e2e8f0}}
.workspace{{position:fixed;inset:88px 0 0;display:grid;grid-template-columns:minmax(0,1fr) clamp(380px,42vw,520px);min-height:0}}
.document-pane{{overflow-y:auto;padding:22px;min-height:0;background:var(--bg)}} .paper{{max-width:900px;margin:auto;background:#fff!important;color:var(--paper-ink)!important;padding:58px 66px;min-height:1000px;box-shadow:0 4px 24px #000a;font:13px/1.55 Arial,sans-serif;color-scheme:light}}
.doc-block{{position:relative;white-space:pre-wrap;padding:3px 8px;margin:2px -8px;border-radius:3px}} .doc-block.heading{{font-weight:700;font-size:16px;margin-top:18px}} .doc-block.has-maps{{padding-right:44px;cursor:pointer}} .doc-block.mapped{{background:#d1fadf}} .doc-block.partial{{background:#fef0c7}} .doc-block.focus{{outline:3px solid #528bff;scroll-margin-top:30px}}
.markers{{position:absolute;right:4px;top:2px;display:flex;gap:3px;flex-wrap:wrap;justify-content:flex-end}} .map-marker{{border:0;border-radius:10px;color:#101828;width:28px;height:20px;cursor:pointer;background:#32d583}} .map-marker.partial{{background:#fdb022}} .page-label{{border-bottom:1px solid #d0d5dd;padding-top:18px}}
.mapping-pane{{background:var(--panel);border-left:1px solid var(--line);display:grid;grid-template-rows:auto minmax(0,1fr);min-height:0}} .filters{{display:grid;grid-template-columns:1fr 150px;gap:8px;padding:12px;border-bottom:1px solid var(--line)}} input,select{{padding:9px;border:1px solid #475467;border-radius:6px;background:#101828;color:var(--ink)}}
.cards{{overflow-y:scroll!important;min-height:0;padding:10px;display:flex;flex-direction:column;gap:9px;scrollbar-gutter:stable}} .cards::-webkit-scrollbar{{width:14px}} .cards::-webkit-scrollbar-track{{background:#101828}} .cards::-webkit-scrollbar-thumb{{background:#667085;border:3px solid #101828;border-radius:9px}}
.map-card{{flex:0 0 auto;border:1px solid var(--line);border-left:5px solid var(--mapped);border-radius:7px;padding:11px;background:var(--card);cursor:pointer}} .map-card.partial{{border-left-color:var(--partial)}} .map-card.not-mapped{{border-left-color:var(--missing)}} .map-card.active{{box-shadow:0 0 0 2px #528bff;background:#253550}} .card-top{{display:flex;justify-content:space-between;color:var(--muted);font-size:11px;margin-bottom:7px}} .pill{{background:var(--mapped);color:#101828;border-radius:10px;padding:2px 8px}} .partial .pill{{background:var(--partial)}} .not-mapped .pill{{background:var(--missing)}}
.source-concept{{font-size:12px;line-height:1.45;color:#d0d5dd}} .matches{{display:none;border-top:1px solid var(--line);margin-top:9px;padding-top:8px}} .map-card.active .matches{{display:block}} .candidate{{font-size:12px;background:#101828;border:1px solid #344054;border-radius:5px;padding:8px;margin-top:7px}} .candidate.primary{{background:#172554;border-color:#365b9d}} .candidate small{{display:block;color:var(--muted);margin:3px 0}} .candidate p{{margin:6px 0;line-height:1.4}} .candidate ul{{margin:6px 0 0;padding-left:18px;color:#fdb022}}
@media(max-width:1000px){{.workspace{{grid-template-columns:minmax(0,1fr) 390px}}.paper{{padding:40px 32px}}}}
</style></head><body>
<header class="topbar"><div><h1>Legal Concept Mapping</h1><p>{html.escape(result.document.name)} · generated {html.escape(result.generated_at)} · local analysis</p></div>
<div class="stat"><b>{summary['concepts']}</b><br>concepts</div><div class="stat"><b>{summary['by_status'].get('mapped', 0)}</b><br>mapped</div>
<div class="stat"><b>{summary['by_status'].get('partial', 0)}</b><br>partial</div><div class="stat"><b>{summary['by_status'].get('not-mapped', 0)}</b><br>not mapped</div></header>
<main class="workspace"><section class="document-pane"><div class="paper">{''.join(rendered_blocks)}</div></section>
<aside class="mapping-pane"><div class="filters"><input id="search" placeholder="Search concepts and evidence"><select id="status"><option value="">All statuses</option><option value="mapped">Mapped</option><option value="partial">Partial</option><option value="not-mapped">Not mapped</option></select></div>
<div class="cards">{''.join(cards)}</div></aside></main>
<script>
const cards=[...document.querySelectorAll('.map-card')],documentPane=document.querySelector('.document-pane'),cardsPane=document.querySelector('.cards');
function center(pane,element){{const p=pane.getBoundingClientRect(),e=element.getBoundingClientRect();pane.scrollTo({{top:pane.scrollTop+e.top-p.top-pane.clientHeight/2+e.height/2,behavior:'smooth'}});}}
function selectCard(card,scrollDocument=true,scrollCard=false){{cards.forEach(item=>item.classList.remove('active'));document.querySelectorAll('.doc-block.focus').forEach(item=>item.classList.remove('focus'));card.classList.add('active');if(scrollCard)center(cardsPane,card);if(card.dataset.anchor){{const block=document.getElementById('block-'+card.dataset.anchor);if(block){{block.classList.add('focus');if(scrollDocument)center(documentPane,block);}}}}}}
function selectById(id,fromDocument=false){{const card=cards.find(item=>item.dataset.mapId===String(id));if(card)selectCard(card,!fromDocument,true);}}
cards.forEach(card=>{{card.addEventListener('click',()=>selectCard(card));card.addEventListener('keydown',event=>{{if(event.key==='Enter'||event.key===' '){{event.preventDefault();selectCard(card);}}}});}});
document.querySelectorAll('.map-marker').forEach(marker=>marker.addEventListener('click',event=>{{event.stopPropagation();selectById(marker.dataset.mapId,true);}}));
document.querySelectorAll('.doc-block.has-maps').forEach(block=>block.addEventListener('click',event=>{{if(event.target.closest('.map-marker'))return;const ids=block.dataset.mapIds.split(',').filter(Boolean);if(ids.length)selectById(ids[0],true);}}));
function filter(){{const q=document.getElementById('search').value.toLowerCase(),status=document.getElementById('status').value;cards.forEach(card=>card.style.display=(!q||card.dataset.search.includes(q))&&(!status||card.dataset.status===status)?'':'none');}}
document.getElementById('search').addEventListener('input',filter);document.getElementById('status').addEventListener('change',filter);
cardsPane.addEventListener('wheel',event=>{{if(cardsPane.scrollHeight>cardsPane.clientHeight){{event.preventDefault();cardsPane.scrollTop+=event.deltaY;}}}},{{passive:false}});
if(cards.length)selectCard(cards[0]);
</script></body></html>"""
    target.write_text(body, encoding="utf-8")
    return target


def write_mapping_bundle(result: MappingResult, directory: str | Path) -> tuple[Path, Path]:
    output = Path(directory)
    output.mkdir(parents=True, exist_ok=True)
    return (
        write_mapping_html(result, output / "legal-concept-mapping.html"),
        write_mapping_json(result, output / "legal-concept-mapping.json"),
    )
