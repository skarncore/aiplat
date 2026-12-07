from .models import Order


class OrderRepository:
    def __init__(self) -> None:
        self._items: dict[str, Order] = {}

    def save(self, order: Order) -> Order:
        self._items[order.id] = order
        return order

    def get(self, order_id: str) -> Order | None:
        return self._items.get(order_id)

    def all(self) -> list[Order]:
        return list(self._items.values())
