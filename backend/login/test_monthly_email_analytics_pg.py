"""Monthly Learner Emails reporting -- the real SQL, executed by PostgreSQL.

The no-db suite pins the SQL text; this one runs it. Every statement the views
issue goes through the module's own ``read_only_cursor`` (REPEATABLE READ, READ
ONLY, statement timeout) and is rewritten so that each table it names --
``automation.monthly_learner_email_*``, ``"Learner".learners``,
``curriculum.cohorts`` and ``curriculum.programmes`` -- is a CTE built from the
literal fixture rows below. A guard fails the test if any real table reference
survives the rewrite. So PostgreSQL is used only as the query engine: nothing is
created, written or read from any real table, and the transaction is read-only.

Opt-in and outside ``manage.py test`` on purpose (that runner may provision test
databases). Point the ``enrolment`` alias at any PostgreSQL -- an empty
disposable server is enough, no schema is needed -- and run:

    MONTHLY_EMAIL_PG_SEMANTICS=1 python -m unittest login.test_monthly_email_analytics_pg

Fixtures cover: a failed first attempt followed by a successful retry (with
tracking rows for both attempts), tracking that belongs only to an unsuccessful
attempt, a claim-id mismatch, multiple opens, partial tracking, months with zero
tracked deliveries, scheduled retries versus final failures, uncertain outcomes,
the unmapped historical delivery, unsubscribes matched by learner id and by
historical address, Europe/London month boundaries, and trends across years.
"""
import csv
import io
import json
import os
import re
import sys
import unittest
from contextlib import contextmanager
from unittest.mock import patch

ENABLED = os.environ.get("MONTHLY_EMAIL_PG_SEMANTICS") == "1" and "test" not in sys.argv[1:2]

if ENABLED:
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    import django

    django.setup()
    from django.db import connections
    from django.test import RequestFactory

    from login import monthly_email_analytics as m


def lit(value, sql_type):
    if value is None:
        return f"NULL::{sql_type}"
    if isinstance(value, bool):
        return f"{'true' if value else 'false'}::{sql_type}"
    if isinstance(value, int):
        return f"{value}::{sql_type}"
    text = str(value)
    assert "%" not in text and "'" not in text
    return f"'{text}'::{sql_type}"


def cte(name, columns, rows):
    names = [column for column, _ in columns]
    if not rows:
        typed = ", ".join(f"{lit(None, sql_type)} AS {column}" for column, sql_type in columns)
        return f"{name} AS (SELECT {typed} WHERE false)"
    values = ", ".join(
        "(" + ", ".join(lit(value, sql_type) for value, (_, sql_type) in zip(row, columns)) + ")"
        for row in rows
    )
    return f"{name}({', '.join(names)}) AS (VALUES {values})"


LOG_COLUMNS = [("id", "bigint"), ("record_type", "text"), ("learner_id", "bigint"), ("email", "text"),
               ("campaign_month", "date"), ("status", "text"), ("attempt_count", "integer"),
               ("claim_id", "uuid"), ("next_attempt_at", "timestamptz"), ("sent_at", "timestamptz"),
               ("created_at", "timestamptz"), ("updated_at", "timestamptz"), ("identity_source", "text")]
TRACKING_COLUMNS = [("id", "bigint"), ("delivery_id", "bigint"), ("attempt_number", "integer"),
                    ("claim_id", "uuid"), ("open_count", "bigint"), ("first_opened_at", "timestamptz"),
                    ("last_opened_at", "timestamptz")]
UNSUB_COLUMNS = [("email", "text"), ("learner_id", "bigint"), ("unsubscribed_at", "timestamptz"),
                 ("identity_source", "text")]
LEARNER_COLUMNS = [("id", "bigint"), ("full_name", "text"), ("programme_id", "varchar"),
                   ("cohort_id", "varchar"), ("learner_type", "varchar")]


def uuid(n):
    return f"00000000-0000-4000-8000-{n:012d}"


def at(stamp):
    return f"{stamp}+00"


