"""Metadata projection tests with database and network access denied by runner."""
import json
from unittest.mock import patch
from django.test import SimpleTestCase
from . import weekly_presentation as presentation


class WeeklyPresentationTests(SimpleTestCase):
    def test_existing_decoder_supports_object_native_string_and_transport_string(self):
        legacy = {'source_content_type': 'song', 'pointNumber': 2, 'sourceReadingComponentIds': ['R1']}
        for value in (legacy, json.dumps(legacy), json.dumps(json.dumps(legacy))):
            with self.subTest(value=value):
                self.assertEqual(presentation.presentation_fields({'legacySettings': value}), {
                    'sourceContentType': 'song', 'pointNumber': 2, 'sourceReadingComponentIds': ['R1']})

    def test_direct_authored_metadata_wins_and_no_type_or_title_guessing(self):
        self.assertEqual(presentation.presentation_fields({
            'source_content_type': 'podcast', 'pointNumber': 4,
            'legacySettings': json.dumps({'source_content_type': 'song', 'pointNumber': 1}),
        }), {'sourceContentType': 'podcast', 'pointNumber': 4})
        self.assertEqual(presentation.presentation_fields({'type': 'podcast', 'title': 'Song of the Week'}), {})
        self.assertEqual(presentation.presentation_fields({'legacySettings': '{bad', 'pointNumber': True,
            'sourceReadingComponentIds': [None]}), {})

    def test_query_is_limited_to_eligible_physical_ids_module_and_week(self):
        with patch.object(presentation.canonical_learning, 'query', return_value=[
            {'id': 'C1', 'presentation': json.dumps({'legacySettings': json.dumps({'source_content_type': 'chapter_reading'})})},
            {'id': 'UNASSIGNED', 'presentation': {'source_content_type': 'song'}},
        ]) as query:
            self.assertEqual(presentation.weekly_presentation('M1', 'W1', ['C1']), {'C1': {'sourceContentType': 'chapter_reading'}})
        sql, params = query.call_args.args
        self.assertEqual(params, ['M1', 'W1', ['C1']])
        self.assertIn('c.module_catalogue_id=%s AND c.week_id=%s AND c.id=ANY(%s)', sql)
        self.assertNotIn('sourceMaterialKey', sql)

    def test_empty_or_missing_scope_never_queries(self):
        with patch.object(presentation.canonical_learning, 'query') as query:
            for module, week, ids in [('M1', 'W1', []), ('', 'W1', ['C1']), ('M1', None, ['C1'])]:
                self.assertEqual(presentation.weekly_presentation(module, week, ids), {})
        query.assert_not_called()
