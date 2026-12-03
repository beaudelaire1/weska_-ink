from django.db import models


class ScheduledJobRun(models.Model):
    """Last execution of each periodic job, so the team can see that background work runs."""

    name = models.CharField("tâche", max_length=64, unique=True)
    last_started_at = models.DateTimeField("dernier démarrage", null=True, blank=True)
    last_finished_at = models.DateTimeField("dernière fin", null=True, blank=True)
    last_success_at = models.DateTimeField("dernier succès", null=True, blank=True)
    last_result = models.CharField("dernier résultat", max_length=255, blank=True)
    last_error = models.TextField("dernière erreur", blank=True)
    consecutive_failures = models.PositiveIntegerField("échecs consécutifs", default=0)
    run_count = models.PositiveIntegerField("exécutions", default=0)

    class Meta:
        ordering = ["name"]
        verbose_name = "tâche planifiée"
        verbose_name_plural = "tâches planifiées"

    def __str__(self):
        return self.name
