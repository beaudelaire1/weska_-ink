from django.conf import settings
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


class ContactMessage(models.Model):
    """Message envoyé par le formulaire de contact : enregistré avant tout envoi d'e-mail,
    pour qu'aucune demande ne se perde si la messagerie est indisponible."""

    class Status(models.TextChoices):
        NEW = "NEW", "Nouveau"
        HANDLED = "HANDLED", "Traité"

    full_name = models.CharField("nom", max_length=160)
    email = models.EmailField("e-mail", max_length=254)
    phone = models.CharField("téléphone", max_length=40, blank=True)
    subject = models.CharField("sujet", max_length=20)
    subject_label = models.CharField("intitulé du sujet", max_length=160)
    message = models.TextField("message")
    status = models.CharField("statut", max_length=8, choices=Status.choices, default=Status.NEW, db_index=True)
    created_at = models.DateTimeField("reçu le", auto_now_add=True, db_index=True)
    handled_at = models.DateTimeField("traité le", null=True, blank=True)
    handled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name="traité par", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
    )

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "message de contact"
        verbose_name_plural = "messages de contact"

    def __str__(self):
        return f"{self.full_name} · {self.subject_label}"


class OutgoingEmail(models.Model):
    """Account e-mail (verification, password reset, security notice) waiting for the worker.

    The request only records the message; the worker sends it and retries with the same
    delays as team notifications, so a slow or blocked SMTP server never holds up a page.
    A row is deleted as soon as its e-mail is sent: the links it carries are secrets.
    """

    class Status(models.TextChoices):
        PENDING = "PENDING", "En attente"
        SENDING = "SENDING", "En cours"
        FAILED = "FAILED", "Échec"

    subject = models.CharField("objet", max_length=255)
    from_email = models.CharField("expéditeur", max_length=255)
    to = models.JSONField("destinataires", default=list)
    reply_to = models.JSONField("répondre à", default=list, blank=True)
    body = models.TextField("texte")
    html_body = models.TextField("HTML", blank=True)
    status = models.CharField("état", max_length=8, choices=Status.choices, default=Status.PENDING, db_index=True)
    attempts = models.PositiveSmallIntegerField("tentatives", default=0)
    last_attempt_at = models.DateTimeField("dernière tentative", null=True, blank=True)
    last_error = models.TextField("dernière erreur", blank=True)
    created_at = models.DateTimeField("créé le", auto_now_add=True)

    class Meta:
        ordering = ["created_at", "pk"]
        verbose_name = "e-mail de compte en attente"
        verbose_name_plural = "e-mails de compte en attente"

    def __str__(self):
        return f"{self.subject} → {', '.join(self.to)}"