def delivery(i, learner, month, status, attempts, claim, *, next_at=None, sent=None, email=None, identity="learners"):
    return (i, "delivery", learner, email or f"learner{learner or i}@example.invalid", month, status, attempts,
            uuid(claim) if claim else None, at(next_at) if next_at else None, at(sent) if sent else None,
            at("2027-01-01 09:00:00"), at(sent or "2027-01-01 09:00:00"), identity)


LOG = [
    # 2025-11: a fully tracked month in an earlier year (multi-year trend).
    delivery(1, 101, "2025-11-01", "sent", 1, 1, sent="2025-11-03 10:00:00"),
    # 2026-12: the legacy campaign before tracking; one unmapped delivery.
    delivery(2, 101, "2026-12-01", "sent", 1, 2, sent="2026-12-02 12:00:00", identity="legacy_mapped"),
    delivery(3, None, "2026-12-01", "sent", 1, 3, sent="2026-12-02 12:01:00",
             email="unmapped@example.invalid", identity="legacy_unmapped"),
    (4, "batch", None, None, "2026-12-01", "initialised", 0, None, None, None,
     at("2026-12-02 09:57:00"), at("2026-12-02 09:57:00"), "not_applicable"),
    # 2027-01: retries, partial tracking and every outcome.
    delivery(10, 101, "2027-01-01", "sent", 2, 102, sent="2027-01-05 10:20:00"),   # failed, then sent on retry
    delivery(11, 102, "2027-01-01", "sent", 1, 110, sent="2027-01-05 10:00:00"),   # tracked, no opens
    delivery(12, 103, "2027-01-01", "sent", 2, 122, sent="2027-01-05 10:25:00"),   # tracking only for attempt 1
    delivery(13, 104, "2027-01-01", "sent", 1, 130, sent="2027-01-05 10:02:00"),   # tracking claim mismatch
    delivery(14, 105, "2027-01-01", "failed", 1, 140, next_at="2027-01-05 10:15:00"),  # retry scheduled
    delivery(15, 106, "2027-01-01", "failed", 3, 150),                                  # final: attempts exhausted
    delivery(16, 107, "2027-01-01", "failed", 2, 160),                                  # final: no retry scheduled
    delivery(17, 108, "2027-01-01", "uncertain", 1, 170),                               # uncertain, never retried
    delivery(18, 109, "2027-01-01", "failed", 3, 180, next_at="2027-01-05 11:00:00"),  # at the limit: final
    # 2027-02: zero tracked deliveries.
    delivery(20, 101, "2027-02-01", "sent", 1, 200, sent="2027-02-03 10:00:00"),
    delivery(21, 102, "2027-02-01", "sent", 1, 210, sent="2027-02-03 10:01:00"),
    # 2027-03: batch initialised, nothing sent yet.
    (30, "batch", None, None, "2027-03-01", "initialised", 0, None, None, None,
     at("2027-03-01 08:00:00"), at("2027-03-01 08:00:00"), "not_applicable"),
]
TRACKING = [
    (1, 1, 1, uuid(1), 2, at("2025-11-03 11:00:00"), at("2025-11-04 08:00:00")),
    (2, 10, 1, uuid(101), 2, at("2027-01-05 09:05:00"), at("2027-01-05 09:06:00")),  # failed attempt: ignored
    (3, 10, 2, uuid(102), 3, at("2027-01-05 11:00:00"), at("2027-01-07 08:00:00")),  # the sent attempt
    (4, 11, 1, uuid(110), 0, None, None),
    (5, 12, 1, uuid(121), 4, at("2027-01-05 09:30:00"), at("2027-01-05 09:40:00")),  # unsuccessful attempt only
    (6, 13, 1, uuid(131), 1, at("2027-01-05 12:00:00"), at("2027-01-05 12:00:00")),  # different claim
]
UNSUBSCRIBES = [
    ("old-address@example.invalid", 103, at("2027-01-10 12:00:00"), "learners"),   # by learner id
    ("unmapped@example.invalid", None, at("2026-12-20 23:30:00"), "legacy_unmapped"),  # by historical address
    ("someone@example.invalid", 999, at("2027-01-31 23:30:00"), "learners"),        # GMT: January in London
    ("other@example.invalid", 998, at("2027-03-31 23:30:00"), "learners"),          # BST: April in London
]
LEARNERS = [
    (101, "Learner One", "P1", "C1", "commercial"),
    (102, "Learner Two", "P1", "C1", "Apprenticeship"),
    (103, "Learner Three", "P2", "C2", "commercial"),
    (104, "Learner Four", None, None, "commercial"),
    (105, "Learner Five", "P1", "C1", "commercial"),
    (106, "Learner Six", "P1", "C1", "commercial"),
    (107, "Learner Seven", "P1", "C1", "commercial"),
    (108, "Learner Eight", "P1", "C1", "commercial"),
    (109, "Learner Nine", "P1", "C1", "commercial"),
]

