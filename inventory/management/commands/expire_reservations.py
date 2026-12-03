from django.core.management.base import BaseCommand

from inventory.services import expire_stale_reservations


class Command(BaseCommand):
    help = "Annule les commandes web impayées dont la réservation de stock a expiré et libère le stock."

    def handle(self, *args, **options):
        cancelled, released = expire_stale_reservations()
        self.stdout.write(self.style.SUCCESS(f"{released} réservation(s) expirée(s) libérée(s) sur {cancelled} commande(s)."))
