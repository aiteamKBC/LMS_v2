"""Tutor > My Learners: progress is finished work over the current plan."""
from types import SimpleNamespace

from django.test import SimpleTestCase

from . import views


def _related(rows):
    return SimpleNamespace(all=lambda: rows)


def _module(ref, planned):
    week = SimpleNamespace(components=_related([object()] * planned))
    return SimpleNamespace(pk=1, module_ref=ref, module_title=f'Module {ref}',
                           weeks=_related([week] if planned else []))


def _done(module, count, **extra):
    return [{'kind': 'component', 'moduleId': module, 'componentId': f'{module}-{n}', **extra}
            for n in range(count)]


class TutorModuleProgressTests(SimpleTestCase):
    def row(self, modules, entries, legacy=()):
        profile = SimpleNamespace(
            id=101, enrolment_id=201, target_hours='100', planned_hours='200',
            minimum_hours='180', training_plan_progress=entries, ksbs=[],
            plan_modules=_related(modules), updated_at=None, otjh_status='',
            full_name='Synthetic learner', email='synthetic@example.test',
            programme='Programme', cohort='', group_name='',
        )
        return views._tutor_live_learner_row(
            profile, 0, {'M1', 'M2', 'OLD'},
            hour_summaries={201: {'profile_id': 101, 'actual': 235}}, legacy_passes=legacy,
        )

    def test_empty_plan_reports_no_progress_instead_of_programme_hours(self):
        row = self.row([_module('M1', 0)], _done('M1', 3))
        self.assertIsNone(row['progress'])
        self.assertIsNone(row['modules'][0]['progress'])
        self.assertEqual(row['otjhHours'], 235)

    def test_modules_outside_the_plan_are_not_credited(self):
        row = self.row([_module('M1', 10)], _done('M1', 2) + _done('OLD', 9))
        self.assertEqual(row['progress'], 20)

    def test_each_module_has_its_own_progress_and_cannot_overflow(self):
        row = self.row([_module('M1', 4), _module('M2', 6)], _done('M1', 9))
        self.assertEqual([m['progress'] for m in row['modules']], [100, 0])
        self.assertEqual(row['progress'], 40)

    def test_old_lms_passes_count_once_and_only_inside_the_plan(self):
        passed = {'kind': 'quiz', 'moduleId': 'M1', 'quizId': 'quiz:7', 'passed': True}
        row = self.row([_module('M1', 10)], [passed],
                       {('M1', 'quiz:7'), ('M1', 'quiz:8'), ('OLD', 'quiz:9')})
        self.assertEqual(row['progress'], 20)

    def test_failed_and_unresolved_quizzes_stay_uncredited(self):
        quizzes = [{'kind': 'quiz', 'moduleId': 'M1', 'quizId': 1, 'passed': False},
                   {'kind': 'quiz', 'moduleId': 'M1', 'quizId': 2, 'passed': None}]
        self.assertEqual(self.row([_module('M1', 10)], quizzes)['progress'], 0)
