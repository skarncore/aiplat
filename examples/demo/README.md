# Demo project

Мини-приложение для демонстрации aiplat: граф кода, память, задачи и
context pack. Без внешних зависимостей — только стандартная библиотека
Python.

```sh
aiplat --root . index
aiplat --root . brief
aiplat --root . find create_order
aiplat --root . callers 'demo.service.OrderService#create_order(str, int)'
```
