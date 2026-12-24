"""可运行的预约名额示例，只使用 Python 3.11+ 标准库。"""

import argparse
import sqlite3
from contextlib import closing
from operator import call as dispatch


CAPACITY = 2
DATABASE = "appointments.sqlite3"


def reserve_slot(slot_id: str) -> str:
    with closing(sqlite3.connect(DATABASE)) as database, database:
        database.execute("BEGIN IMMEDIATE")
        booked, = database.execute(
            "SELECT COUNT(*) FROM t_appointment WHERE slot_id = ?", (slot_id,)
        ).fetchone()
        if booked >= CAPACITY:
            return "名额已满"
        database.execute("INSERT INTO t_appointment (slot_id) VALUES (?)", (slot_id,))
        database.commit()
        return "预约已登记"


def request_appointment(slot_id: str) -> str:
    return dispatch(reserve_slot, slot_id)


def main() -> None:
    parser = argparse.ArgumentParser(prog="appointment-service")
    commands = parser.add_subparsers(required=True)
    booking = commands.add_parser("book", help="登记预约名额")
    booking.add_argument("slot_id")
    booking.set_defaults(func=request_appointment)
    arguments = parser.parse_args()

    with closing(sqlite3.connect(DATABASE)) as database, database:
        database.execute("CREATE TABLE IF NOT EXISTS t_appointment (slot_id TEXT NOT NULL)")
    print(arguments.func(arguments.slot_id))


if __name__ == "__main__":
    main()
