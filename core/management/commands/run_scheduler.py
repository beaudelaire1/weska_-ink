import signal
import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections

from core.jobs import registered_jobs, run_due_jobs


class Command(BaseCommand):
    help = (
        "Exécute les tâches de fond (expiration des réservations, envoi et relance des e-mails). "
        "Sans option, tourne en continu (service « worker »). Avec --once, exécute les tâches dues "
        "puis s'arrête (planificateur de l'hébergeur, cron)."
    )

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Exécuter les tâches dues une seule fois puis quitter.")
        parser.add_argument("--force", action="store_true", help="Avec --once : exécuter toutes les tâches même si elles ne sont pas dues.")
        parser.add_argument("--tick", type=int, default=15, help="Secondes entre deux vérifications en mode continu.")

    def handle(self, *args, once=False, force=False, tick=15, **options):
        if once:
            self._report(run_due_jobs(force=force))
            return
        stop = {"requested": False}

        def request_stop(signum, frame):
            stop["requested"] = True

        signal.signal(signal.SIGTERM, request_stop)
        signal.signal(signal.SIGINT, request_stop)
        names = ", ".join(f"{job.name} ({job.interval_seconds} s)" for job in registered_jobs())
        self.stdout.write(f"Planificateur démarré : {names}.")
        while not stop["requested"]:
            close_old_connections()
            try:
                run_due_jobs()
            finally:
                close_old_connections()
            for _ in range(max(1, tick)):
                if stop["requested"]:
                    break
                time.sleep(1)
        self.stdout.write("Planificateur arrêté proprement.")

    def _report(self, results):
        labels = {True: "ok", False: "échec", None: "pas encore due"}
        for name, result in results.items():
            self.stdout.write(f"{name} : {labels[result]}")
