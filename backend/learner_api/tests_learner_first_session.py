"""The learner's own first-session state, and the gate it drives.

The first session moved off the enrolment form and onto the learner: they sign
in, book it with their case owner, and their programme opens on the day. This
endpoint is the single answer to "where does this learner stand", and the
``access`` word it returns is what holds them out or lets them in.

The rules that matter here, rather than the plumbing:

* the decision is the server's, so a learner cannot reach their programme early
  by changing the clock on their own machine;
* it is computed per request, so nothing has to run overnight and a moved
  session takes effect at once;
* an Aptem learner never gets a first session at all, so the gate must let them
  straight through rather than holding them out for good.

``SimpleTestCase``: the learner lookup, the calendar row and the case-owner
resolution are patched, so nothing here touches the database.
"""
import json
from datetime import date, time, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase
from django.test.client import RequestFactory

from . import calendar as learner_calendar


def body(response):
    return json.loads(response.content.decode("utf-8"))


def booking(scheduled_date, *, status="scheduled"):
    return SimpleNamespace(
        pk=1, event_key="first-session:7:1:2026-10-05", event_type="first-session",
        scheduled_date=scheduled_date, scheduled_time=time(10, 0), duration_minutes=60,
        status=status, sequence=1,
    )


class FirstSessionAccessTests(SimpleTestCase):
    def call(self, *, record=None, aptem_id=None, owner=("ann@kbc.test", "Ann Coach"),
             programme_status="Fresh user", learner_start_date=None, kind="commercial",
             learner_type=None, profile_ids=(70,), events_by_profile=None, seen=None):
        learner = SimpleNamespace(
            pk=7, aptem_id=aptem_id,
            programme_status=programme_status, learner_start_date=learner_start_date,
        )
        if learner_type is not None:
            learner.learner_type = learner_type
        model = SimpleNamespace(
            all_learners=SimpleNamespace(
                filter=lambda **kw: SimpleNamespace(first=lambda: learner)
            )
        )
        def filter_events(**kwargs):
            if seen is not None:
                seen["event_filter"] = kwargs
            selected = (
                events_by_profile.get(kwargs["learner_profile_id"])
                if events_by_profile is not None else record
            )
            return SimpleNamespace(
                exclude=lambda **kw: SimpleNamespace(
                    order_by=lambda *a: SimpleNamespace(first=lambda: selected)
                )
            )

        request = RequestFactory().get(f"/learner_api/calendar/{kind}/7/first-session/")
        with patch.dict(learner_calendar.SOURCE_MODELS, {kind: model}, clear=True), \
             patch.object(learner_calendar, "_first_session_profile_ids",
                          return_value=tuple(profile_ids)), \
             patch.object(learner_calendar, "_profile_id_for_enrolment",
                          return_value=profile_ids[0] if profile_ids else None), \
             patch.object(learner_calendar.CoachCalendarEvent, "objects",
                          SimpleNamespace(filter=filter_events)), \
             patch.object(learner_calendar, "_case_owner_contact", lambda l: owner), \
             patch.object(learner_calendar, "_serialize_event", lambda r: {"eventKey": r.event_key}), \
             patch.dict("os.environ", {"LEARNER_API_REQUIRE_AUTH": "0"}):
            return learner_calendar.learner_first_session(request, kind, 7)

    def test_profile_resolver_uses_only_the_exact_enrolment_bridge(self):
        seen = {}

        class ProfileIds:
            def __getitem__(self, item):
                seen["slice"] = item
                return [70]

        query = SimpleNamespace(
            values_list=lambda *fields, **kwargs: (
                seen.update({"fields": fields, "values_kwargs": kwargs}) or ProfileIds()
            )
        )

        def filter_profiles(**kwargs):
            seen["filter"] = kwargs
            return query

        with patch.object(learner_calendar.LearnerProfile, "objects",
                          SimpleNamespace(filter=filter_profiles)):
            profile_ids = learner_calendar._first_session_profile_ids(7)

        self.assertEqual(profile_ids, (70,))
        self.assertEqual(seen["filter"], {"enrolment_id": 7})
        self.assertEqual(seen["fields"], ("pk",))
        self.assertEqual(seen["values_kwargs"], {"flat": True})
        self.assertEqual(seen["slice"], slice(None, 2, None))

    def test_event_lookup_uses_the_linked_canonical_profile_id(self):
        seen = {}

        response = self.call(record=None, profile_ids=(70,), seen=seen)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(seen["event_filter"]["learner_profile_id"], 70)

    def test_equal_numeric_enrolment_id_cannot_expose_another_profile_event(self):
        wrong = booking(date(2026, 10, 5))
        wrong.event_key = "first-session:wrong-learner"
        correct = booking(date(2026, 10, 6))
        correct.event_key = "first-session:correct-learner"

        payload = body(self.call(
            profile_ids=(70,),
            events_by_profile={7: wrong, 70: correct},
        ))

        self.assertEqual(payload["event"], {"eventKey": "first-session:correct-learner"})
        self.assertNotEqual(payload["event"], {"eventKey": "first-session:wrong-learner"})

    def test_missing_profile_is_rejected_before_event_lookup(self):
        seen = {}

        response = self.call(profile_ids=(), seen=seen)

        self.assertEqual(response.status_code, 404)
        self.assertEqual(body(response), {"error": "Learner profile not found."})
        self.assertNotIn("event_filter", seen)

    def test_ambiguous_profiles_are_rejected_before_event_lookup(self):
        seen = {}

        response = self.call(profile_ids=(70, 71), seen=seen)

        self.assertEqual(response.status_code, 409)
        self.assertEqual(body(response), {"error": "Learner profile identity needs review."})
        self.assertNotIn("event_filter", seen)

    def test_authenticated_learner_cannot_read_another_learners_first_session(self):
        request = RequestFactory().get(
            "/learner_api/calendar/commercial/7/first-session/"
        )
        other_learner = SimpleNamespace(role="learner", subject_id=8)

        with patch("login.permissions.authenticate_request", return_value=other_learner), \
             patch.object(learner_calendar, "_first_session_profile_ids") as profiles, \
             patch.dict("os.environ", {"LEARNER_API_REQUIRE_AUTH": "1"}):
            response = learner_calendar.learner_first_session(
                request, "commercial", pk=7
            )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(body(response), {"error": "Not found."})
        profiles.assert_not_called()

    def test_nothing_booked_asks_the_learner_to_book(self):
        payload = body(self.call(record=None))

        self.assertEqual(payload["access"], "book")
        self.assertFalse(payload["booked"])
        self.assertIsNone(payload["startsOn"])
        self.assertEqual(payload["caseOwner"], {"name": "Ann Coach", "email": "ann@kbc.test"})

    def test_a_session_still_ahead_holds_the_learner(self):
        ahead = learner_calendar.first_session_uk_today() + timedelta(days=3)

        payload = body(self.call(record=booking(ahead)))

        self.assertEqual(payload["access"], "waiting")
        self.assertTrue(payload["booked"])
        self.assertEqual(payload["startsOn"], ahead.isoformat())

    def test_the_programme_opens_on_the_day_itself(self):
        """Not the day after: the session happens on this date, and the learner
        should find their programme there when they arrive for it."""
        today = learner_calendar.first_session_uk_today()

        payload = body(self.call(record=booking(today)))

        self.assertEqual(payload["access"], "open")

    def test_a_session_already_held_leaves_the_programme_open(self):
        behind = learner_calendar.first_session_uk_today() - timedelta(days=1)

        self.assertEqual(body(self.call(record=booking(behind)))["access"], "open")

    def test_an_aptem_learner_is_never_held_out(self):
        """They arrive with a history and are skipped by the booking code, so a
        first session is never going to exist for them."""
        payload = body(self.call(record=None, aptem_id="123456"))

        self.assertEqual(payload["access"], "open")
        self.assertFalse(payload["booked"])

    def test_an_active_learner_is_never_asked_to_book(self):
        """Their programme is already running. Sending them to the booking
        screen would hold a part-way learner out of their own programme."""
        payload = body(self.call(
            record=None, programme_status="Active", learner_start_date="2025-10-15",
        ))

        self.assertEqual(payload["access"], "open")

    def test_active_without_a_start_date_is_still_let_in(self):
        """A learner activated before their session was arranged has no start
        date, and is exactly who the old start-date requirement locked out."""
        payload = body(self.call(
            record=None, programme_status="Active", learner_start_date=None,
        ))

        self.assertEqual(payload["access"], "open")

    def test_a_start_date_alone_does_not_open_the_programme(self):
        """A booked session writes the start date ahead of the day. The learner
        is not Active yet, so they wait for the day like anybody else."""
        ahead = learner_calendar.first_session_uk_today() + timedelta(days=3)

        payload = body(self.call(
            record=booking(ahead), programme_status="Fresh user",
            learner_start_date=ahead.isoformat(),
        ))

        self.assertEqual(payload["access"], "waiting")

    def test_a_learner_who_is_not_active_yet_still_books(self):
        """Being not-yet-Active with nothing booked is the booking screen's
        whole purpose; opening up here would retire the feature."""
        payload = body(self.call(record=None, programme_status="Fresh user"))

        self.assertEqual(payload["access"], "book")

    # Documents not yet signed by the learner (tests_first_session_after_documents
    # covers the Delivery apprentice who has signed them).
    @patch("learner_api.learner_progression.learner_signed_compliance_documents", return_value=False)
    def test_an_apprentice_still_enrolling_is_not_asked_to_book(self, _signed):
        """The first session comes after every enrolment step -- the wizard and
        onboarding reviews (Onboarding), then the compliance documents
        (Delivery). Until then the booking screen must not stand in front of
        the enrolment itself."""
        for status in ("", "Fresh user", "Onboarding", "Delivery"):
            with self.subTest(status=status):
                payload = body(self.call(
                    record=None, kind="apprenticeship", programme_status=status,
                ))

                self.assertEqual(payload["access"], "enrolling")

    @patch("learner_api.learner_progression.learner_signed_compliance_documents", return_value=True)
    def test_a_delivery_apprentice_who_signed_their_documents_may_book_from_their_tab(self, _signed):
        """Their own signatures on all four documents open the booking — without
        the full-page gate taking over while the other parties still sign."""
        payload = body(self.call(record=None, kind="apprenticeship", programme_status="Delivery"))

        self.assertEqual(payload["access"], "enrolling")
        self.assertTrue(payload["canBook"])

    def test_an_apprentice_ready_to_enrol_books_their_first_session(self):
        """Signing the last compliance document moves them to Ready to enrol,
        and that is the point the first session becomes theirs to book."""
        payload = body(self.call(
            record=None, kind="apprenticeship", programme_status="Ready to enrol",
        ))

        self.assertEqual(payload["access"], "book")

    def test_an_apprentice_ready_to_enrol_waits_for_a_booked_session(self):
        ahead = learner_calendar.first_session_uk_today() + timedelta(days=3)

        payload = body(self.call(
            record=booking(ahead), kind="apprenticeship", programme_status="Ready to enrol",
        ))

        self.assertEqual(payload["access"], "waiting")

    def test_an_earlier_booking_does_not_hold_an_apprentice_mid_enrolment(self):
        """A session booked under the old order is kept and reported, but the
        waiting screen must not keep them from the steps they have left."""
        ahead = learner_calendar.first_session_uk_today() + timedelta(days=3)

        payload = body(self.call(
            record=booking(ahead), kind="apprenticeship", programme_status="Onboarding",
        ))

        self.assertEqual(payload["access"], "enrolling")
        self.assertTrue(payload["booked"])
        self.assertEqual(payload["startsOn"], ahead.isoformat())

    def test_a_commercial_learner_still_books_from_the_start(self):
        """Commercial learners have no enrolment steps, so nothing changes for
        them -- even when the URL says otherwise, the row's type decides."""
        for kind in ("commercial", "apprenticeship"):
            with self.subTest(kind=kind):
                payload = body(self.call(
                    record=None, kind=kind, learner_type="commercial",
                    programme_status="Onboarding",
                ))

                self.assertEqual(payload["access"], "book")

    def test_a_learner_with_no_case_owner_is_reported_rather_than_guessed(self):
        payload = body(self.call(record=None, owner=("", "")))

        self.assertIsNone(payload["caseOwner"])
        # Still 'book': the screen says who to contact rather than pretending
        # there is nothing to arrange.
        self.assertEqual(payload["access"], "book")

    def test_free_busy_and_access_are_never_cached(self):
        """A stale answer would hold a learner out on the morning of their own
        session, or let them in the day before."""
        response = self.call(record=None)

        self.assertEqual(response["Cache-Control"], "private, no-store")

    def test_an_unknown_kind_is_refused(self):
        request = RequestFactory().get("/x/")
        with patch.dict(learner_calendar.SOURCE_MODELS, {}, clear=True), \
             patch.dict("os.environ", {"LEARNER_API_REQUIRE_AUTH": "0"}):
            response = learner_calendar.learner_first_session(request, "nonsense", 7)

        self.assertEqual(response.status_code, 404)

    def test_only_get_is_allowed(self):
        request = RequestFactory().post("/learner_api/calendar/commercial/7/first-session/")
        with patch.dict("os.environ", {"LEARNER_API_REQUIRE_AUTH": "0"}):
            response = learner_calendar.learner_first_session(request, "commercial", 7)

        self.assertEqual(response.status_code, 405)


