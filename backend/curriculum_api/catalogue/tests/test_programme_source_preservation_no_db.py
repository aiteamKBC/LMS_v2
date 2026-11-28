"""Canonical programme sources survive unrelated edits in every save path."""
from contextlib import nullcontext
from datetime import datetime
from inspect import signature, Parameter
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from curriculum_api.catalogue.api.programme_commands import (
    curriculum_programme_detail, curriculum_programme_collection,
)
from curriculum_api.catalogue.application.hierarchy_commands import upsert_programme_for_tree


class ProgrammeSourcePreservationTests(TestCase):
    def save(self, route, source):
        row = {'programme_id': 'P1', 'name': 'Example', 'standard_ref': 'ST0845',
               'standard_version': '1.1', 'status': 'active'}
        payload = {'id': 'P1', 'name': 'Example', 'color': '#123456', **source}
        fn = {'patch': curriculum_programme_detail, 'collection': curriculum_programme_collection,
              'tree': upsert_programme_for_tree}[route]
        deps = {name: Mock(name=name) for name, p in signature(fn).parameters.items()
                if p.kind == Parameter.KEYWORD_ONLY}
        values = {
            'JsonResponse': lambda value: value, 'clean_str': lambda value: str(value or '').strip(),
            'datetime': datetime, 'json_body': lambda request: payload,
            'normalise_ksb_profile_source_value': lambda value: str(value or ''),
            'programme_config_by_identifier': lambda ident: row,
            'preferred_program_config_by_name': lambda *args: row,
            'get_program_config_rows': lambda: [row],
            'programme_config_identity': lambda config: config['programme_id'],
            'programme_config_id': lambda config: config['programme_id'],
            'programme_config_key_column': lambda: 'programme_id',
            'programme_status_from_payload': lambda *args: 'active',
            'payload_required_otjh': lambda *args: None,
            'requested_expected_revision': lambda *args: '',
            'curriculum_name_only_patch': lambda value: False,
            'is_archived_program_config': lambda config: False,
            'programme_structure_type': lambda value: 'scheduled',
            'require_fields': lambda *args: [], 'quote_ident': lambda value: value,
            'unique': lambda values: list(dict.fromkeys(values)),
            'transaction': SimpleNamespace(atomic=nullcontext),
        }
        deps.update({key: value for key, value in values.items() if key in deps})
        if route == 'tree':
            result = fn(payload, **deps)
        else:
            request = SimpleNamespace(method='PATCH' if route == 'patch' else 'POST')
            result = fn(request, *(['P1'] if route == 'patch' else []), **deps)
        deps['update_rows'].assert_called_once()
        args = deps['update_rows'].call_args.args
        self.assertEqual(args[:3], ('programmes', 'programme_id = %s', ['P1']))
        return args[3], result

    def test_unrelated_edits_never_write_the_source_pair(self):
        for route in ('patch', 'collection', 'tree'):
            with self.subTest(route=route):
                updates, result = self.save(route, {})
                for field in ('ksb_profile_source_id', 'standard_ref', 'standard_version'):
                    self.assertNotIn(field, updates)
                if route == 'tree':
                    self.assertEqual(result['ksbProfileSourceId'], 'standard:st0845-v1-1')

    def test_explicit_replace_and_clear_remain_supported(self):
        for route in ('patch', 'collection', 'tree'):
            for key in ('ksbProfileSourceId', 'ksb_profile_source_id'):
                for value in ('standard:st0310-v1-5', '', None):
                    with self.subTest(route=route, key=key, value=value):
                        updates, result = self.save(route, {key: value})
                        self.assertEqual(updates['ksb_profile_source_id'], value or '')
                        if route == 'tree':
                            self.assertEqual(result['ksbProfileSourceId'], value or '')
