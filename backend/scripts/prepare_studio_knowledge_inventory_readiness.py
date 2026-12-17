"""Aggregate the completed hash/token evidence only; no curriculum or DB reads."""
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/'docs/frontend-features/studio-ai/hybrid-rag'


def main():
    inventory=json.loads((OUT/'inventory-evidence.json').read_text(encoding='utf-8'))
    sources=json.loads((OUT/'source-associations.json').read_text(encoding='utf-8'))
    texts=json.loads((OUT/'text-hash-manifest.json').read_text(encoding='utf-8'))
    groups={
      'authored_field_candidates_ownership_unverified':{'weekly_introduction','learning_outcomes','point_name','point_or_component_description','authored_reading'},
      'third_party_chapter_extended_review':{'book_chapter','extended_reading'},
      'media_transcript_rights_unverified':{'video_lesson_text','podcast_transcript'},
      'file_page_slide_rights_unverified':{'pdf_page','pptx_slide'}}
    result={'scope':'Completed inventory snapshot; groups are material categories, not proof of ownership or external-processing approval. Chunk sets overlap across groups; do not sum them.',
      'totals':inventory['totals'],'documents':inventory['document_summary'],'rights_groups':{}}
    for name,kinds in groups.items():
        references=[s for s in sources if s['kind'] in kinds]
        hashes={s['text_hash'] for s in references}
        chunks={c['hash']:c for h in hashes for c in texts[h]['chunks']}
        result['rights_groups'][name]=dict(section_references=len(references),unique_sections=len(hashes),unique_chunks=len(chunks),
            unique_section_tokens=sum(texts[h]['tokens'] for h in hashes),embedding_input_tokens=sum(c['tokens'] for c in chunks.values()))
    withheld=json.loads((ROOT/'backend/learner_api/studio_ai/knowledge/withheld_paths.json').read_text())
    reviewed=json.loads((OUT/'checksum-review.json').read_text())
    assert len(withheld)==25 and set(withheld)=={r['path_hash'] for r in reviewed}
    result['withheld_objects']=25
    (OUT/'readiness-inventory.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result,indent=2))


if __name__=='__main__':main()