class CancelledFirstSessionTests(SimpleTestCase):
    def test_a_cancelled_session_is_excluded_from_the_lookup(self):
        """A cancelled session is one that is no longer happening, so the
        learner is back to booking rather than waiting for it."""
        seen = {}

        learner = SimpleNamespace(pk=7, aptem_id=None)
        model = SimpleNamespace(
            all_learners=SimpleNamespace(filter=lambda **kw: SimpleNamespace(first=lambda: learner))
        )

        def exclude(**kwargs):
            seen["excluded"] = kwargs
            return SimpleNamespace(order_by=lambda *a: SimpleNamespace(first=lambda: None))

        def filter_(**kwargs):
            seen["filtered"] = kwargs
            return SimpleNamespace(exclude=exclude)

        request = RequestFactory().get("/learner_api/calendar/commercial/7/first-session/")
        with patch.dict(learner_calendar.SOURCE_MODELS, {"commercial": model}, clear=True), \
             patch.object(learner_calendar, "_first_session_profile_ids", return_value=(70,)), \
             patch.object(learner_calendar, "_profile_id_for_enrolment", return_value=70), \
             patch.object(learner_calendar.CoachCalendarEvent, "objects",
                          SimpleNamespace(filter=filter_)), \
             patch.object(learner_calendar, "_case_owner_contact", lambda l: ("a@b.test", "A")), \
             patch.dict("os.environ", {"LEARNER_API_REQUIRE_AUTH": "0"}):
            learner_calendar.learner_first_session(request, "commercial", 7)

        self.assertEqual(seen["filtered"]["event_type"], "first-session")
        self.assertEqual(seen["filtered"]["learner_profile_id"], 70)
        self.assertEqual(seen["excluded"]["status"], "cancelled")


