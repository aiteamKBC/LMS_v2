"""Supplemental contracts; use the same isolated Linux writer fixture/guard."""
import os
from unittest import skipUnless

from django.db import connection, transaction, IntegrityError, ProgrammingError
from django.test import SimpleTestCase

from curriculum_api.catalogue.api import free_course_authoring as documents
from curriculum_api.catalogue.api import free_course_mutations as mutations


@skipUnless(os.environ.get('FREE_COURSE_AUTHORING_WRITE_POSTGRES_TESTS') == '1',
            'requires the verified isolated Linux writer runner')
class WriterSchemaContractTests(SimpleTestCase):
    databases = {'default'}

    def test_actual_status_default_and_constraints(self):
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("INSERT INTO curriculum.free_courses(id,course_name) "
                               "VALUES ('contract-course','Synthetic') RETURNING "
                               "status,course_type,currency,is_for_sale,price,week_count,component_count")
                self.assertEqual(cursor.fetchone(), ('active','free','GBP',False,None,0,0))
                for field, value in [('status', None), ('status', 'published'),
                                     ('course_type', 'invalid'), ('currency', 'USD'), ('price', 1)]:
                    with self.subTest(field=field, value=value), self.assertRaises(IntegrityError):
                        with transaction.atomic():
                            cursor.execute(f'UPDATE curriculum.free_courses SET {field}=%s '
                                           "WHERE id='contract-course'", [value])
                cursor.execute("SELECT column_name FROM information_schema.columns WHERE "
                               "table_schema='curriculum' AND table_name='free_courses'")
                self.assertNotIn('total_otjh', {row[0] for row in cursor.fetchall()})
            transaction.set_rollback(True)

    def test_missing_ledger_cannot_create_unreplayable_course(self):
        with transaction.atomic():
            payload = {
                'expectedRevision': documents.catalogue_document(read_snapshot=False)['revision'],
                'clientId': 'course:ledger', 'course': {'courseName': 'Synthetic ledger contract'},
                'weeks': [{'clientId': 'week:ledger', 'title': 'Week', 'components': [
                    {'clientId': 'component:ledger', 'title': 'Reading', 'type': 'reading'}]}],
            }
            with connection.cursor() as cursor:
                cursor.execute('SELECT count(*) FROM curriculum.free_courses')
                before = cursor.fetchone()
                cursor.execute('ALTER TABLE curriculum.free_course_authoring_idempotency '
                               'RENAME TO isolated_hidden_ledger')
                with self.assertRaises(ProgrammingError):
                    mutations.create_course(payload, staff_id=999999,
                                            idempotency_key='ledger:missing:0001')
                cursor.execute('SELECT count(*) FROM curriculum.free_courses')
                self.assertEqual(cursor.fetchone(), before)
            transaction.set_rollback(True)
