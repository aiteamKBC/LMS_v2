"""Evidence-derived Production Free classification for read-only audit queries.

No schema is installed. Course identities come from the retained reader;
an absent component identity remains absent, rather than inventing a component.
Mixed main/Free source placements stay main, matching the retained reader.
"""
from collections import defaultdict
import ast
from pathlib import Path
import subprocess
from psycopg import sql

def install(db, gateway):
    from learner_api import canonical_learning
    root=Path(__file__).resolve().parents[3]
    source=subprocess.check_output(['git','show','96c3c9c7e99421e8d4954c00e3d8a069b64b2c72:backend/learner_api/my_learning.py'],cwd=root,text=True)
    tree=ast.parse(source)
    constant=next(n for n in tree.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='HISTORICAL_FREE_COURSE_DISPLAY_IDS' for t in n.targets))
    function=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='historical_free_course_ids')
    scope={'canonical':canonical_learning,'HISTORICAL_FREE_COURSE_DISPLAY_IDS':ast.literal_eval(constant.value)}
    exec(compile(ast.Module(body=[function],type_ignores=[]),'<retained-free-classification>','exec'),scope)
    rows=db.execute('''SELECT DISTINCT p.learner_id,s.canonical_progress_id id,s.source_course_ref,
        p.module_ref,p.week_ref,p.component_ref,p.curriculum_component_ref
        FROM "Learner".learner_activity_sources s
        JOIN "Learner".learner_progress_entries p ON p.id=s.canonical_progress_id AND p.learner_id=s.learner_id
        WHERE s.deleted_at IS NULL AND p.deleted_at IS NULL AND s.source_course_ref IS NOT NULL
        UNION SELECT DISTINCT p.learner_id,l.progress_id,h.source_course_ref,p.module_ref,p.week_ref,p.component_ref,p.curriculum_component_ref
        FROM "Learner".learner_progress_historical_components l
        JOIN curriculum.historical_components h ON h.id=l.historical_component_ref
        JOIN "Learner".learner_progress_entries p ON p.id=l.progress_id
        WHERE h.source_system='old_lms' AND h.source_course_ref IS NOT NULL AND p.deleted_at IS NULL''').fetchall()
    modules=defaultdict(set)
    refs=defaultdict(set)
    owners={}
    for r in rows:
        modules[(r['learner_id'],str(r['source_course_ref']))].add(r['module_ref'])
        refs[r['id']].add(str(r['source_course_ref']))
        owners[r['id']]=r['learner_id']
    cards=[dict(id='legacy:'+ref,source='legacy',moduleId=None) for ref in sorted({ref for owner,ref in modules})]
    base_mapping={key.removeprefix('legacy:'):value for key,value in scope['historical_free_course_ids'](cards).items()}
    mapping=defaultdict(dict)
    for (owner,ref),ms in modules.items():
        if ref in base_mapping:
            mapping[owner][ref]=base_mapping[ref]
        if len(ms)==1:
            fallback=scope['HISTORICAL_FREE_COURSE_DISPLAY_IDS'].get(('legacy:'+ref,next(iter(ms))))
            if fallback: mapping[owner].setdefault(ref,fallback)
    native=db.execute('''SELECT p.id,f.id free_course_ref,c.id free_component_ref
        FROM "Learner".learner_progress_entries p
        JOIN curriculum.modules m ON m.module_catalogue_id IN (p.module_ref,p.week_ref) AND m.source_type='free_course'
        JOIN curriculum.free_courses f ON f.id=m.module_catalogue_id
        LEFT JOIN curriculum.free_programme_components c ON c.id=coalesce(p.curriculum_component_ref,p.component_ref)
        WHERE p.deleted_at IS NULL''').fetchall()
    resolved={r['id']:(r['free_course_ref'],r['free_component_ref']) for r in native}
    ambiguous=[]
    for progress_id,courses in refs.items():
        scoped=mapping[owners[progress_id]]
        if courses and courses<=scoped.keys():
            identities={scoped[c] for c in courses}
            if len(identities)!=1:
                ambiguous.append(progress_id)
            elif progress_id not in resolved:
                resolved[progress_id]=(next(iter(identities)),None)
    if ambiguous:
        raise RuntimeError('Multiple Free Course identities for '+str(len(ambiguous))+' progress rows; comparison withheld')
    if not resolved:
        raise RuntimeError('No evidence-derived Free partition; refuse empty fallback')
    values=sql.SQL(',').join(sql.SQL('({},{},{})').format(sql.Literal(i),sql.Literal(c),sql.Literal(k)) for i,(c,k) in sorted(resolved.items())).as_string(db)
    relation='''(SELECT original.*,identity.free_course_ref,identity.free_component_ref
        FROM "Learner".learner_progress_entries original
        LEFT JOIN (VALUES '''+values+''') identity(id,free_course_ref,free_component_ref) ON identity.id=original.id)'''
    execute=gateway.execute
    def compatible(statement,params=None):
        text=str(statement)
        if '"Learner".learner_progress_entries' in text:
            text=text.replace('"Learner".learner_progress_entries',relation)
        return execute(text,params)
    gateway.execute=compatible
    return dict(rule='Existing historical_free_course_ids plus explicit native Free module identity; mixed placements retained main',
        mapped_progress=len(resolved),mapped_source_courses=len(mapping),fabricated_identities=0,
        unresolved_component_identity=sum(k is None for c,k in resolved.values()),
        identity_by_progress=resolved)
