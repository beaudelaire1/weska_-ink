import tempfile
from io import StringIO
from pathlib import Path

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings

from catalog.models import Collection, Product
from inventory.models import StockItem
from orders.models import Customer

ADMIN_ENV = {"WESKA_ADMIN_USERNAME": "patronne", "WESKA_ADMIN_EMAIL": "admin@weska-ink.fr", "WESKA_ADMIN_PASSWORD": "Une-phrase-de-passe-solide-42"}


def run(*args):
    out = StringIO()
    call_command(*args, stdout=out)
    return out.getvalue()


class EnsureAdminTests(TestCase):
    def setUp(self):
        call_command("setup_roles", verbosity=0)

    def test_without_username_nothing_happens(self):
        with self.settings(), _env({"WESKA_ADMIN_USERNAME": ""}):
            self.assertIn("aucun compte", run("ensure_admin"))
        self.assertFalse(get_user_model().objects.exists())

    def test_creates_then_restores_the_account(self):
        with _env(ADMIN_ENV):
            self.assertIn("créé", run("ensure_admin"))
            user = get_user_model().objects.get(username="patronne")
            self.assertTrue(user.is_superuser and user.is_staff and user.is_active)
            self.assertTrue(user.groups.filter(name="Administrateurs").exists())
            self.assertIn("vérifié", run("ensure_admin"))

            user.is_active = user.is_superuser = False
            user.set_password("autre-chose-encore-123")
            user.save()
            self.assertIn("rétabli", run("ensure_admin"))
        user.refresh_from_db()
        self.assertTrue(user.is_active and user.is_superuser)
        self.assertTrue(user.check_password(ADMIN_ENV["WESKA_ADMIN_PASSWORD"]))

    def test_weak_password_is_refused(self):
        with _env({**ADMIN_ENV, "WESKA_ADMIN_PASSWORD": "123"}), self.assertRaises(CommandError):
            call_command("ensure_admin")
        self.assertFalse(get_user_model().objects.exists())


class ShopDataTransferTests(TestCase):
    def setUp(self):
        call_command("setup_roles", verbosity=0)
        self.media = tempfile.TemporaryDirectory()
        self.addCleanup(self.media.cleanup)
        self.override = override_settings(MEDIA_ROOT=self.media.name)
        self.override.enable()
        self.addCleanup(self.override.disable)
        User = get_user_model()
        staff = User.objects.create_user("equipe", "equipe@weska-ink.fr", "mot-de-passe-equipe-1", is_staff=True)
        staff.groups.add(Group.objects.get(name="Gestionnaires"))
        client = User.objects.create_user("client-1", "client@example.com", "mot-de-passe-client-1")
        Customer.objects.create(email="client@example.com", user=client)
        collection = Collection.objects.create(name="Botanique", slug="botanique")
        product = Product.objects.create(sku="WI-T-1", name="Rose", slug="rose", collection=collection, price="10.00")
        product.image.save("rose.webp", _file(b"image-rose"))
        StockItem.objects.filter(product=product).update(quantity_on_hand=7)
        self.archive = Path(self.media.name) / "export.tar.gz"
        run("export_shop_data", str(self.archive))

    def _wipe(self):
        StockItem.objects.all().delete()
        Product.objects.all().delete()
        Collection.objects.all().delete()
        Customer.objects.all().delete()
        get_user_model().objects.all().delete()
        (Path(self.media.name) / "products").exists() and [p.unlink() for p in (Path(self.media.name) / "products").iterdir()]

    def test_round_trip_keeps_shop_and_team_but_no_customers(self):
        self._wipe()
        with _env(ADMIN_ENV):
            output = run("import_shop_data", str(self.archive))
        self.assertIn("Import terminé", output)
        product = Product.objects.get(sku="WI-T-1")
        self.assertEqual(product.collection.name, "Botanique")
        self.assertEqual(product.stock.quantity_on_hand, 7)
        self.assertEqual(product.image.read(), b"image-rose")
        User = get_user_model()
        self.assertEqual(set(User.objects.values_list("username", flat=True)), {"equipe", "patronne"})
        equipe = User.objects.get(username="equipe")
        self.assertTrue(equipe.check_password("mot-de-passe-equipe-1"))
        self.assertTrue(equipe.groups.filter(name="Gestionnaires").exists())
        self.assertFalse(Customer.objects.exists())
        Product.objects.create(sku="WI-T-2", name="Après import", slug="apres-import", price="5.00")

    def test_import_refuses_a_shop_that_already_has_products(self):
        with self.assertRaises(CommandError):
            call_command("import_shop_data", str(self.archive))


def _file(content):
    from django.core.files.base import ContentFile

    return ContentFile(content)


class _env:
    def __init__(self, values):
        self.values = values

    def __enter__(self):
        import os

        self.saved = {key: os.environ.get(key) for key in self.values}
        os.environ.update(self.values)

    def __exit__(self, *exc):
        import os

        for key, value in self.saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
