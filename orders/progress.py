"""Customer-facing progress of an order, shared by the customer area and the e-mails."""
from .models import Order


def order_steps(order):
    """Visual progress of an order: list of {label, state, date}; empty for cancelled or refunded orders."""
    if order.status in (Order.Status.CANCELLED, Order.Status.REFUNDED):
        return []
    delivery = order.fulfillment == Order.Fulfillment.DELIVERY
    plan = [
        (Order.Status.PAID, "Confirmée"),
        (Order.Status.PROCESSING, "En préparation"),
        (Order.Status.READY, "Prête à livrer" if delivery else "Prête à retirer"),
        (Order.Status.COMPLETED, "Livrée" if delivery else "Retirée"),
    ]
    dates = {}
    for event in order.status_history.all():
        dates[event.new_status] = event.created_at
    statuses = [status for status, _ in plan]
    current = statuses.index(order.status) if order.status in statuses else -1
    steps = []
    for index, (status, label) in enumerate(plan):
        state = "done" if index < current or (index == current and status == Order.Status.COMPLETED) else "current" if index == current else "upcoming"
        date = dates.get(status) or (order.created_at if status == Order.Status.PAID and current >= 0 else None)
        steps.append({"label": label, "state": state, "date": date if state != "upcoming" else None})
    return steps
