from unittest.mock import patch
from django.test import SimpleTestCase
from .weekly_poster import poster_fields, weekly_cover_fields
from .weekly_presentation import weekly_presentation

URL = '/curriculum_api/curriculum/uploads/_wordpress_files/' + 'a' * 64 + '/poster.pdf'


class WeeklyPosterTests(SimpleTestCase):
    def test_decorative_cover_requires_exact_scope_and_safe_document(self):
        cover = dict(moduleId='M', weekId='W', title='Reading Week', url=URL)
        settings = {'studioWeekCover': cover, 'resourceUrl': 'https://example.test/reading.pdf'}
        self.assertEqual(weekly_cover_fields('M', 'W', settings),
                         dict(url=URL, version='a' * 64, title='Reading Week'))
        for module, week in [('OTHER', 'W'), ('M', 'OTHER')]:
            self.assertEqual(weekly_cover_fields(module, week, settings), {})
        for url in ('javascript:alert(1)', '/private/file.pdf', 'https://example.test/file.png'):
            self.assertEqual(weekly_cover_fields('M', 'W', {'studioWeekCover': {**cover, 'url': url}}), {})
        self.assertEqual(poster_fields('M', 'W', 'READ', {}, settings), {})

    def test_cover_projection_keeps_reading_identity_and_tab_contract(self):
        rows = [dict(id='READ', title='Reading Material 1', type='reading',
                     module_catalogue_id='M', week_id='W', presentation={
                         'studioWeekCover': dict(moduleId='M', weekId='W', title='Reading Week', url=URL)},
                     poster_resources={'resourceUrl': ''})]
        with patch('learner_api.weekly_presentation.canonical_learning.query', return_value=rows) as query:
            result = weekly_presentation('M', 'W', ['READ'], studio=True)
            self.assertEqual(result['READ'], {'studio': {'weeklyCover': {
                'url': URL, 'version': 'a' * 64, 'title': 'Reading Week'}}})
            self.assertEqual(query.call_count, 1)
            self.assertEqual(weekly_presentation('M', 'W', ['READ']), {'READ': {}})
            self.assertNotIn('studioWeekCover', query.call_args.args[0])
            self.assertEqual(weekly_presentation('M', 'W', ['OTHER'], studio=True), {})

    def test_explicit_role_and_canonical_uploaded_source_precedence(self):
        result = poster_fields('M', 'W', 'C', {'sourceContentType': 'poster'}, {
            'resourceUrl': 'https://example.test/obsolete.pdf', 'uploadSource': 'Upload', 'uploadedFileUrl': URL})
        self.assertEqual(result, {'url': URL, 'version': 'a' * 64})

    def test_exact_verified_risk_mapping_never_crosses_curriculum_copies(self):
        args = ('MOD-20260916132543446957B40D238B7516', 'WEEK-20260916132544534611EDW', 'COMP-202610010825092534057BF50CE2B7A2')
        self.assertEqual(poster_fields(*args, {}, {'resourceUrl': URL})['url'], URL)
        for scope in [('COPY', args[1], args[2]), (args[0], 'COPY', args[2]), (args[0], args[1], 'COPY')]:
            self.assertEqual(poster_fields(*scope, {}, {'resourceUrl': URL}), {})
        self.assertEqual(poster_fields(*args, {'sourceContentType': 'point_reading'}, {'resourceUrl': URL}), {})

    def test_no_title_guessing_no_point_resources_or_non_pdf(self):
        for metadata in ({}, {'sourceContentType': 'song'}, {'sourceContentType': 'poster', 'pointNumber': 1},
                         {'sourceContentType': 'poster', 'sourceReadingComponentIds': ['READ']}):
            self.assertEqual(poster_fields('M', 'W', 'Weekly poster', metadata, {'resourceUrl': URL}), {})
        for url in ('javascript:alert(1)', '/unapproved/file.pdf', 'https://example.test/image.png', 'https://[invalid/poster.pdf'):
            self.assertEqual(poster_fields('M', 'W', 'C', {'sourceContentType': 'poster'}, {'resourceUrl': url}), {})

    def test_unversioned_documents_do_not_receive_an_invented_version(self):
        self.assertIsNone(poster_fields('M', 'W', 'C', {'sourceContentType': 'poster'}, {'resourceUrl': 'https://example.test/poster.pdf'})['version'])

    def test_projection_only_for_assigned_ids_and_only_studio_default_parity(self):
        rows = [dict(id=id, title='Poster', presentation={'legacySettings': '{"source_content_type":"poster"}'},
                     poster_resources={'resourceUrl': URL}) for id in ('ASSIGNED', 'OTHER')]
        with patch('learner_api.weekly_presentation.canonical_learning.query', return_value=rows) as query:
            result = weekly_presentation('M', 'W', ['ASSIGNED'], studio=True)
            self.assertEqual(list(result), ['ASSIGNED'])
            self.assertEqual(result['ASSIGNED']['studio']['poster']['url'], URL)
            self.assertEqual(query.call_count, 1)
            self.assertEqual(query.call_args.args[1], ['M', 'W', ['ASSIGNED']])
            self.assertEqual(weekly_presentation('M', 'W', ['ASSIGNED']), {'ASSIGNED': {'sourceContentType': 'poster'}})
            self.assertNotIn('poster_resources', query.call_args.args[0])