FIXTURE_CTES = "WITH " + ",\n".join([
    cte("fx_log", LOG_COLUMNS, LOG),
    cte("fx_tracking", TRACKING_COLUMNS, TRACKING),
    cte("fx_unsub", UNSUB_COLUMNS, UNSUBSCRIBES),
    cte("fx_learners", LEARNER_COLUMNS, LEARNERS),
    cte("fx_cohorts", [("cohort_id", "varchar"), ("cohort_name", "text")], [("C1", "Cohort One"), ("C2", "Cohort Two")]),
    cte("fx_programmes", [("programme_id", "varchar"), ("name", "text")], [("P1", "Programme One"), ("P2", "Programme Two")]),
]) + "\n"

REPLACEMENTS = [
    ("automation.monthly_learner_email_tracking", "fx_tracking"),
    ("automation.monthly_learner_email_unsubscribes", "fx_unsub"),
    ("automation.monthly_learner_email_log", "fx_log"),
    ('"Learner".learners', "fx_learners"),
    ("curriculum.cohorts", "fx_cohorts"),
    ("curriculum.programmes", "fx_programmes"),
]
REAL_TABLE = re.compile(r'\bautomation\.|"Learner"\.|\bcurriculum\.', re.IGNORECASE)


class FixtureCursor:
    """Runs each SELECT against the fixture CTEs; refuses anything else."""

    def __init__(self, cursor, executed):
        self._cursor = cursor
        self._executed = executed

    def execute(self, sql, params=None):
        for real, fixture in REPLACEMENTS:
            sql = sql.replace(real, fixture)
        if REAL_TABLE.search(sql):
            raise AssertionError(f"a real table reference survived the rewrite: {sql[:160]}")
        if not sql.lstrip().upper().startswith("SELECT"):
            raise AssertionError(f"only SELECT statements may run here: {sql[:80]}")
        self._executed.append(sql)
        return self._cursor.execute(FIXTURE_CTES + sql, params)

    def __getattr__(self, name):
        return getattr(self._cursor, name)


