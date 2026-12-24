"""合成实现证据。本文件只用于固定提交行锚点。"""


def health():
    return {"status": "up"}


def create_order(orders, run_id, order_id):
    orders[run_id] = {"run_id": run_id, "order_id": order_id, "status": "pending"}
    return orders[run_id]


def get_order(orders, run_id):
    return orders.get(run_id)


def remove_order(orders, run_id):
    orders.pop(run_id, None)
