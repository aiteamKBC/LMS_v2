"""Subject-attempt repair identity and admission; no database access."""
from copy import deepcopy
import unittest
from restore_my_progress_subject_attempts import validate, event


def attempt():
    return dict(id='original', kind='activity', completed=True, enrolment_id=1, aptem_id=2,
                group_id=3, activity_id=4, started_at='2026-12-01T10:00:00Z',
                submitted_at='2026-12-01T11:00:00Z',
                definition={'studyTime': {'version':1, 'verifiedSeconds':3600}})


class SubjectReferenceTests(unittest.TestCase):
    def test_event_ignores_database_id_but_never_owner_or_placement(self):
        row=attempt(); other={**row,'id':'new'}
        self.assertEqual(event(row),event(other))
        for key in ('enrolment_id','aptem_id','group_id','activity_id','kind','submitted_at'):
            self.assertNotEqual(event(row),event({**row,key:'different'}))

    def test_only_completed_measured_activity_or_quiz_admitted(self):
        validate(attempt()); validate({**attempt(),'kind':'quiz'})
        for key,value in [('kind','assignment'),('completed',False),('submitted_at',None)]:
            with self.assertRaises(ValueError):validate({**attempt(),key:value})
        for seconds in (None,-1,True,1.5):
            row=deepcopy(attempt());row['definition']['studyTime']['verifiedSeconds']=seconds
            with self.assertRaises(ValueError):validate(row)


if __name__=='__main__':unittest.main()