@unittest.skipUnless(ENABLED, "set MONTHLY_EMAIL_PG_SEMANTICS=1 and run with python -m unittest")
class PostgresSemanticsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if connections[m.DB_ALIAS].vendor != "postgresql":
            raise unittest.SkipTest("the enrolment alias is not PostgreSQL")
        cls.real_read_only_cursor = staticmethod(m.read_only_cursor)
        cls.factory = RequestFactory()

    @classmethod
    def tearDownClass(cls):
        for name in connections:
            connections[name].close()

    def setUp(self):
        self.executed = []
        real = self.real_read_only_cursor

        @contextmanager
        def fixture_cursor():
            with real() as cursor:
                cursor.execute("SHOW transaction_read_only")
                self.assertEqual(cursor.fetchone()[0], "on")
                cursor.execute("SHOW transaction_isolation")
                self.assertEqual(cursor.fetchone()[0], "repeatable read")
                yield FixtureCursor(cursor, self.executed)

        patcher = patch.object(m, "read_only_cursor", fixture_cursor)
        patcher.start()
        self.addCleanup(patcher.stop)

    def view(self, view, **params):
        # Below the auth/method/cache layers (covered by the no-db suite).
        import inspect

        return inspect.unwrap(view)(self.factory.get("/", params))

    def json(self, view, **params):
        response = self.view(view, **params)
        self.assertEqual(response.status_code, 200, response.content[:300])
        return json.loads(response.content)

    def deliveries(self, **params):
        return self.json(m.deliveries, pageSize=200, **params)

    # -- overview ---------------------------------------------------------

    def test_retries_partial_tracking_and_outcomes(self):
        body = self.json(m.overview, month="2027-01")
        metrics = body["metrics"]
        self.assertEqual(body["campaignStatus"], "in_progress")  # a retry is still scheduled
        self.assertEqual(
            {k: metrics[k] for k in ("recipients", "sent", "failed", "retryScheduled", "uncertain", "retried",
                                     "trackedSent", "untrackedSent", "uniqueOpened", "uniqueOpenRate",
                                     "totalOpens", "sendSuccessRate", "trackingState")},
            {"recipients": 9, "sent": 4, "failed": 3, "retryScheduled": 1, "uncertain": 1, "retried": 5,
             # Only deliveries 10 and 11 have a tracking row for their sent attempt.
             "trackedSent": 2, "untrackedSent": 2, "uniqueOpened": 1, "uniqueOpenRate": 50.0,
             # 3 opens of the sent attempt; the failed attempt's 2 and the
             # unsuccessful/mismatched rows' 5 are not counted.
             "totalOpens": 3, "sendSuccessRate": 50.0, "trackingState": "partial"},
        )
        self.assertEqual(metrics["lastOpenedAt"], "2027-01-07T08:00:00+00:00")
        self.assertEqual([stage["value"] for stage in body["funnel"]], [9, 4, 2, 1])

    def test_legacy_december_is_not_tracked_and_keeps_the_unmapped_delivery(self):
        body = self.json(m.overview, month="2026-12")
        metrics = body["metrics"]
        self.assertEqual((metrics["sent"], metrics["mapped"], metrics["unmapped"]), (2, 1, 1))
        self.assertEqual(metrics["trackingState"], "not_tracked")
        for key in ("trackedSent", "uniqueOpened", "uniqueOpenRate", "totalOpens"):
            self.assertIsNone(metrics[key])
        self.assertEqual(body["campaignStatus"], "completed")
        self.assertEqual(body["batchInitialisedAt"], "2026-12-02T09:57:00+00:00")
        self.assertEqual([stage["value"] for stage in body["funnel"]], [2, 2, None, None])
        unmapped = [row for row in body["programmes"] if row["key"] == "__unmapped__"]
        self.assertEqual(unmapped[0]["recipients"], 1)
        self.assertEqual(sum(row["recipients"] for row in body["programmes"]), 2)

    def test_zero_tracked_month_reports_unavailable_not_zero(self):
        metrics = self.json(m.overview, month="2027-02")["metrics"]
        self.assertEqual((metrics["sent"], metrics["trackingState"]), (2, "not_tracked"))
        self.assertIsNone(metrics["uniqueOpenRate"])
        self.assertIsNone(metrics["trackedSent"])

    def test_months_and_trends_span_years_in_order(self):
        body = self.json(m.overview)
        self.assertEqual(body["months"], ["2027-03", "2027-02", "2027-01", "2026-12", "2025-11"])
        self.assertEqual(body["month"], "2027-03")
        self.assertEqual(body["campaignStatus"], "initialised")
        trends = {point["month"]: point for point in body["trends"]}
        self.assertEqual(list(trends), ["2025-11", "2026-12", "2027-01", "2027-02"])
        self.assertEqual(trends["2025-11"]["uniqueOpenRate"], 100.0)
        self.assertIsNone(trends["2026-12"]["uniqueOpenRate"])
        self.assertEqual(trends["2027-01"]["uniqueOpenRate"], 50.0)
        self.assertEqual((trends["2027-01"]["failed"], trends["2027-01"]["retryScheduled"],
                          trends["2027-01"]["uncertain"]), (3, 1, 1))
        self.assertIsNone(trends["2027-02"]["uniqueOpenRate"])

    def test_segment_filter_uses_current_learner_attributes(self):
        body = self.json(m.overview, month="2027-01", learnerType="apprenticeship")
        self.assertEqual(body["metrics"]["recipients"], 1)  # learner 102, stored as "Apprenticeship"
        none = self.json(m.overview, month="2027-01", programme="__none__")
        self.assertEqual(none["metrics"]["recipients"], 1)  # learner 104 has no current programme

    # -- deliveries -------------------------------------------------------

    def test_each_delivery_once_with_only_the_sent_attempts_tracking(self):
        body = self.deliveries(month="2027-01")
        rows = {row["deliveryId"]: row for row in body["results"]}
        self.assertEqual((body["count"], len(rows)), (9, 9))
        self.assertEqual((rows[10]["openState"], rows[10]["openCount"], rows[10]["firstOpenedAt"]),
                         ("opened", 3, "2027-01-05T11:00:00+00:00"))
        self.assertEqual((rows[11]["openState"], rows[11]["openCount"]), ("not_opened", 0))
        for delivery_id in (12, 13):
            self.assertEqual((rows[delivery_id]["openState"], rows[delivery_id]["openCount"]), ("not_tracked", None))
        self.assertEqual((rows[14]["outcome"], rows[14]["nextAttemptAt"]), ("retry_scheduled", "2027-01-05T10:15:00+00:00"))
        for delivery_id in (15, 16, 18):
            self.assertEqual((rows[delivery_id]["status"], rows[delivery_id]["outcome"]), ("failed", "failed"))
            self.assertIsNone(rows[delivery_id]["nextAttemptAt"])
        self.assertEqual(rows[17]["outcome"], "uncertain")
        self.assertEqual(rows[14]["openState"], "not_applicable")

    def test_filters_count_the_same_rows_as_the_overview(self):
        def count(**params):
            return self.deliveries(month="2027-01", **params)["count"]

        self.assertEqual(count(status="retry_scheduled"), 1)
        self.assertEqual(count(status="failed"), 3)
        self.assertEqual(count(status="uncertain"), 1)
        self.assertEqual(count(status="sent"), 4)
        self.assertEqual(count(opened="opened"), 1)
        self.assertEqual(count(opened="not_opened"), 1)
        self.assertEqual(count(opened="not_tracked"), 2)
        self.assertEqual(count(q="learner three"), 1)
        self.assertEqual(count(q="%"), 0)  # literal, not a wildcard

    def test_current_unsubscribe_matches_learner_id_or_historical_address(self):
        january = {row["deliveryId"]: row for row in self.deliveries(month="2027-01")["results"]}
        # Learner 103 unsubscribed under a different address: matched by learner id.
        self.assertTrue(january[12]["currentlyUnsubscribed"])
        self.assertFalse(january[10]["currentlyUnsubscribed"])
        december = {row["deliveryId"]: row for row in self.deliveries(month="2026-12")["results"]}
        # The unmapped delivery has no learner id: matched by its historical address.
        self.assertTrue(december[3]["currentlyUnsubscribed"])
        self.assertFalse(december[2]["currentlyUnsubscribed"])

    def test_export_matches_the_filtered_table(self):
        response = self.view(m.deliveries_export, month="2027-01", status="failed")
        rows = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))
        self.assertEqual(len(rows) - 1, 3)
        outcome = rows[0].index("Delivery outcome")
        self.assertEqual({row[outcome] for row in rows[1:]}, {"Failed (final)"})
        everything = list(csv.reader(io.StringIO(
            self.view(m.deliveries_export, month="2027-01").content.decode("utf-8-sig"))))
        self.assertEqual(len(everything) - 1, 9)
        retry = everything[0].index("Next retry (Europe/London)")
        self.assertIn("2027-01-05 10:15:00 GMT", [row[retry] for row in everything[1:]])

    # -- unsubscribes -----------------------------------------------------

    def test_unsubscribe_months_follow_europe_london(self):
        body = self.json(m.unsubscribes)
        self.assertEqual(body["totalCurrent"], 4)
        self.assertEqual(body["unmappedCurrent"], 1)
        self.assertEqual(body["trend"], [{"month": "2026-12", "count": 1}, {"month": "2027-01", "count": 2},
                                         {"month": "2027-04", "count": 1}])
        self.assertEqual(self.json(m.unsubscribes, month="2027-04")["count"], 1)

    def test_no_statement_reached_a_real_table(self):
        self.json(m.overview, month="2027-01")
        self.deliveries(month="2027-01")
        self.json(m.unsubscribes)
        self.assertTrue(self.executed)
        for sql in self.executed:
            self.assertNotRegex(sql, REAL_TABLE)


if __name__ == "__main__":
    unittest.main()
