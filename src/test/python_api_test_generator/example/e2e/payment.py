"""合成实现证据。本文件只用于固定提交行锚点。"""


def health():
    return {"status": "up"}


def pay_order(orders, payments, run_id, order_id):
    if orders[run_id]["order_id"] != order_id:
        raise ValueError("订单标识未关联")
    payments[run_id] = {"run_id": run_id, "order_id": order_id, "status": "paid"}
    orders[run_id]["status"] = "paid"
    return payments[run_id]


def get_payment(payments, run_id):
    return payments.get(run_id)


def remove_payment(payments, run_id):
    payments.pop(run_id, None)
