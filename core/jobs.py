"""Periodic background jobs and their bookkeeping.

The jobs are plain functions; ``run_due_jobs`` executes those whose interval has elapsed and
records each run in ``ScheduledJobRun``. A job is *claimed* with a conditional UPDATE before
it runs, so two schedulers started by mistake (two containers, a cron overlapping the worker)
never run the same job at the same time, on SQLite as on PostgreSQL.
"""
import logging
import time
from dataclasses import dataclass
from datetime import timedelta
from typing import Callable

from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from .models import ScheduledJobRun

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Job:
    name: str
    interval_seconds: int
    func: Callable[[], str] | None
    description: str

    @property
    def external(self):
        """Run by another container (backups): only monitored, never started from here."""
        return self.func is None

    @property
    def interval(self):
        return timedelta(seconds=self.interval_seconds)

    @property
    def stale_after(self):
        """A job is considered stalled once three runs in a row are missing."""
        return self.interval * 3 + timedelta(minutes=2)


def _expire_reservations():
    from inventory.services import expire_stale_reservations

    cancelled, released = expire_stale_reservations()
    return f"{cancelled} commande(s) annulée(s), {released} réservation(s) libérée(s)"


def _send_notification_emails():
    from backoffice.notifications import retry_pending_notification_emails

    from .mail import send_pending_account_emails

    sent, checked = retry_pending_notification_emails(limit=200)
    account_sent, account_checked = send_pending_account_emails(limit=200)
    return f"{sent + account_sent} e-mail(s) envoyé(s) sur {checked + account_checked}"


def _purge_personal_data():
    from customer_portal.privacy import purge_expired_personal_data

    anonymised, deleted = purge_expired_personal_data()
    return f"{anonymised} fiche(s) client anonymisée(s), {deleted} notification(s) supprimée(s)"


def registered_jobs():
    jobs = [
        Job("expire_reservations", settings.WESKA_JOB_INTERVALS["expire_reservations"], _expire_reservations,
            "Annule les commandes web impayées expirées et libère leur stock."),
        Job("send_notification_emails", settings.WESKA_JOB_INTERVALS["send_notification_emails"], _send_notification_emails,
            "Envoie les e-mails en attente (alertes, comptes clients) et relance ceux en échec."),
        Job("purge_personal_data", settings.WESKA_JOB_INTERVALS["purge_personal_data"], _purge_personal_data,
            "Applique les durées de conservation des données personnelles."),
    ]
    if settings.WESKA_MONITOR_BACKUPS:
        jobs.append(Job("backup", settings.WESKA_JOB_INTERVALS["backup"], None,
                        "Sauvegarde chiffrée de PostgreSQL et des médias (service backup)."))
    return jobs


def _claim(job, now, force=False):
    ScheduledJobRun.objects.get_or_create(name=job.name)
    # The claim only looks at the last start, so a run killed mid-way is retried at the next
    # interval. The jobs themselves are safe to overlap (row locks, e-mail "sending" state).
    due = Q(last_started_at__isnull=True) | Q(last_started_at__lte=now - job.interval + timedelta(seconds=5))
    queryset = ScheduledJobRun.objects.filter(name=job.name)
    if not force:
        queryset = queryset.filter(due)
    return queryset.update(last_started_at=now) == 1


def run_job(job, force=False):
    """Run ``job`` if it is due (or ``force``). Returns True when it ran successfully."""
    if job.external:
        return None
    now = timezone.now()
    if not _claim(job, now, force=force):
        return None
    started = time.monotonic()
    try:
        result = job.func() or ""
    except Exception as error:
        logger.exception("Scheduled job %s failed", job.name)
        run = ScheduledJobRun.objects.get(name=job.name)
        run.last_finished_at = timezone.now()
        run.last_error = f"{type(error).__name__}: {error}"[:4000]
        run.consecutive_failures += 1
        run.run_count += 1
        run.save(update_fields=["last_finished_at", "last_error", "consecutive_failures", "run_count"])
        if run.consecutive_failures in {3, 20}:
            _alert_failure(job, run)
        return False
    run = ScheduledJobRun.objects.get(name=job.name)
    run.last_finished_at = run.last_success_at = timezone.now()
    run.last_result = f"{result} ({time.monotonic() - started:.1f} s)"[:255]
    run.last_error = ""
    run.consecutive_failures = 0
    run.run_count += 1
    run.save(update_fields=["last_finished_at", "last_success_at", "last_result", "last_error", "consecutive_failures", "run_count"])
    logger.info("Scheduled job %s: %s", job.name, run.last_result)
    return True


def _alert_failure(job, run):
    try:
        from backoffice.notifications import notify_operations_alert

        notify_operations_alert(
            event_key=f"job-failure:{job.name}:{run.run_count}",
            title=f"Tâche planifiée en échec · {job.name}",
            message=f"{job.description} Elle a échoué {run.consecutive_failures} fois de suite. Dernière erreur : {run.last_error[:500]}",
        )
    except Exception:
        logger.exception("Could not record the failure alert of job %s", job.name)


def _watch_external(job):
    """Alert the team when a job run by another container (backups) reports a failure or stops."""
    run = ScheduledJobRun.objects.filter(name=job.name).first()
    if run and run.consecutive_failures:
        _alert_failure(job, run)
        return
    last_success = run.last_success_at if run else None
    if last_success and last_success < timezone.now() - job.stale_after:
        try:
            from backoffice.notifications import notify_operations_alert

            notify_operations_alert(
                event_key=f"job-stale:{job.name}:{last_success.isoformat()}",
                title=f"Tâche planifiée en retard · {job.name}",
                message=f"{job.description} Dernier succès : {timezone.localtime(last_success):%d/%m/%Y %H:%M}. Vérifie le service concerné.",
            )
        except Exception:
            logger.exception("Could not record the stale alert of job %s", job.name)


def run_due_jobs(force=False):
    results = {}
    for job in registered_jobs():
        if job.external:
            _watch_external(job)
        else:
            results[job.name] = run_job(job, force=force)
    return results


def job_health(now=None):
    """Status of every registered job, for the health endpoint."""
    now = now or timezone.now()
    runs = {run.name: run for run in ScheduledJobRun.objects.all()}
    report = {}
    for job in registered_jobs():
        run = runs.get(job.name)
        last_success = run.last_success_at if run else None
        report[job.name] = {
            "interval_seconds": job.interval_seconds,
            "last_success_at": last_success.isoformat() if last_success else None,
            "consecutive_failures": run.consecutive_failures if run else 0,
            "stale": last_success is None or last_success < now - job.stale_after,
            "failing": bool(run and run.consecutive_failures and (job.external or run.consecutive_failures >= 3)),
        }
    return report
