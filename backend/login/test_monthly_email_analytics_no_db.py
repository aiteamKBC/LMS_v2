"""Monthly Learner Emails reporting — contract tests without a database.

The views are read-only reports over n8n-owned tables. These tests pin the rules
that make the figures honest: Super Admin only, READ ONLY transactions, only the
successful sent attempt's tracking, null (never zero) for untracked months,
duplicate-free joins, safe CSV and no token or internal identifiers.
"""
import csv
import io
import json
import re
from contextlib import contextmanager
from datetime import date, datetime, timezone as dt_timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import RequestFactory, SimpleTestCase

from login import monthly_email_analytics as m

UTC = dt_timezone.utc
VIEWS = (m.overview, m.deliveries, m.deliveries_export, m.unsubscribes, m.unsubscribes_export)
SENSITIVE = ("token", "hash", "claim_id", "execution_id", "last_error", "legacy_created_user_id")


def account(role):
    return SimpleNamespace(role=role, subject_type="staff", subject_id=1)


def delivery_row(**overrides):
    row = {
        "delivery_id": 1, "campaign_month": date(2026, 12, 1), "status": "sent", "outcome": "sent",
        "next_attempt_at": None,
        "identity_source": "legacy_mapped", "learner_id": 101, "recipient_email": "learner-a@example.invalid",
        "sent_at": datetime(2026, 12, 2, 12, 0, tzinfo=UTC), "attempt_count": 1,
        "updated_at": datetime(2026, 12, 2, 12, 0, tzinfo=UTC), "tracked": False, "open_count": None,
        "first_opened_at": None, "last_opened_at": None, "open_state": "not_tracked",
        "learner_name": "Learner A", "programme_id": "P1", "programme_name": "Programme One",
        "cohort_id": "C1", "cohort_name": "Cohort One", "learner_type": "commercial",
        "currently_unsubscribed": False,
    }
    row.update(overrides)
    return row


def metrics_row(**overrides):
    row = {
        "recipients": 430, "sent": 430, "failed": 0, "retry_scheduled": 0, "uncertain": 0, "skipped": 0, "pending": 0,
        "processing": 0, "mapped": 429, "unmapped": 1, "retried": 0, "tracked_sent": 0, "opened": 0,
        "total_opens": 0, "currently_unsubscribed": 1,
        "last_sent_at": datetime(2026, 12, 2, 12, 16, tzinfo=UTC),
        "last_updated_at": datetime(2026, 12, 2, 13, 10, tzinfo=UTC), "last_opened_at": None,
    }
    row.update(overrides)
    return row


class FakeDatabase:
    """Routes the module's SQL to canned rows and records every statement."""

    def __init__(self, routes):
        self.routes = routes
        self.statements = []

    def fetch_all(self, cursor, sql, params=()):
        self.statements.append((sql, list(params)))
        for needle, rows in self.routes:
            if needle in sql:
                return rows(sql, list(params)) if callable(rows) else rows
        raise AssertionError(f"unexpected SQL: {sql[:120]}")

    def fetch_one(self, cursor, sql, params=()):
        rows = self.fetch_all(cursor, sql, params)
        return rows[0] if rows else {}


@contextmanager
def fake_database(routes):
    database = FakeDatabase(routes)

    @contextmanager
    def cursor():
        yield MagicMock()

    with patch.object(m, "read_only_cursor", cursor), \
            patch.object(m, "_fetch_all", database.fetch_all), \
            patch.object(m, "_fetch_one", database.fetch_one):
        yield database


