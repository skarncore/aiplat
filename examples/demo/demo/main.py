from .repository import OrderRepository
from .service import OrderService


def main() -> None:
    service = OrderService(OrderRepository())
    order = service.create_order("demo-1", 1500)
    print(order.id, order.amount, order.status)


if __name__ == "__main__":
    main()
