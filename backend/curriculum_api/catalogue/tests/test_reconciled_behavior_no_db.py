"""Behavioral coverage for the reviewed CODE-02B historical source deltas."""
from unittest.mock import MagicMock, Mock, patch

from django.test import SimpleTestCase
from pptx import Presentation
from pptx.util import Inches, Pt

from curriculum_api import ksb_mapping_placement
from curriculum_api.catalogue.domain import programme_identity, programme_values
from curriculum_api.catalogue.infrastructure import presentation_style, schema_contracts, ksb_placement_reads


class ReconciledBehaviorTests(SimpleTestCase):
    def test_paragraph_override_master_inheritance_and_insets(self):
        deck = Presentation()
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        frame = slide.shapes.add_textbox(Inches(1), Inches(1), Inches(3), Inches(2)).text_frame
        frame.margin_left = Inches(.25)
        paragraph = frame.paragraphs[0]
        paragraph.text = 'Synthetic curriculum content'
        paragraph.space_before = Pt(6)
        paragraph.line_spacing = 1.5
        style = presentation_style._resolved_style(paragraph, {0: {'after': ('pt', 9)}},
                                                   {0: {'before': ('pt', 20), 'after': ('pt', 3)}})
        self.assertEqual(style['before'], ('pt', 6))
        self.assertEqual(style['after'], ('pt', 9))
        model = presentation_style._text_model(frame, {}, 12, False, 1,
                                               {'other': {0: {'after': ('pt', 9)}}})
        self.assertEqual(model['padLeftPx'], 24)
        rendered = model['paragraphs'][0]
        self.assertEqual(rendered['spaceBeforePx'], 8)
        self.assertEqual(rendered['spaceAfterPx'], 12)
        self.assertEqual(rendered['lineSpacing'], 1.8)
        self.assertEqual(''.join(run['text'] for run in rendered['runs']), paragraph.text)

    def test_lifecycle_projection_does_not_reference_missing_timestamp(self):
        for columns, expected in (({'status', 'updated_at'}, 't."updated_at"'),
                                  ({'status', 'created_at'}, 't."created_at"'),
                                  ({'status'}, 'null::timestamp')):
            with self.subTest(columns=columns):
                result = ' '.join(schema_contracts._lifecycle_select('modules', columns, 't'))
                self.assertIn(expected, result)
                if 'updated_at' not in columns:
                    self.assertNotIn('t."updated_at"', result)
        self.assertFalse(schema_contracts.is_normalised('modules', {'deleted_at'}))
        self.assertTrue(schema_contracts.is_normalised('modules', {'status'}))

    def test_live_placement_filter_is_opt_in_and_preserves_history_reads(self):
        ports = dict(AUTHORING_COMPONENTS_TABLE='components', AUTHORING_KSB_MAPPINGS_TABLE='ksb_mappings',
                     _only=lambda: '', authoring_table_name=lambda name: '"' + name + '"')
        historical = ksb_placement_reads.relation(**ports)
        live = ksb_placement_reads.relation(live_placement=True, **ports)
        self.assertNotIn('not exists', historical)
        self.assertIn('not exists', live)
        self.assertIn('ksb_standard_definitions', historical)
        self.assertIn('component_id', historical)
        self.assertIn('standard_source_id', historical)

    def test_copied_mapping_cannot_steal_another_components_row(self):
        connection = MagicMock(vendor='postgresql')
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.side_effect = [[], [('MAP-ORIGINAL', 'COMP-ORIGINAL')]]
        payload = {'id': 'MAP-ORIGINAL', 'component_id': 'COMP-COPY', 'standard_ksb_id': 17, 'weight': 1}
        with patch.object(ksb_mapping_placement, 'connection', connection):
            rows = ksb_mapping_placement.reuse_mapping_rows([payload])
        self.assertNotEqual(rows[0]['id'], 'MAP-ORIGINAL')
        self.assertEqual(rows[0]['component_id'], 'COMP-COPY')
        self.assertEqual(payload['id'], 'MAP-ORIGINAL')
        self.assertTrue(all(call.args[0].lstrip().lower().startswith('select') for call in cursor.execute.call_args_list))

    def test_preference_export_uses_the_same_domain_policy(self):
        for row in ({}, {'programme_id': 'P1', 'status': 'inactive'}, {'programme_id': 'P2', 'name': 'Renamed'}):
            expected = programme_identity.program_config_preference(
                row, is_archived_program_config=programme_values.is_archived_program_config)
            self.assertEqual(programme_values.program_config_preference(row), expected)
