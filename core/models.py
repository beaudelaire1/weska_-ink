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


class SiteContent(models.Model):
    """Texts of the public site edited from the management area (single row, see ``SiteContent.load``)."""

    announcement_left = models.CharField(
        "bandeau, partie gauche", max_length=90, default="Tatouages temporaires · Guyane française",
    )
    announcement_right = models.CharField(
        "bandeau, partie droite", max_length=90, blank=True, default="Commande en ligne · retrait gratuit en Guyane",
    )
    updated_at = models.DateTimeField("modifié le", auto_now=True)

    class Meta:
        verbose_name = "contenus du site"
        verbose_name_plural = "contenus du site"

    def __str__(self):
        return "Contenus du site"

    @classmethod
    def load(cls):
        content, _ = cls.objects.get_or_create(pk=1)
        return content


class FaqEntry(models.Model):
    """Question added by the team below the built-in FAQ answers (delivery, payment, pickup)."""

    question = models.CharField("question", max_length=200)
    answer = models.TextField("réponse", help_text="Texte simple. Un saut de ligne crée un nouveau paragraphe.")
    display_order = models.PositiveSmallIntegerField("ordre", default=0)
    is_published = models.BooleanField("publiée", default=True)
    updated_at = models.DateTimeField("modifiée le", auto_now=True)

    class Meta:
        ordering = ["display_order", "pk"]
        verbose_name = "question fréquente"
        verbose_name_plural = "questions fréquentes"

    def __str__(self):
        return self.question
