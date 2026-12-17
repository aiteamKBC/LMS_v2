"""Check the PostgreSQL lock emitted for the schema-qualified login tables."""
from unittest.mock import patch

from django.db.models import QuerySet
from django.db.utils import ConnectionHandler
from django.test import SimpleTestCase

from .invitations import TokenError, _load_token
from .models import Invitation


class InvitationLockTests(SimpleTestCase):
    def test_redemption_locks_the_join_without_a_qualified_for_update_target(self):
        # SQLite omits FOR UPDATE. Compile for PostgreSQL without connecting.
        postgres = ConnectionHandler({
            "default": {"ENGINE": "django.db.backends.postgresql", "NAME": "unused"},
        })["default"]
        statements = []

        def compile_lookup(queryset):
            sql, _ = queryset.query.get_compiler(connection=postgres).as_sql()
            statements.append(sql)
            return None

        with patch.object(postgres, "get_autocommit", return_value=False), \
                patch.object(QuerySet, "first", compile_lookup):
            with self.assertRaises(TokenError):
                _load_token(Invitation, "synthetic", lock_account=True)
            with self.assertRaises(TokenError):
                _load_token(Invitation, "synthetic")

        redemption, preview = statements
        self.assertIn('INNER JOIN "login"."Login_accounts"', redemption)
        self.assertTrue(redemption.endswith(" FOR UPDATE"), redemption)
        self.assertNotIn("FOR UPDATE", preview)