class Base(SimpleTestCase):
    factory = RequestFactory()

    def get(self, view, role="admin", authenticated=True, **params):
        request = self.factory.get("/", params, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        with patch("login.permissions.authenticate_request",
                   return_value=account(role) if authenticated else None), \
                patch("login.permissions.session_unreadable", return_value=False):
            return view(request)


class AccessTests(Base):
    def test_anonymous_callers_are_rejected_before_any_query(self):
        with patch.object(m, "read_only_cursor") as cursor:
            for view in VIEWS:
                with self.subTest(view=view.__name__):
                    self.assertEqual(self.get(view, authenticated=False).status_code, 401)
        cursor.assert_not_called()

    def test_staff_learner_and_employer_roles_are_forbidden(self):
        with patch.object(m, "read_only_cursor") as cursor:
            for role in ("staff", "learner", "employer"):
                for view in VIEWS:
                    with self.subTest(role=role, view=view.__name__):
                        self.assertEqual(self.get(view, role=role).status_code, 403)
        cursor.assert_not_called()

    def test_only_get_is_accepted(self):
        request = self.factory.post("/", {})
        for view in VIEWS:
            with self.subTest(view=view.__name__):
                self.assertEqual(view(request).status_code, 405)

    def test_responses_are_never_cached(self):
        with fake_database([("GROUP BY 1 ORDER BY 1", []), ("count(*) AS n", [{"n": 0}]), ("SELECT *", []),
                            ("AS total", [{"total": 0, "unmapped": 0}])]):
            for view in (m.deliveries, m.unsubscribes):
                response = self.get(view)
                self.assertEqual(response.status_code, 200)
                self.assertIn("no-cache", response["Cache-Control"])


class ReadOnlyTransactionTests(SimpleTestCase):
    def statements(self, *, nested):
        cursor = MagicMock()
        connection = MagicMock(in_atomic_block=nested)
        connection.cursor.return_value.__enter__.return_value = cursor
        with patch.object(m, "connections", {m.DB_ALIAS: connection}), \
                patch.object(m.transaction, "atomic") as atomic:
            with m.read_only_cursor() as yielded:
                self.assertIs(yielded, cursor)
        atomic.assert_called_once_with(using="enrolment")
        return [call.args[0] for call in cursor.execute.call_args_list]

    def test_transaction_is_made_read_only_with_a_timeout_before_any_query(self):
        statements = self.statements(nested=False)
        # One snapshot for the whole response, read-only, chosen by the first statement.
        self.assertEqual(statements[0], "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        self.assertRegex(statements[1], r"^SET LOCAL statement_timeout = \d+$")
        self.assertEqual(len(statements), 2)

    def test_inside_an_existing_transaction_it_is_still_forced_read_only(self):
        statements = self.statements(nested=True)
        self.assertEqual(statements[0], "SET TRANSACTION READ ONLY")
        self.assertRegex(statements[1], r"^SET LOCAL statement_timeout = \d+$")

    def test_module_contains_no_write_statements(self):
        sql = " ".join([m.DELIVERY_SOURCE_SQL, m.UNSUBSCRIBE_SOURCE_SQL, m.METRICS_SELECT_SQL])
        for keyword in ("INSERT", "UPDATE ", "DELETE", "TRUNCATE", "ALTER", "CREATE", "DROP", "GRANT"):
            with self.subTest(keyword=keyword):
                self.assertNotRegex(sql.upper(), rf"\b{keyword.strip()}\b")


class SqlContractTests(SimpleTestCase):
    def normalized(self, sql):
        return " ".join(sql.split())

    def test_tracking_joins_only_the_successful_sent_attempt(self):
        sql = self.normalized(m.DELIVERY_SOURCE_SQL)
        self.assertIn("ON log.status = 'sent' AND tracking.delivery_id = log.id "
                      "AND tracking.attempt_number = log.attempt_count "
                      "AND tracking.claim_id = log.claim_id", sql)

    def test_joins_cannot_duplicate_a_delivery(self):
        sql = self.normalized(m.DELIVERY_SOURCE_SQL)
        # Learner by primary key; unsubscribes as EXISTS; names as scalar subqueries.
        self.assertIn('LEFT JOIN "Learner".learners learner ON learner.id = log.learner_id', sql)
        self.assertIn("EXISTS ( SELECT 1 FROM automation.monthly_learner_email_unsubscribes", sql)
        self.assertNotIn("JOIN automation.monthly_learner_email_unsubscribes", sql)
        self.assertNotIn("JOIN curriculum.", sql)
        self.assertIn("WHERE log.record_type = 'delivery'", sql)

    def test_historical_recipient_address_is_reported_not_the_current_email(self):
        sql = self.normalized(m.DELIVERY_SOURCE_SQL)
        self.assertIn("log.email AS recipient_email", sql)
        self.assertNotIn("learner.email", sql)

    def test_no_sensitive_column_is_selected(self):
        for sql in (m.DELIVERY_SOURCE_SQL, m.UNSUBSCRIBE_SOURCE_SQL, m.METRICS_SELECT_SQL):
            selected = re.sub(r"tracking\.claim_id = log\.claim_id", "", sql)
            for name in SENSITIVE:
                with self.subTest(name=name):
                    self.assertNotIn(name, selected)

    def test_failed_with_a_scheduled_retry_below_the_limit_is_not_final(self):
        sql = self.normalized(m.DELIVERY_SOURCE_SQL)
        self.assertIn("WHEN log.status = 'failed' AND log.next_attempt_at IS NOT NULL "
                      "AND log.attempt_count < 3 THEN 'retry_scheduled' ELSE log.status END AS outcome", sql)
        metrics = self.normalized(m.METRICS_SELECT_SQL)
        self.assertIn("count(*) FILTER (WHERE outcome = 'failed') AS failed", metrics)
        self.assertIn("count(*) FILTER (WHERE outcome = 'retry_scheduled') AS retry_scheduled", metrics)
        self.assertIn("count(*) FILTER (WHERE status = 'uncertain') AS uncertain", metrics)

    def test_unsubscribe_match_is_historical_address_or_canonical_learner(self):
        # n8n's eligibility rule: an unsubscribe matching the email OR the
        # canonical learner id excludes the learner.
        sql = self.normalized(m.DELIVERY_SOURCE_SQL)
        self.assertIn("WHERE (log.learner_id IS NOT NULL AND unsub.learner_id = log.learner_id) "
                      "OR unsub.email = log.email", sql)

    def test_unsubscribe_month_uses_the_business_time_zone(self):
        self.assertIn("AT TIME ZONE 'Europe/London'", m.UNSUBSCRIBE_SOURCE_SQL)


class MetricTests(SimpleTestCase):
    def test_untracked_month_reports_null_open_metrics_not_zero(self):
        shaped = m.shape_metrics(metrics_row())
        self.assertEqual((shaped["recipients"], shaped["sent"], shaped["mapped"], shaped["unmapped"]),
                         (430, 430, 429, 1))
        self.assertEqual(shaped["trackingState"], "not_tracked")
        for key in ("trackedSent", "untrackedSent", "uniqueOpened", "uniqueOpenRate", "totalOpens", "lastOpenedAt"):
            with self.subTest(key=key):
                self.assertIsNone(shaped[key])
        self.assertEqual(shaped["sendSuccessRate"], 100.0)

    def test_open_rate_uses_tracked_sent_deliveries_as_denominator(self):
        shaped = m.shape_metrics(metrics_row(sent=10, recipients=10, tracked_sent=8, opened=2, total_opens=9))
        self.assertEqual(shaped["trackingState"], "partial")
        self.assertEqual(shaped["trackedSent"], 8)
        self.assertEqual(shaped["untrackedSent"], 2)
        self.assertEqual(shaped["uniqueOpenRate"], 25.0)
        self.assertEqual(shaped["totalOpens"], 9)

    def test_fully_tracked_month_with_no_opens_reports_a_real_zero(self):
        shaped = m.shape_metrics(metrics_row(sent=5, recipients=5, tracked_sent=5, opened=0, total_opens=0))
        self.assertEqual(shaped["trackingState"], "tracked")
        self.assertEqual(shaped["uniqueOpenRate"], 0.0)
        self.assertEqual(shaped["totalOpens"], 0)

    def test_send_success_rate_excludes_skipped_and_unresolved_rows(self):
        shaped = m.shape_metrics(metrics_row(recipients=10, sent=6, failed=1, uncertain=1, skipped=1, pending=1))
        self.assertEqual(shaped["sendSuccessRate"], 75.0)
        self.assertIsNone(m.shape_metrics(metrics_row(recipients=2, sent=0, pending=2))["sendSuccessRate"])

    def test_scheduled_retries_are_neither_success_nor_failure_and_uncertain_stays_separate(self):
        shaped = m.shape_metrics(metrics_row(recipients=10, sent=6, failed=1, retry_scheduled=2, uncertain=1))
        self.assertEqual((shaped["failed"], shaped["retryScheduled"], shaped["uncertain"]), (1, 2, 1))
        # 6 / (6 + 1 final failure + 1 uncertain); the 2 retries are unresolved.
        self.assertEqual(shaped["sendSuccessRate"], 75.0)

    def test_campaign_status_is_derived_from_outcomes(self):
        cases = [
            ({}, False, "no_data"),
            ({}, True, "initialised"),
            ({"recipients": 3, "pending": 1}, False, "in_progress"),
            ({"recipients": 3, "processing": 1, "uncertain": 1}, False, "in_progress"),
            ({"recipients": 3, "sent": 2, "retry_scheduled": 1}, False, "in_progress"),
            ({"recipients": 3, "retry_scheduled": 1, "failed": 1, "uncertain": 1}, False, "in_progress"),
            ({"recipients": 3, "uncertain": 1, "failed": 1}, False, "needs_review"),
            ({"recipients": 3, "failed": 1}, False, "completed_with_failures"),
            ({"recipients": 3, "sent": 3}, False, "completed"),
        ]
        for metrics, batch, expected in cases:
            with self.subTest(expected=expected):
                self.assertEqual(m.campaign_status(metrics, batch_initialised=batch), expected)


class FilterTests(SimpleTestCase):
    def query(self, **params):
        return RequestFactory().get("/", params).GET

    def test_filters_are_bound_as_parameters(self):
        conditions, params = m.delivery_filters(self.query(
            month="2026-12", programme="P1", cohort="C1", learnerType="commercial", status="sent",
            opened="not_tracked", unsubscribed="yes", identitySource="legacy_unmapped", q="50%_off"))
        sql = " AND ".join(conditions)
        self.assertNotIn("P1", sql)
        self.assertEqual(params[:7], [date(2026, 12, 1), "P1", "C1", "commercial", "legacy_unmapped", "sent", "not_tracked"])
        self.assertEqual(params[-1], "%50\\%\\_off%")
        self.assertIn("currently_unsubscribed", sql)
        self.assertIn("outcome = %s", sql)

    def test_status_filter_accepts_reporting_outcomes(self):
        for value in ("retry_scheduled", "failed", "uncertain"):
            with self.subTest(value=value):
                conditions, params = m.delivery_filters(self.query(status=value))
                self.assertEqual((conditions, params), (["outcome = %s"], [value]))

    def test_no_programme_means_a_mapped_learner_without_one(self):
        conditions, _ = m.delivery_filters(self.query(programme="__none__", cohort="__none__"))
        self.assertIn("(learner_id IS NOT NULL AND programme_id IS NULL)", conditions)
        self.assertIn("(learner_id IS NOT NULL AND cohort_id IS NULL)", conditions)

    def test_invalid_values_are_rejected(self):
        for params in ({"month": "2026-13"}, {"month": "12-2026"}, {"status": "delivered"},
                       {"opened": "maybe"}, {"identitySource": "guess"}, {"programme": "x'; drop table y; --"}):
            with self.subTest(params=params), self.assertRaises(m.BadRequest):
                m.delivery_filters(self.query(**params))

    def test_sort_is_whitelisted(self):
        self.assertEqual(m._ordering(self.query(sort="sentAt", dir="asc"), m.DELIVERY_SORTS, "sentAt", "desc"),
                         "sent_at ASC NULLS LAST")
        for params in ({"sort": "sent_at; drop"}, {"sort": "sentAt", "dir": "sideways"}):
            with self.subTest(params=params), self.assertRaises(m.BadRequest):
                m._ordering(self.query(**params), m.DELIVERY_SORTS, "sentAt", "desc")

    def test_page_size_is_clamped(self):
        request = RequestFactory().get("/", {"page": "-4", "pageSize": "100000"})
        self.assertEqual(m.paging(request), (1, m.MAX_PAGE_SIZE))


class OverviewTests(Base):
    def routes(self, monthly):
        return [
            ("SELECT DISTINCT campaign_month", [{"campaign_month": date(2026, 12, 1)}]),
            ("WHERE record_type = 'batch'", [{"campaign_month": date(2026, 12, 1),
                                               "created_at": datetime(2026, 12, 2, 9, 57, tzinfo=UTC)}]),
            ("GROUP BY campaign_month", [dict(monthly, campaign_month=date(2026, 12, 1))]),
            ("programme_key", [
                dict(metrics_row(recipients=429, sent=429, unmapped=0, mapped=429), programme_key="P1", programme_name="Programme One"),
                dict(metrics_row(recipients=1, sent=1, unmapped=1, mapped=0), programme_key="__unmapped__", programme_name=None),
            ]),
            ("FROM automation.monthly_learner_email_unsubscribes\"", []),
            ("AS total, max(unsubscribed_at)", [{"total": 1, "latest": datetime(2026, 12, 2, 13, 0, tzinfo=UTC)}]),
            ("SELECT DISTINCT programme_id", [{"programme_id": "P1", "programme_name": "Programme One",
                                              "cohort_id": "C1", "cohort_name": "Cohort One"}]),
            (m.METRICS_SELECT_SQL, [monthly]),
        ]

    def test_december_2026_reports_sent_mapped_unmapped_and_not_tracked(self):
        with fake_database(self.routes(metrics_row())):
            response = self.get(m.overview, month="2026-12")
        self.assertEqual(response.status_code, 200)
        body = json.loads(response.content)
        self.assertEqual(body["month"], "2026-12")
        self.assertEqual(body["campaignStatus"], "completed")
        metrics = body["metrics"]
        self.assertEqual((metrics["sent"], metrics["mapped"], metrics["unmapped"]), (430, 429, 1))
        self.assertEqual(metrics["trackingState"], "not_tracked")
        self.assertIsNone(metrics["uniqueOpenRate"])
        self.assertEqual([stage["value"] for stage in body["funnel"]], [430, 430, None, None])
        self.assertEqual(body["trends"][0]["uniqueOpenRate"], None)
        unmapped = [row for row in body["programmes"] if row["key"] == "__unmapped__"]
        self.assertEqual(unmapped[0]["name"], "Unmapped historical delivery")
        self.assertEqual(body["currentUnsubscribes"], 1)
        self.assertNotRegex(json.dumps(body), "|".join(SENSITIVE))

    def test_segment_filter_applies_to_month_and_trend_without_the_month(self):
        with fake_database(self.routes(metrics_row())) as database:
            self.get(m.overview, month="2026-12", learnerType="commercial")
        trend = next(params for sql, params in database.statements if "GROUP BY campaign_month" in sql)
        month = next(params for sql, params in database.statements
                     if "FROM (" in sql and "programme_key" not in sql and "GROUP BY" not in sql
                     and "DISTINCT" not in sql)
        self.assertEqual(trend, ["commercial"])
        self.assertEqual(month, ["commercial", date(2026, 12, 1)])

    def test_database_failure_is_an_error_not_zeroes(self):
        @contextmanager
        def failing():
            raise m.DatabaseError("down")
            yield  # pragma: no cover

        with patch.object(m, "read_only_cursor", failing):
            response = self.get(m.overview)
        self.assertEqual(response.status_code, 502)
        self.assertNotIn("down", response.content.decode())

    def test_database_failure_is_logged_without_message_parameters_or_sql(self):
        class DriverError(Exception):
            sqlstate = "57014"

        @contextmanager
        def failing():
            try:
                raise DriverError('value "learner-a@example.invalid" in SELECT ... WHERE email = %s')
            except DriverError as cause:
                raise m.DatabaseError("learner-a@example.invalid") from cause
            yield  # pragma: no cover

        with patch.object(m, "read_only_cursor", failing), \
                self.assertLogs("login.monthly_email_analytics", level="ERROR") as logs:
            self.assertEqual(self.get(m.deliveries, q="learner-a").status_code, 502)
        text = "\n".join(logs.output)
        self.assertIn("deliveries could not read data (DriverError, sqlstate=57014)", text)
        for leaked in ("example.invalid", "learner-a", "SELECT", "%s", "Traceback"):
            self.assertNotIn(leaked, text)
        self.assertTrue(all(record.exc_info is None for record in logs.records))

    def test_trend_keeps_final_failures_retries_and_uncertain_apart(self):
        monthly = metrics_row(recipients=10, sent=6, failed=1, retry_scheduled=2, uncertain=1)
        with fake_database(self.routes(monthly)):
            body = json.loads(self.get(m.overview, month="2026-12").content)
        trend = body["trends"][0]
        self.assertEqual((trend["failed"], trend["retryScheduled"], trend["uncertain"]), (1, 2, 1))
        self.assertEqual(body["campaignStatus"], "in_progress")
        self.assertEqual(body["metrics"]["retryScheduled"], 2)


class DeliveryAndExportTests(Base):
    def routes(self, rows, total=None):
        return [("count(*) AS n", [{"n": len(rows) if total is None else total}]), ("SELECT *", rows)]

    def test_unmapped_delivery_is_listed_without_an_invented_identity(self):
        rows = [delivery_row(learner_id=None, learner_name=None, identity_source="legacy_unmapped",
                             programme_id=None, programme_name=None, cohort_id=None, cohort_name=None,
                             learner_type=None)]
        with fake_database(self.routes(rows)):
            body = json.loads(self.get(m.deliveries, month="2026-12").content)
        row = body["results"][0]
        self.assertIsNone(row["learnerId"])
        self.assertIsNone(row["learnerName"])
        self.assertIsNone(row["programme"])
        self.assertEqual(row["identitySource"], "legacy_unmapped")
        self.assertEqual(row["recipientEmail"], "learner-a@example.invalid")

    def test_untracked_delivery_has_null_open_fields(self):
        with fake_database(self.routes([delivery_row()])):
            row = json.loads(self.get(m.deliveries).content)["results"][0]
        self.assertEqual(row["openState"], "not_tracked")
        self.assertIsNone(row["openCount"])
        self.assertIsNone(row["firstOpenedAt"])
        self.assertNotRegex(json.dumps(row), "|".join(SENSITIVE))

    def test_tracked_delivery_reports_its_opens(self):
        opened = datetime(2027, 1, 3, 9, 0, tzinfo=UTC)
        with fake_database(self.routes([delivery_row(tracked=True, open_state="opened", open_count=3,
                                                     first_opened_at=opened, last_opened_at=opened)])):
            row = json.loads(self.get(m.deliveries).content)["results"][0]
        self.assertEqual((row["openState"], row["openCount"]), ("opened", 3))

    def test_scheduled_retry_exposes_its_next_attempt_and_final_failure_does_not(self):
        retry_at = datetime(2027, 1, 5, 10, 15, tzinfo=UTC)
        rows = [
            delivery_row(delivery_id=1, status="failed", outcome="retry_scheduled", sent_at=None, attempt_count=1,
                         next_attempt_at=retry_at, open_state="not_applicable"),
            delivery_row(delivery_id=2, status="failed", outcome="failed", sent_at=None, attempt_count=3,
                         next_attempt_at=None, open_state="not_applicable"),
        ]
        with fake_database(self.routes(rows)):
            results = json.loads(self.get(m.deliveries).content)["results"]
        self.assertEqual([(r["status"], r["outcome"]) for r in results],
                         [("failed", "retry_scheduled"), ("failed", "failed")])
        self.assertEqual(results[0]["nextAttemptAt"], retry_at.isoformat())
        self.assertIsNone(results[1]["nextAttemptAt"])
        with fake_database(self.routes(rows)):
            parsed = list(csv.reader(io.StringIO(self.get(m.deliveries_export).content.decode("utf-8-sig"))))
        outcome = parsed[0].index("Delivery outcome")
        retry = parsed[0].index("Next retry (Europe/London)")
        self.assertEqual([line[outcome] for line in parsed[1:]], ["Failed - retry scheduled", "Failed (final)"])
        self.assertEqual(parsed[1][retry], "2027-01-05 10:15:00 GMT")
        self.assertEqual(parsed[2][retry], "")

    def test_pagination_passes_limit_and_offset(self):
        with fake_database(self.routes([], total=430)) as database:
            body = json.loads(self.get(m.deliveries, page="3", pageSize="50").content)
        self.assertEqual((body["count"], body["page"], body["pageSize"]), (430, 3, 50))
        sql, params = database.statements[-1]
        self.assertTrue(sql.rstrip().endswith("LIMIT %s OFFSET %s"))
        self.assertEqual(params[-2:], [50, 100])

    def test_bad_parameters_return_400(self):
        with fake_database(self.routes([])):
            self.assertEqual(self.get(m.deliveries, month="2026-13").status_code, 400)
            self.assertEqual(self.get(m.deliveries, sort="nope").status_code, 400)

    def test_export_contains_the_whole_filtered_set_with_formula_protection(self):
        rows = [delivery_row(delivery_id=i, learner_name=name) for i, name in
                enumerate(["=HYPERLINK(\"http://x\")", "+SUM(1)", "-2", "@cmd", "Normal Name"], 1)]
        with fake_database(self.routes(rows)) as database:
            response = self.get(m.deliveries_export, month="2026-12", status="sent")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "text/csv; charset=utf-8")
        self.assertIn("monthly-learner-email-deliveries-2026-12.csv", response["Content-Disposition"])
        sql, params = database.statements[-1]
        self.assertEqual(params[-2:], [m.EXPORT_MAX_ROWS + 1, 0])  # not the visible page
        parsed = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))
        names = [line[1] for line in parsed[1:]]
        self.assertEqual(names, ["'=HYPERLINK(\"http://x\")", "'+SUM(1)", "'-2", "'@cmd", "Normal Name"])
        header = " ".join(parsed[0]).lower()
        for name in ("token", "hash", "claim", "execution", "error", "legacy"):
            self.assertNotIn(name, header)
        self.assertIn("Not tracked", parsed[1])

    def test_export_over_the_limit_is_refused(self):
        with fake_database(self.routes([], total=m.EXPORT_MAX_ROWS + 1)):
            response = self.get(m.deliveries_export)
        self.assertEqual(response.status_code, 413)

    def test_export_is_refused_rather_than_cut_short_when_rows_exceed_the_limit(self):
        rows = [delivery_row(delivery_id=i) for i in range(3)]
        with patch.object(m, "EXPORT_MAX_ROWS", 2), fake_database(self.routes(rows, total=2)):
            response = self.get(m.deliveries_export)
        self.assertEqual(response.status_code, 413)

    def test_csv_safe_handles_every_formula_prefix(self):
        for value in ("=1", "+1", "-1", "@1", "\t1", "\r1"):
            with self.subTest(value=value):
                self.assertTrue(m.csv_safe(value).startswith("'"))
        self.assertEqual(m.csv_safe(None), "")
        self.assertEqual(m.csv_safe(True), "Yes")
        self.assertEqual(m.csv_safe(42), "42")


