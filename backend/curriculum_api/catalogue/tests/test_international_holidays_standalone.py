"""Pure synthetic validation; the old implementation is a source oracle."""
import copy
import ast
import importlib.util
import hashlib
import json
from collections import defaultdict
from datetime import date
from pathlib import Path
from types import SimpleNamespace
import unittest
from curriculum_api.catalogue.domain.international_holidays import normalize_response, InvalidHolidayResponse, canonical_holiday_id


def body(**changes):
    return {'meta': {'code': 200}, 'response': {'holidays': [dict(
        name='Synthetic holiday', urlid='synthetic/day', country={'id':'SA'},
        date={'iso':'2030-02-01'}, type=['National holiday'], **changes)]}}


class InternationalValidation(unittest.TestCase):
    def test_canonical_uuid_contract_is_fixed_and_distinct_from_public_id(self):
        self.assertEqual(canonical_holiday_id('country_official','synthetic-source'), 'a5cc6f74-332b-5cf2-ae96-ce8cdeaea21b')
        public = self.normalize(body())[0]['id']
        self.assertNotEqual(canonical_holiday_id('country_official',public), public)

    def test_canonical_identity_material_is_unambiguous(self):
        pairs = [('a:b','c'),('a','b:c'),('a','c'),('a','c '),('a','日'),('a','\\u65e5')]
        self.assertEqual(len({canonical_holiday_id(*p) for p in pairs}),len(pairs))

    def test_missing_canonical_identity_is_rejected(self):
        for pair in [('', 'source'),('source',None),('source',1)]:
            with self.assertRaises(InvalidHolidayResponse): canonical_holiday_id(*pair)

    def test_new_boundaries_do_not_import_views_or_create_cycles(self):
        root=Path(__file__).resolve().parents[3]
        graph={}
        def edges(name):
            if name in graph:return graph[name]
            path=root.joinpath(*name.split('.')).with_suffix('.py');package=name.rsplit('.',1)[0]
            if not path.exists():path=root.joinpath(*name.split('.'),'__init__.py');package=name
            graph[name]=set()
            if not path.exists():return graph[name]
            for node in ast.walk(ast.parse(path.read_text(encoding='utf-8-sig'))):
                if isinstance(node,ast.Import):targets=[a.name for a in node.names]
                elif isinstance(node,ast.ImportFrom):
                    base=importlib.util.resolve_name('.'*node.level+(node.module or ''),package) if node.level else node.module or ''
                    targets=[base]+[base+'.'+a.name for a in node.names]
                else:continue
                graph[name].update(t for t in targets if t.startswith('curriculum_api.'))
            return graph[name]
        for suffix in ('domain.international_holidays','infrastructure.calendarific_provider','infrastructure.country_calendar_sync'):
            start='curriculum_api.catalogue.'+suffix;queue=[start];seen={start}
            while queue:
                for target in edges(queue.pop()):
                    self.assertNotIn(target,(start,'curriculum_api.views'))
                    if target not in seen:seen.add(target);queue.append(target)
        tree=ast.parse(root.joinpath('curriculum_api/catalogue/domain/international_holidays.py').read_text())
        imports=[n.module if isinstance(n,ast.ImportFrom) else a.name for n in ast.walk(tree)
                 if isinstance(n,(ast.Import,ast.ImportFrom)) for a in n.names]
        self.assertEqual(set(imports),{'hashlib','datetime','json','uuid'})

    def normalize(self, response):
        return normalize_response(response, 'SA', 2030)

    def test_actual_old_source_matches_valid_identity_and_payload(self):
        source=json.loads(Path(__file__).with_name('fixtures').joinpath('international_provider_pre3c.json').read_text())['source']
        responses = [body()]
        for changes in ({'urlid':None}, {'urlid':None,'canonical_url':'synthetic/url'},
                        {'name':' Synthetic holiday '}, {'country':{'id':'sa'}},
                        {'date':{'iso':'2030-02-01T00:00:00Z'}}):
            response=body();response['response']['holidays'][0].update(changes);responses.append(response)
        response=body()
        response['response']['holidays'].append({**copy.deepcopy(response['response']['holidays'][0]),
                                                'urlid':'other','name':' A different name '})
        responses.append(response)
        for response in responses:
            old_globals={'hashlib':hashlib,'defaultdict':defaultdict,'date':date,'CalendarUnavailable':ValueError,
                'os':SimpleNamespace(environ={'CALENDARIFIC_API_KEY':'synthetic'}),
                'requests':SimpleNamespace(get=lambda *a,**k: SimpleNamespace(status_code=200,json=lambda:response),RequestException=RuntimeError)}
            exec(compile(source,'pre3c_source_oracle','exec'),old_globals)
            self.assertEqual(self.normalize(response),old_globals['fetch_holidays']('SA',2030))

    def test_date_correction_preserves_identity(self):
        changed=body();changed['response']['holidays'][0]['date']['iso']='2030-03-02'
        self.assertEqual(self.normalize(body())[0]['id'],self.normalize(changed)[0]['id'])

    def test_name_change_has_new_identity_without_mapping(self):
        changed=body();changed['response']['holidays'][0]['name']='Different name'
        self.assertNotEqual(self.normalize(body())[0]['id'],self.normalize(changed)[0]['id'])

    def test_provider_identity_change_has_new_identity(self):
        changed=body();changed['response']['holidays'][0]['urlid']='different/id'
        self.assertNotEqual(self.normalize(body())[0]['id'],self.normalize(changed)[0]['id'])

    def test_duplicate_and_ambiguous_occurrences_rejected(self):
        for change in ({},{'date':{'iso':'2030-04-01'}}):
            response=body();response['response']['holidays'].append({**response['response']['holidays'][0],**change})
            with self.subTest(change=change),self.assertRaises(InvalidHolidayResponse):self.normalize(response)

    def test_substitute_day_sharing_urlid_is_its_own_holiday(self):
        # Calendarific reuses the urlid for observed/substitute days (EG, US).
        response=body();first=response['response']['holidays'][0]
        response['response']['holidays'].append({**first,'name':first['name']+' (substitute)','date':{'iso':'2030-04-01'}})
        rows=self.normalize(response)
        self.assertEqual(len({row['id'] for row in rows}),len(rows))
        self.assertIn(self.normalize(body())[0]['id'],{row['id'] for row in rows})

    def test_malformed_envelope_rejected(self):
        for value in (None,[],{}, {'meta':None}, {'meta':{'code':500}}, {'meta':{'code':200},'response':[]}):
            with self.subTest(value=value),self.assertRaises(InvalidHolidayResponse):self.normalize(value)

    def test_invalid_types_rejected(self):
        for value in (None,'National holiday',{},[],[None]):
            response=body();response['response']['holidays'][0]['type']=value
            with self.subTest(value=value),self.assertRaises(InvalidHolidayResponse):self.normalize(response)

    def test_invalid_dates_and_year_rejected(self):
        for value in (None,{}, {'iso':None},{'iso':'2031-02-01'},{'iso':'2030-02-30'},{'iso':'2030-02-01garbage'}):
            response=body();response['response']['holidays'][0]['date']=value
            with self.subTest(value=value),self.assertRaises(InvalidHolidayResponse):self.normalize(response)

    def test_wrong_country_rejected(self):
        for value in ({'id':'US'},'SA',{},None):
            response=body();response['response']['holidays'][0]['country']=value
            with self.subTest(value=value),self.assertRaises(InvalidHolidayResponse):self.normalize(response)
        response=body();response['response']['holidays'][0].pop('country')
        with self.assertRaises(InvalidHolidayResponse):self.normalize(response)

    def test_empty_and_observances_only_rejected(self):
        for items in ([],[{'name':'Synthetic','date':{'iso':'2030-02-01'},'type':['Observance']}]):
            response=body();response['response']['holidays']=items
            with self.subTest(items=items),self.assertRaises(InvalidHolidayResponse):self.normalize(response)

    def test_inputs_immutable_and_order_stable(self):
        response=body();response['response']['holidays'].append({**copy.deepcopy(response['response']['holidays'][0]),'urlid':'another','name':'A'})
        before=copy.deepcopy(response);result=self.normalize(response)
        self.assertEqual(response,before)
        response['response']['holidays'].reverse()
        self.assertEqual(self.normalize(response),result)

    def test_no_canonical_identity_or_completeness_fabricated(self):
        row=self.normalize(body())[0]
        self.assertEqual(set(row),{'id','label','startDate','endDate','source','country','type'})
