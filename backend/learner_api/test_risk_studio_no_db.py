import copy
import json
from unittest.mock import patch
from django.test import SimpleTestCase

from .risk_studio import CATALOGUE, RISK_MODULES, risk_studio_fields, risk_reading_relationships
from .weekly_poster import poster_fields
from .weekly_presentation import weekly_presentation


class RiskStudioTests(SimpleTestCase):
    def test_reuploaded_poster_keeps_its_weekly_cover_without_the_imported_filename(self):
        module = 'MOD-20260916132543446957B40D238B7516'
        component = 'ASSIGNED-POSTER'
        data = dict(masterstudyCourseId=121603, masterstudySectionId=3386,
                    masterstudyMaterialId=34954, teachingWeek=6)
        url = f'/curriculum_api/curriculum/uploads/{module}/{component}/Risk-Week-06-Poster-20261217.pdf'
        row = dict(id=component, type='reading', title='Weekly poster', module_catalogue_id=module,
                   week_id='W6', presentation=data, poster_resources={
                       'uploadSource': 'Device upload', 'uploadedFileUrl': url,
                       'resourceUrl': 'https://example.test/obsolete.pdf'})
        original = copy.deepcopy(row)
        with patch('learner_api.weekly_presentation.canonical_learning.query',
                   side_effect=lambda *_: [copy.deepcopy(row)]):
            result = weekly_presentation(module, 'W6', [component], studio=True)
            self.assertEqual(result[component]['studio'].get('poster'), {'url': url, 'version': None})
            self.assertEqual(weekly_presentation(module, 'W6', [component]), {component: {}})
            self.assertEqual(weekly_presentation(module, 'W6', ['OTHER'], studio=True), {})
        self.assertEqual(row, original)

    def test_reuploaded_poster_requires_verified_role_and_its_own_upload_scope(self):
        module = 'MOD-20260916132543446957B40D238B7516'
        data = dict(masterstudyCourseId=121603, masterstudySectionId=3386,
                    masterstudyMaterialId=34954, teachingWeek=6)
        metadata = {'studio': risk_studio_fields(module, data)}
        prefix = f'/curriculum_api/curriculum/uploads/{module}/ASSIGNED'
        for url in (f'{prefix}/../OTHER/poster.pdf', f'{prefix}/nested/poster.pdf',
                    f'{prefix}/image.png', f'{prefix.replace("ASSIGNED", "OTHER")}/poster.pdf',
                    f'{prefix.replace(module, "OTHER-MODULE")}/poster.pdf',
                    f'https://example.test{prefix}/poster.pdf'):
            with self.subTest(url=url):
                self.assertEqual(poster_fields(module, 'W6', 'ASSIGNED', metadata, {'resourceUrl': url}), {})
        url = f'{prefix}/replacement.pdf'
        for changes in ({'masterstudyMaterialId': 34959}, {'masterstudySectionId': 3387},
                        {'masterstudyCourseId': 1}, {'teachingWeek': 5}, {'pointNumber': 1}):
            with self.subTest(changes=changes):
                self.assertEqual(poster_fields(module, 'W6', 'ASSIGNED', {
                    'studio': risk_studio_fields(module, {**data, **changes})}, {'resourceUrl': url}), {})

    def test_all_four_versions_and_fourteen_teaching_weeks(self):
        self.assertEqual(len(RISK_MODULES), 4)
        self.assertEqual(len(CATALOGUE['weekly']), 70)
        for module in RISK_MODULES:
            for material, source in CATALOGUE['weekly'].items():
                data = dict(masterstudyCourseId=121603, masterstudySectionId=source['sectionId'],
                            masterstudyMaterialId=int(material), teachingWeek=source['teachingWeek'])
                for legacy in (data, json.dumps(data), json.dumps(json.dumps(data))):
                    result = risk_studio_fields(module, {'legacySettings': legacy})
                    self.assertEqual(result['weeklyRole'], source['role'])
                    if source['role'] == 'poster':
                        url = '/curriculum_api/curriculum/uploads/_wordpress_files/' + 'a'*64 + '/prefix-' + source['filename']
                        self.assertEqual(poster_fields(module, 'W', 'ASSIGNED', {'studio': result}, {'resourceUrl': url})['url'], url)
                        self.assertEqual(poster_fields(module, 'W', 'ASSIGNED', {'studio': result}, {'resourceUrl': 'https://example.test/other.pdf'}), {})

    def test_role_needs_source_identity_and_never_guesses_from_point_or_title(self):
        module = next(iter(RISK_MODULES))
        data = dict(masterstudyCourseId=121603, masterstudySectionId=3342, masterstudyMaterialId=34764, teachingWeek=1)
        for changes in ({'masterstudyCourseId': 1}, {'masterstudySectionId': 3343}, {'masterstudyMaterialId': 1},
                        {'teachingWeek': 2}, {'teachingWeek': True}, {'pointNumber': 1}, {'pointNumber': '1'},
                        {'source_content_type': 'point_reading'}):
            self.assertNotIn('weeklyRole', risk_studio_fields(module, {**data, **changes}))
        self.assertEqual(risk_studio_fields('OTHER', data), {})
        self.assertEqual(risk_studio_fields(module, {'title': 'PowerPoint of the Week'}), {})
        self.assertEqual(risk_studio_fields(module, {'legacySettings': '{broken'}), {})

    def test_guidance_uses_verified_source_section_not_point_number(self):
        module = next(iter(RISK_MODULES))
        result = risk_studio_fields(module, dict(navigationOnly=True, sourceSectionId=3343, teachingWeek=1, pointNumber=99))
        self.assertEqual(result['sectionKind'], 'point')
        self.assertEqual(result['sectionTitle'], 'Week 01 | 01 - Risk and objectives')
        self.assertEqual(risk_studio_fields(module, dict(navigationOnly=True, sourceSectionId=99999, teachingWeek=1)), {})

    def test_copy_references_resolve_only_to_unique_assigned_readings(self):
        module = next(iter(RISK_MODULES))
        ref, (section, material, week) = next(iter(CATALOGUE['readingAliases'].items()))
        def row(cid, kind, data, physical_week='W'):
            return dict(id=cid, type=kind, module_catalogue_id=module, week_id=physical_week, presentation=data)
        reading = row('LOCAL', 'reading', dict(masterstudyCourseId=121603, masterstudySectionId=section, masterstudyMaterialId=material, teachingWeek=week))
        audio = row('AUDIO', 'podcast', {'sourceReadingComponentIds': [ref]})
        rows = [reading, audio]; original = copy.deepcopy(rows)
        self.assertEqual(risk_reading_relationships(rows, module, 'W')['AUDIO']['readingIds'], ['LOCAL'])
        self.assertEqual(rows, original)
        self.assertEqual(risk_reading_relationships(rows, 'OTHER', 'W'), {})
        for candidates in ([audio], [audio, {**reading, 'week_id': 'OTHER'}], [audio, reading, {**reading, 'id': 'DUPLICATE'}],
                           [audio, {**reading, 'presentation': {**reading['presentation'], 'navigationOnly': True}}]):
            self.assertEqual(risk_reading_relationships(candidates, module, 'W')['AUDIO']['readingIds'], [])
        cleared = {**audio, 'presentation': {'sourceReadingComponentIds': []}}
        self.assertEqual(risk_reading_relationships([reading, cleared], module, 'W')['AUDIO']['readingIds'], [])

    def test_studio_projection_preserves_tab_and_assignment_boundary(self):
        module = next(iter(RISK_MODULES))
        data = dict(masterstudyCourseId=121603, masterstudySectionId=3342, masterstudyMaterialId=34764, teachingWeek=1)
        rows = [dict(id=cid, type='powerpoint', title='Inconsistent source title', module_catalogue_id=module, week_id='W', presentation=data) for cid in ('ASSIGNED', 'UNASSIGNED')]
        with patch('learner_api.weekly_presentation.canonical_learning.query', return_value=rows) as query:
            tab = weekly_presentation(module, 'W', ['ASSIGNED'])
            self.assertNotIn('masterstudySectionId', query.call_args.args[0])
            studio = weekly_presentation(module, 'W', ['ASSIGNED'], studio=True)
        self.assertEqual(tab, {'ASSIGNED': {}})
        self.assertEqual(set(studio), {'ASSIGNED'})
        self.assertEqual(studio['ASSIGNED']['studio']['weeklyRole'], 'teaching_slides')

    def test_every_reviewed_copy_alias_including_weekly_chapters(self):
        module = next(iter(RISK_MODULES))
        for ref, (section, material, week) in CATALOGUE['readingAliases'].items():
            rows = [dict(id='LOCAL', type='reading', module_catalogue_id=module, week_id='W', presentation={
                'masterstudyCourseId': 121603, 'masterstudySectionId': section, 'masterstudyMaterialId': material, 'teachingWeek': week}),
                dict(id='AUDIO', type='podcast', module_catalogue_id=module, week_id='W', presentation={'sourceReadingComponentIds': [ref]})]
            with self.subTest(reference=ref):
                self.assertEqual(risk_reading_relationships(rows, module, 'W')['AUDIO']['readingIds'], ['LOCAL'])
