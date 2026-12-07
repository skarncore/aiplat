from dataclasses import dataclass


@dataclass
class Order:
    id: str
    amount: int
    status: str = "new"