class UnsubscribeTests(Base):
    def test_lists_current_preferences_and_a_trend_that_ignores_the_month_filter(self):
        row = {"identity_source": "legacy_mapped", "learner_id": 101, "email": "learner-a@example.invalid",
               "unsubscribed_at": datetime(2026, 12, 2, 13, 0, tzinfo=UTC), "unsubscribed_month": "2026-12",
               "learner_name": "Learner A", "programme_id": "P1", "programme_name": "Programme One",
               "cohort_id": None, "cohort_name": None, "learner_type": "commercial"}
        routes = [("GROUP BY 1 ORDER BY 1", [{"month": "2026-12", "n": 1}]),
                  ("count(*) AS n", [{"n": 1}]), ("SELECT *", [row]),
                  ("AS total", [{"total": 1, "unmapped": 0}])]
        with fake_database(routes) as database:
            body = json.loads(self.get(m.unsubscribes, month="2026-12", learnerType="commercial").content)
        self.assertEqual(body["totalCurrent"], 1)
        self.assertEqual(body["trend"], [{"month": "2026-12", "count": 1}])
        self.assertEqual(body["results"][0]["identitySource"], "legacy_mapped")
        trend_params = next(params for sql, params in database.statements if "GROUP BY 1 ORDER BY 1" in sql)
        self.assertEqual(trend_params, ["commercial"])
        self.assertNotRegex(json.dumps(body), "|".join(SENSITIVE))

    def test_export_labels_unmapped_identity_without_inventing_one(self):
        row = {"identity_source": "legacy_unmapped", "learner_id": None, "email": "=evil@example.invalid",
               "unsubscribed_at": datetime(2026, 12, 2, 13, 0, tzinfo=UTC), "unsubscribed_month": "2026-12",
               "learner_name": None, "programme_id": None, "programme_name": None,
               "cohort_id": None, "cohort_name": None, "learner_type": None}
        with fake_database([("count(*) AS n", [{"n": 1}]), ("SELECT *", [row])]):
            response = self.get(m.unsubscribes_export)
        parsed = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))
        self.assertEqual(parsed[1][0], "Unmapped historical identity")
        self.assertEqual(parsed[1][1], "")
        self.assertEqual(parsed[1][3], "'=evil@example.invalid")


