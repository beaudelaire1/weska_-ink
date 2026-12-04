"""The demo catalogue command: complete products, every status, safe to run twice."""
import io
import shutil
import tempfile

from django.core.management import call_command
from django.test import TestCase, override_settings

from catalog.models import Product, ProductImage
from core.testing import TEST_STORAGES

MEDIA = tempfile.mkdtemp()


@override_settings(STORAGES=TEST_STORAGES, MEDIA_ROOT=MEDIA)
class SeedDemoTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def test_creates_a_complete_catalogue_and_can_run_again(self):
        call_command("seed_demo", stdout=io.StringIO())
        call_command("seed_demo", stdout=io.StringIO())
        self.assertEqual(Product.objects.count(), 12)
        self.assertEqual(ProductImage.objects.count(), 24)
        self.assertFalse(Product.objects.filter(image="").exists())
        self.assertEqual(set(Product.objects.values_list("status", flat=True)), {"PUBLISHED", "DRAFT", "UNAVAILABLE"})
        rose = Product.objects.get(sku="WI-BOT-101")
        self.assertTrue(rose.description and rose.application_instructions and rose.precautions)
        self.assertEqual(rose.stock.quantity_on_hand, 40)
        self.assertEqual(self.client.get(rose.get_absolute_url()).status_code, 200)
