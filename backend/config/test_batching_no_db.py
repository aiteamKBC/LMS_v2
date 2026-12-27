"""config/batching.py and process_session_results: fixed batch sizes (V2 step H5)."""

from django.test import SimpleTestCase, override_settings

from config.batching import batch_size
from curriculum_api.management.commands.process_session_results import Command


class BatchSizeTests(SimpleTestCase):
    @override_settings(SESSION_RESULTS_BATCH_SIZE='25')
    def test_reads_the_setting(self):
        self.assertEqual(batch_size('SESSION_RESULTS_BATCH_SIZE', 10, 100), 25)

    def test_missing_setting_uses_default(self):
        self.assertEqual(batch_size('NO_SUCH_BATCH_SETTING', 10, 100), 10)

    def test_bad_values_fall_back_or_are_capped(self):
        for raw, expected in (('lots', 10), ('', 10), ('0', 10), ('-5', 10), ('5000', 100), (7, 7)):
            with self.subTest(raw=raw), override_settings(SESSION_RESULTS_BATCH_SIZE=raw):
                self.assertEqual(batch_size('SESSION_RESULTS_BATCH_SIZE', 10, 100), expected)


class SessionResultsBatchTests(SimpleTestCase):
    def test_default_is_ten(self):
        self.assertEqual(Command.batch_limit(None), 10)

    @override_settings(SESSION_RESULTS_BATCH_SIZE='20')
    def test_setting_changes_the_scheduled_batch(self):
        self.assertEqual(Command.batch_limit(None), 20)

    @override_settings(SESSION_RESULTS_BATCH_SIZE='20')
    def test_explicit_limit_wins_but_stays_in_range(self):
        self.assertEqual(Command.batch_limit(1), 1)
        self.assertEqual(Command.batch_limit(0), 1)
        self.assertEqual(Command.batch_limit(1000), 100)

    def test_command_option_has_no_hidden_default(self):
        parser = Command().create_parser('manage.py', 'process_session_results')
        self.assertIsNone(parser.parse_args([]).limit)