class BookingBeforeActiveTests(SimpleTestCase):
    """What a learner may book before their programme has started.

    A learner waiting for their first session is Onboarding or Delivery, never
    Active -- so they have no coach mirror. The first session is the meeting
    that makes them Active, so requiring one to book it would be circular.
    Everything else stays shut until the programme is actually running.
    """

    def book(self, session_type, *, mirror=None, existing=False, owner=("ann@kbc.test", "Ann", 3),
             kind="commercial", programme_status=None):
        learner = SimpleNamespace(pk=7, aptem_id=None, email="l@kbc.test", username="L")
        if programme_status is not None:
            learner.programme_status = programme_status
        model = SimpleNamespace(
            all_learners=SimpleNamespace(filter=lambda **kw: SimpleNamespace(first=lambda: learner))
        )
        chain = SimpleNamespace(
            exclude=lambda **kw: SimpleNamespace(exists=lambda: existing)
        )
        request = RequestFactory().post(
            f"/learner_api/calendar/{kind}/7/book/",
            data=json.dumps({"sessionType": session_type}),
            content_type="application/json",
        )
        with patch.dict(learner_calendar.SOURCE_MODELS, {kind: model}, clear=True), \
             patch.object(learner_calendar, "learner_profile_for_source", lambda *a, **k: mirror), \
             patch.object(learner_calendar, "_profile_id_for_enrolment", return_value=70), \
             patch.object(learner_calendar, "_case_owner_record", lambda l: owner), \
             patch.object(learner_calendar.CoachCalendarEvent, "objects",
                          SimpleNamespace(filter=lambda *args, **kw: chain)), \
             patch.dict("os.environ", {"LEARNER_API_REQUIRE_AUTH": "0"}):
            return learner_calendar.learner_calendar_book(request, kind, 7)

    def test_a_pre_active_learner_may_book_their_first_session(self):
        """No coach mirror, so this used to be refused outright -- which made
        the one meeting that starts the programme impossible to arrange."""
        response = self.book("first-session", mirror=None)

        # It gets past the Active check and fails later on the missing date,
        # which is the next thing the view asks for.
        self.assertEqual(response.status_code, 400)
        self.assertNotIn("Only Active learners", body(response)["error"])

    def test_a_pre_active_learner_cannot_book_anything_else(self):
        for session_type in ("catch-up", "student-support", "mcr", "progress-review"):
            with self.subTest(session_type=session_type):
                response = self.book(session_type, mirror=None)

                self.assertEqual(response.status_code, 400)
                self.assertIn("Only Active learners", body(response)["error"])
                # Says what they can do instead of only what they cannot.
                self.assertIn("first learning session", body(response)["error"])

    def test_the_first_session_is_booked_with_the_case_owner_not_a_coach(self):
        seen = {}

        def owner(learner):
            seen["asked"] = True
            return ("ann@kbc.test", "Ann", 3)

        learner = SimpleNamespace(pk=7, aptem_id=None, email="l@kbc.test", username="L")
        model = SimpleNamespace(
            all_learners=SimpleNamespace(filter=lambda **kw: SimpleNamespace(first=lambda: learner))
        )
        chain = SimpleNamespace(exclude=lambda **kw: SimpleNamespace(exists=lambda: False))
        request = RequestFactory().post(
            "/learner_api/calendar/commercial/7/book/",
            data=json.dumps({"sessionType": "first-session"}),
            content_type="application/json",
        )
        with patch.dict(learner_calendar.SOURCE_MODELS, {"commercial": model}, clear=True), \
             patch.object(learner_calendar, "learner_profile_for_source", lambda *a, **k: None), \
             patch.object(learner_calendar, "_profile_id_for_enrolment", return_value=70), \
             patch.object(learner_calendar, "_case_owner_record", owner), \
             patch.object(learner_calendar.CoachCalendarEvent, "objects",
                          SimpleNamespace(filter=lambda *args, **kw: chain)), \
             patch.dict("os.environ", {"LEARNER_API_REQUIRE_AUTH": "0"}):
            learner_calendar.learner_calendar_book(request, "commercial", 7)

        self.assertTrue(seen.get("asked"))

    def test_a_learner_with_no_case_owner_is_told_who_to_contact(self):
        response = self.book("first-session", mirror=None, owner=("", "", None))

        self.assertEqual(response.status_code, 400)
        self.assertIn("case owner", body(response)["error"])

    def test_a_second_first_session_is_refused(self):
        """One programme start, one first session. A stale tab must not produce
        two meetings and two invitations."""
        response = self.book("first-session", mirror=None, existing=True)

        self.assertEqual(response.status_code, 409)
        self.assertIn("already booked", body(response)["error"])

    @patch("learner_api.learner_progression.learner_signed_compliance_documents", return_value=False)
    def test_an_apprentice_still_enrolling_cannot_book_their_first_session(self, _signed):
        """The gate stops offering it, but the calendar still lists the type,
        so the order is held here too."""
        for status in ("Fresh user", "Onboarding", "Delivery"):
            with self.subTest(status=status):
                response = self.book(
                    "first-session", kind="apprenticeship", programme_status=status,
                )

                self.assertEqual(response.status_code, 400)
                self.assertIn("once your enrolment is complete", body(response)["error"])

    @patch("learner_api.learner_progression.learner_signed_compliance_documents", return_value=True)
    def test_a_delivery_apprentice_who_signed_their_documents_may_book(self, _signed):
        response = self.book("first-session", kind="apprenticeship", programme_status="Delivery")

        # Past the enrolment check; fails later on the missing date.
        self.assertEqual(response.status_code, 400)
        self.assertNotIn("once your enrolment is complete", body(response)["error"])

    def test_an_apprentice_ready_to_enrol_may_book_their_first_session(self):
        response = self.book(
            "first-session", kind="apprenticeship", programme_status="Ready to enrol",
        )

        # Past the enrolment check; fails later on the missing date, as for
        # any other learner who reaches that point.
        self.assertEqual(response.status_code, 400)
        self.assertNotIn("once your enrolment is complete", body(response)["error"])
        self.assertNotIn("Only Active learners", body(response)["error"])


