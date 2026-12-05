"""Session cart.

The session only stores ``{product_id: quantity}`` in the order items were added. Every read
re-checks the catalogue: a product that was unpublished or sold out leaves the cart, a quantity
above the available stock is lowered, and each of these corrections is reported once through
``notices`` so the customer is told instead of seeing numbers change silently.
"""
from dataclasses import dataclass

from django.utils.functional import cached_property

from catalog.models import Product

MAX_LINE_QUANTITY = 99


@dataclass(frozen=True)
class CartLine:
    product: Product
    quantity: int
    available: int

    @property
    def unit_price_cents(self):
        return self.product.price_cents

    @property
    def line_total_cents(self):
        return self.unit_price_cents * self.quantity

    @property
    def max_quantity(self):
        return min(self.available, MAX_LINE_QUANTITY)

    @property
    def at_max(self):
        return self.quantity >= self.max_quantity

    # Templates and order creation use the dict-style rows of the previous implementation.
    def __getitem__(self, key):
        return getattr(self, key)


class Cart:
    session_key = "weska_cart"

    def __init__(self, request):
        self.session = request.session
        self.data = self.session.setdefault(self.session_key, {})
        self.notices = []

    def save(self):
        self.session[self.session_key] = self.data
        self.session.modified = True
        self.__dict__.pop("items", None)

    @staticmethod
    def _available(product):
        stock = getattr(product, "stock", None)
        return max(0, stock.available) if stock else 0

    def add(self, product, quantity=1):
        """Add up to ``quantity`` units within the available stock; return how many were added."""
        key = str(product.pk)
        current = int(self.data.get(key, 0))
        target = min(current + max(0, quantity), self._available(product), MAX_LINE_QUANTITY)
        added = max(0, target - current)
        if target > 0:
            self.data[key] = target
            self.save()
        return added

    def set_quantity(self, product_id, quantity):
        key = str(product_id)
        product = Product.objects.filter(pk=product_id, status=Product.Status.PUBLISHED).select_related("stock").first()
        available = self._available(product) if product else 0
        if quantity <= 0 or not available:
            self.data.pop(key, None)
        else:
            self.data[key] = min(quantity, available, MAX_LINE_QUANTITY)
        self.save()

    def remove(self, product_id):
        self.data.pop(str(product_id), None)
        self.save()

    def clear(self):
        self.data = {}
        self.save()

    @cached_property
    def items(self):
        wanted = {int(key): int(qty) for key, qty in self.data.items() if str(key).isdigit() and int(qty) > 0}
        products = {
            product.pk: product
            for product in Product.objects.filter(pk__in=wanted, status=Product.Status.PUBLISHED).select_related("stock", "collection")
        }
        lines, changed = [], False
        for product_id, quantity in wanted.items():  # keeps the order in which items were added
            product = products.get(product_id)
            available = self._available(product) if product else 0
            if not available:
                self.data.pop(str(product_id), None)
                changed = True
                if product:
                    self.notices.append(f"« {product.name} » n'est plus disponible et a été retiré de ton panier.")
                continue
            if quantity > min(available, MAX_LINE_QUANTITY):
                quantity = min(available, MAX_LINE_QUANTITY)
                self.data[str(product_id)] = quantity
                changed = True
                self.notices.append(f"Il ne reste que {available} « {product.name} » : la quantité a été ajustée.")
            lines.append(CartLine(product=product, quantity=quantity, available=available))
        if changed:
            self.session[self.session_key] = self.data
            self.session.modified = True
        return lines

    @property
    def total(self):
        return sum(line.line_total_cents for line in self.items)

    @property
    def count(self):
        return sum(line.quantity for line in self.items)

    def line_for(self, product_id):
        return next((line for line in self.items if line.product.pk == product_id), None)
