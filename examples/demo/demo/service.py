from .models import Order
from .repository import OrderRepository


class OrderService:
    def __init__(self, repository: OrderRepository) -> None:
        self.repository = repository

    def create_order(self, order_id: str, amount: int) -> Order:
        order = Order(id=order_id, amount=amount)
        return self.repository.save(order)

    def cancel_order(self, order_id: str) -> Order:
        order = self.repository.get(order_id)
        if order is None:
            raise KeyError(f"order not found: {order_id}")
        order.status = "cancelled"
        return self.repository.save(order)
