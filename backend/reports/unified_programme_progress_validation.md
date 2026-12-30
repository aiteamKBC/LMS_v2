# Unified programme progress — local validation

Date: 2026-12-27. Branch: `feature/curriculum-ux-redesign`.

The agreed population is My Learning's main catalogue: previous and current learning, dated and undated activities, with Free courses separate. Proven imports count once. Unlinked courses and ambiguous mappings remain independent. Existing transfer rules and completion history are retained.

Changed readers: `learner_api/learning_progress.py`, `my_learning.py`, `module_progress.py`, `home_progress.py`, `dashboard_overview.py`, `dashboard_training.py`, and the Coach timeline caller. Home labels and My Learning headline totals use this programme scope. Hours, assignment periods, saved attendance and historical records keep their existing calculations.

Follow-up: Home and Overview now show a separate Free Courses section with completed/total modules and activities, using the shared `FreeCourseProgressSummary` component. The user explicitly selected counts only; hours are unchanged. `free_course_summary.py` combines owned Builder courses, standalone assignments and historical courses using the Free Courses tab's precedence. It reads on request, uses bounded owned IDs, and does not provision schema, poll, or write completion records. Read failure is represented as unavailable with an explicit retry, rather than zero. Employer responses continue to omit free-course information.

All-learner applicability review: the implementation is already in shared readers, with no learner-specific name or ID condition. Commercial and apprenticeship routes resolve their requested learner and use the same catalogue rules. Added coverage for native-only learners, historical-only learners, free-only learners, empty catalogues, alternating learner/profile IDs with different completion, Home's ready/empty ledger states, route ownership denial, and independent completion of a shared Free Course. This follow-up changed tests and this report only; no further application-code change or per-learner data rewrite was necessary. This verifies the shared rules against synthetic cases, not every production record. Applying the code to the live site still requires the separately authorized reviewed release.

Validation:

- Backend: PASS, 194 tests through the isolated runner below after the all-learner coverage additions. SQLite in-memory targets verified before Django setup; external sockets and application background threads blocked. Synthetic fixtures only. Expected error-response tests log mocked database failures; the final suite passed. The earlier Free Courses run exposed an incorrect library-state value in the new synthetic fixture; it was corrected to the existing `library` value before the passing runs.
- Frontend feature tests: PASS, 170 tests across the five learner/employer suites in the command below. Retained from the preceding validation: frontend code is unchanged by the all-learner review, so these checks were not repeated.
- `npm --prefix frontend run lint`: PASS.
- `npm --prefix frontend run type-check`: PASS on the final frontend state.
- `git diff --check`: PASS.
- Teams baseline and expanded Teams checks: NOT REQUIRED. No Teams-listed file or a contract consumed by those files changed. Live Teams: NOT RUN.
- Component layout: checked at desktop and mobile sizes using synthetic data in an isolated browser page. Only local frontend modules were allowed; API and external requests were blocked. No browser runtime errors. This does not verify live learner responses or production performance. The temporary preview entry was removed. Following the user's instruction, no further image or screenshot creation is permitted.
- Database/schema/data changes: none. No production source edits, commit, push, PR, merge or deployment. Live learner UI and production performance verification: NOT RUN.

Frontend commands, from the repository root:

```powershell
npm --prefix frontend run test -- src/pages/learner/home/lectureProgress.test.tsx src/pages/learner/my-learning/compactModules.test.tsx src/pages/learner/my-learning/subjectLearning.test.tsx src/pages/employer/EmployerModuleProgressTable.test.tsx src/pages/employer/EmployerLearning.test.tsx --maxWorkers=2
npm --prefix frontend run lint
npm --prefix frontend run type-check
git diff --check
```

The existing UI assertions for current-plan-only headline counts were updated for the explicitly agreed whole-programme totals. New regressions cover exact imports, free-course routing, equal titles, missing membership, ambiguous links, pending/approved transfer, continuation teaching, grouped history, learner isolation, empty modules, Home scope, and direct parity with the real My Learning catalogue.

Backend command used from the repository root (Windows, existing virtual environment; no migrations or database creation):

```powershell
@'
TEST_LABELS = [
    "learner_api.test_learning_progress_no_db",
    "learner_api.tests_module_progress",
    "learner_api.test_dashboard_overview_no_db",
    "learner_api.test_dashboard_tabs_no_db",
    "learner_api.test_employer_learning_no_db",
    "learner_api.test_legacy_planned_hours_no_db",
    "learner_api.test_my_learning_subject_ref_no_db",
    "learner_api.test_optional_video_no_db",
    "learner_api.test_dashboard_training_no_db",
    "learner_api.test_free_course_summary_no_db"
]
import os,sys,socket,threading,unittest
from unittest.mock import patch
sys.path.insert(0,os.path.abspath('backend'))
sys.argv=['manage.py','test']
os.environ['DJANGO_SETTINGS_MODULE']='config.settings_sqlite_test'
os.environ['DJANGO_USE_SQLITE']='true'
os.environ['CURRICULUM_WARM']='0'
os.environ['ENGLAND_HOLIDAY_AUTO_SYNC']='0'
from django.conf import settings
assert all(c['ENGINE']=='django.db.backends.sqlite3' for c in settings.DATABASES.values())
for c in settings.DATABASES.values(): c['NAME']=':memory:'
settings.CACHES={'default':{'BACKEND':'django.core.cache.backends.locmem.LocMemCache'}}
settings.EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend'
print('Verified test target: SQLite :memory: only; network and background thread starts blocked.',flush=True)
original_connect, original_pair = socket.socket.connect, socket.socketpair
in_socketpair = False
def local_pair(*args, **kwargs):
    global in_socketpair
    in_socketpair = True
    try: return original_pair(*args, **kwargs)
    finally: in_socketpair = False
def guarded_connect(sock, address):
    if in_socketpair and address[0] in ('127.0.0.1','::1'): return original_connect(sock,address)
    raise AssertionError('External connection forbidden in this test run')
original_thread_start = threading.Thread.start
def guarded_thread_start(thread):
    import subprocess
    if getattr(thread._target, '__func__', None) in (subprocess.Popen._readerthread, subprocess.Popen._writerthread):
        return original_thread_start(thread)
    raise AssertionError('Application background thread forbidden in this test run')
with patch.object(socket,'socketpair',local_pair), patch.object(socket.socket,'connect',guarded_connect), patch.object(threading.Thread,'start',guarded_thread_start):
    import django
    from django.apps import AppConfig
    from importlib import import_module
    # These synchronous unit tests do not need Daphne's Windows socket waker.
    settings.INSTALLED_APPS = [AppConfig('daphne', import_module('daphne')) if app == 'daphne' else app for app in settings.INSTALLED_APPS]
    django.setup()
    suite=unittest.defaultTestLoader.loadTestsFromNames(TEST_LABELS)
    result=unittest.TextTestRunner(verbosity=1).run(suite)
    raise SystemExit(not result.wasSuccessful())

'@ | & backend/.venv/Scripts/python.exe -
```

