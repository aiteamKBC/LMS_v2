"""Consumer contracts for the opt-in event-first schedule. No external I/O."""
from base64 import b64encode
from datetime import datetime, timedelta, timezone
import hmac
import json
import os
import time
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from . import graph_delivery as delivery


class ScheduleTests(TestCase):
    now = datetime(2026, 12, 24, 9, tzinfo=timezone.utc)

    def test_no_repeated_lookups_before_end_or_after_settling(self):
        end = self.now + timedelta(minutes=38)
        self.assertGreaterEqual(delivery.next_check(end, self.now), 38 * 60)
        self.assertEqual(delivery.next_check(self.now, self.now, settled=True), 14400)
        self.assertIsNone(delivery.next_check(self.now - timedelta(days=3), self.now, settled=True))

    def test_short_retries_end_and_do_not_drift(self):
        for age, expected in [(0, 120), (119, 1), (120, 480), (600, 1200), (1800, 14400)]:
            with self.subTest(age=age):
                self.assertEqual(delivery.next_check(self.now - timedelta(seconds=age), self.now), expected)

    def test_only_verified_future_changes_can_wake_early(self):
        self.assertEqual(delivery.link_delay(self.now + timedelta(days=4), self.now), 14400)
        self.assertEqual(delivery.link_delay(self.now + timedelta(minutes=9), self.now), 540)

    def test_graph_metrics_do_not_expose_private_path_or_untrusted_error(self):
        path = 'users/private@example.invalid/onlineMeetings/secret/recordings/file?token=x'
        with self.assertLogs('observability') as logs:
            with delivery.job_scope('evidence', 'private', 3):
                delivery.record_failure(path, 404, 'ErrorItemNotFound')
            delivery.record_failure('users/private@example.invalid/events/id', 404, 'private')
        first, last = logs.records
        self.assertEqual((first.stage, first.operation_id, first.attempt_count), ('recordings', 'evidence', 3))
        self.assertEqual(last.stage, 'events')
        self.assertEqual(last.reason, 'unknown')
        self.assertNotIn('private', str([vars(record) for record in logs.records]))

    def test_graph_flags_are_independent(self):
        with patch.dict('os.environ', {'LMS_GRAPH_RECONCILE': 'true', 'LMS_GRAPH_CALL_EVENTS': 'false'}):
            self.assertTrue(delivery.enabled())
            self.assertFalse(delivery.calls_enabled())


class RichNotificationTests(TestCase):
    def test_encrypted_graph_event_and_integrity(self):
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, padding, serialization
        from cryptography.hazmat.primitives.asymmetric import padding as rsa_padding, rsa
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
        from curriculum_api import graph_rich as rich

        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        now = datetime.now(timezone.utc)
        name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, 'synthetic.invalid')])
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
                .public_key(key.public_key()).serial_number(1).not_valid_before(now - timedelta(minutes=2))
                .not_valid_after(now + timedelta(days=3)).sign(key, hashes.SHA256()))

        def encoded(value):
            return b64encode(value).decode()

        identifier = str(uuid4())
        pair = {'certificate': encoded(cert.public_bytes(serialization.Encoding.DER)),
                'private_key': key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                 serialization.NoEncryption()).decode()}
        self.enterContext(patch.dict(os.environ, {'LMS_GRAPH_CERTIFICATES': json.dumps({identifier: pair}),
                                                 'LMS_GRAPH_CERTIFICATE_ID': identifier}))
        self.addCleanup(rich._certificate.cache_clear)
        public = rich.subscription_certificate(now + timedelta(hours=20))
        self.assertEqual(public, {'encryptionCertificate': pair['certificate'], 'encryptionCertificateId': identifier})
        with self.assertRaises(delivery.KeysUnavailable):
            rich.subscription_certificate(now + timedelta(days=5))
        secret = os.urandom(32)
        padder = padding.PKCS7(128).padder()
        padded = padder.update(b'{"eventType":"callEnded","id":"example"}') + padder.finalize()
        cipher = Cipher(algorithms.AES(secret), modes.CBC(secret[:16])).encryptor()
        data = cipher.update(padded) + cipher.finalize()
        wrapped = key.public_key().encrypt(secret, rsa_padding.OAEP(mgf=rsa_padding.MGF1(hashes.SHA1()),
                                                                    algorithm=hashes.SHA1(), label=None))
        payload = dict(data=encoded(data), dataKey=encoded(wrapped), encryptionCertificateId=identifier,
                       dataSignature=encoded(hmac.digest(secret, data, 'sha256')))
        self.assertEqual(rich.call_event(payload), ('callEnded', 'example'))
        self.assertIsNone(rich.call_event({**payload, 'dataSignature': encoded(os.urandom(32))}))
        self.assertIsNone(rich.call_event({**payload, 'data': 'malformed'}))

    def test_publisher_audience_issuer_signature_and_expiry(self):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from google.auth import crypt, jwt
        from curriculum_api import graph_rich as rich
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        signer = crypt.RSASigner(key, key_id='synthetic')
        pem = key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        self.enterContext(patch.object(rich, '_signers', return_value={'synthetic': pem}))
        tenant, audience = str(uuid4()), str(uuid4())
        now = int(time.time())
        claims = dict(ver='2.0', azp=rich.PUBLISHER, tid=tenant, aud=audience, iat=now-60,
                      nbf=now-60, exp=now+120, iss=f'https://login.microsoftonline.com/{tenant}/v2.0')

        def token(**overrides):
            return jwt.encode(signer, {**claims, **overrides}).decode()

        self.assertTrue(rich.verified([token()], tenant, audience))
        old = token(ver='1.0', appid=rich.PUBLISHER, iss=f'https://sts.windows.net/{tenant}/')
        self.assertTrue(rich.verified([old], tenant, audience))
        for invalid in (token(azp='someone'), token(iss='other'), token(aud='wrong'), token(tid='wrong'),
                        token(exp=now-10), token(nbf=now+60), token()[:-8] + 'invalid!', None, 'bad'):
            self.assertFalse(rich.verified([old, invalid], tenant, audience))