class RealSessionAuthorizationTests(SimpleTestCase):
    """The real cookie -> session -> role -> require_role chain, end to end.

    Only the three database reads behind it are replaced (the session row, the
    staff row it belongs to and that row's access grant), because the session
    tables live on Neon and these tests must not touch any database. Everything
    else is the production code path: ``authenticate_request`` reading the
    cookie, ``_refresh_staff_role`` re-deriving the role from the *current*
    access grant on every request, and ``require_role`` deciding.
    """

    factory = RequestFactory()

    def call(self, view, *, cookie="opaque-session-token", access="super-admin", stored_role="admin"):
        from learner_api.models import StaffUser

        account = SimpleNamespace(id=7, role=stored_role, subject_type="staff", subject_id=11, save=MagicMock())
        session = SimpleNamespace(account=account)
        staff_row = SimpleNamespace(position="Admin", access=access, access_extra="")
        staff = MagicMock()
        staff.filter.return_value.only.return_value.first.return_value = staff_row
        request = self.factory.get("/", {"month": "2026-12"}, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        if cookie:
            request.COOKIES["kbc_session"] = cookie
        with patch("login.sessions.resolve_session", side_effect=lambda token: session if cookie and token == cookie else None) as resolve, \
                patch("login.identity.fetch_subject", return_value=staff_row), \
                patch("login.sessions.touch_session", return_value=None), \
                patch.object(StaffUser, "objects", staff), \
                fake_database([("GROUP BY 1 ORDER BY 1", []), ("count(*) AS n", [{"n": 0}]), ("SELECT *", []),
                               ("AS total", [{"total": 0, "unmapped": 0}])]) as database:
            response = view(request)
        return response, account, resolve, database

    def test_super_admin_session_reaches_every_endpoint(self):
        for view in (m.deliveries, m.deliveries_export, m.unsubscribes, m.unsubscribes_export):
            with self.subTest(view=view.__name__):
                response, _, resolve, database = self.call(view)
                self.assertEqual(response.status_code, 200)
                resolve.assert_called_once_with("opaque-session-token")
                self.assertTrue(database.statements)

    def test_no_cookie_is_401_and_nothing_is_read(self):
        for view in VIEWS:
            with self.subTest(view=view.__name__):
                response, _, _, database = self.call(view, cookie=None)
                self.assertEqual(response.status_code, 401)
                self.assertEqual(database.statements, [])

    def test_other_staff_grants_are_403_for_every_endpoint_including_exports(self):
        for access in ("enrolment", "curriculum", "coach", "tutor", ""):
            for view in VIEWS:
                with self.subTest(access=access, view=view.__name__):
                    response, _, _, database = self.call(view, access=access, stored_role="staff")
                    self.assertEqual(response.status_code, 403)
                    self.assertEqual(database.statements, [])

    def test_a_revoked_super_admin_grant_is_refused_on_the_next_request(self):
        # The account row still says "admin"; the staff row no longer grants it.
        response, account, _, database = self.call(m.deliveries_export, access="enrolment", stored_role="admin")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(account.role, "staff")
        self.assertEqual(database.statements, [])
