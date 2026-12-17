"""Run the Knowledge Base ingestion worker.

    python manage.py process_knowledge_jobs --once     # cron: one job, then exit
    python manage.py process_knowledge_jobs --loop     # systemd / local terminal

Runs outside Gunicorn, at low priority, one job at a time across the server.
"""
import os
import time

from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections

from knowledge_base import jobs
from knowledge_base.providers import PaidCallsDisabled, get_embedding_provider, matches_space
from knowledge_base.repository import Repository

IDLE_MIN, IDLE_MAX = 15, 120


class Command(BaseCommand):
    help = "Process queued Knowledge Base books."

    def add_arguments(self, parser):
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument("--once", action="store_true", help="Process at most one job, then exit.")
        mode.add_argument("--loop", action="store_true", help="Keep processing; back off when idle.")
        parser.add_argument("--studio", action="store_true", help="Process the separate derived curriculum index.")
        parser.add_argument("--studio-module", action="append", default=[], help="Explicit module scope; repeat per module.")
        parser.add_argument("--studio-profile", help="Approved persisted embedding profile UUID; omit for text only.")
        parser.add_argument("--studio-manifest", help="Local reviewed revision/page-scope approval JSON.")
        parser.add_argument("--studio-review", action="store_true", help="Reconcile metadata and print pending source identities; no extraction.")

    def handle(self, *args, **options):
        if options.get("studio"):
            from learner_api.studio_ai.knowledge.worker import run
            return run(options, self.stdout)
        if any(options.get(key) for key in ('studio_module','studio_profile','studio_manifest','studio_review')):
            raise CommandError('Studio options require --studio; the staff knowledge worker was not started.')
        if hasattr(os, "nice"):
            try:
                os.nice(15)
            except OSError:
                pass
        try:
            provider = get_embedding_provider()
        except PaidCallsDisabled as exc:
            raise CommandError(str(exc)) from exc
        repo = Repository()
        space = repo.active_space()
        if space and not matches_space(provider, space["provider"], space["model"], space["dims"]):
            self.stderr.write(self.style.WARNING(
                f"Books are embedded with {space['provider']} {space['model']}; this worker uses "
                f"{provider.provider} {provider.model}, so it leaves them queued."))
        worker_id, host, pid = jobs.worker_identity()
        throttle = jobs.make_throttle()
        idle = IDLE_MIN
        while True:
            close_old_connections()
            repo.worker_seen(worker_id, host, pid, "1")
            outcome = jobs.run_one(repo, provider=provider, throttle=throttle)
            if outcome:
                self.stdout.write(f"Knowledge job finished: {outcome}")
                idle = IDLE_MIN
            if not options["loop"]:
                return
            if outcome is None:
                time.sleep(idle)
                idle = min(IDLE_MAX, idle * 2)