class BookingStampsTheStartDateTests(SimpleTestCase):
    """Booking the first session sets the learner's programme start date.

    The enrolment form used to do this through first_session._stamp. The
    learner books it themselves now, so the booking endpoint has to carry the
    date across -- it is the anchor review scheduling reads, and the enrolment
    header states it. Without this the header showed an empty start date next
    to a booked session.
    """

    def test_the_booked_date_becomes_the_start_date(self):
        saved = {}

        def record_save(learner, fields):
            saved["fields"] = dict(fields)
            saved["start"] = learner.learner_start_date

        subject = SimpleNamespace(pk=7, learner_start_date=None)
        model = SimpleNamespace(
            all_learners=SimpleNamespace(filter=lambda **kw: SimpleNamespace(first=lambda: subject))
        )
        with patch.dict(learner_calendar.SOURCE_MODELS, {"commercial": model}, clear=True), \
             patch("learner_api.learner_dates.save_enrolment_fields", record_save):
            learner_calendar._follow_first_session_start_date(
                "commercial", 7,
                SimpleNamespace(event_type="first-session"),
                date(2026, 9, 22),
            )

        self.assertEqual(saved["start"], "2026-09-22")
        self.assertEqual(saved["fields"], {"learner_start_date": "2026-09-22"})

    def test_the_booking_endpoint_stamps_it(self):
        """Guards the wiring, not the helper: the call was missing from the
        booking path even though the helper existed for reschedule."""
        import inspect

        source = inspect.getsource(learner_calendar.book_calendar_session)

        self.assertIn("_follow_first_session_start_date", source)
