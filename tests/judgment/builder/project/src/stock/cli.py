"""The command line."""

import argparse
import sys
from datetime import date
from pathlib import Path

from stock import export, reports, service, show
from stock.errors import StockError
from stock.money import parse_amount
from stock.parsing import parse_code, parse_day, parse_level, parse_quantity
from stock.store import Store


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="stock", description="A small stock keeper.")
    ap.add_argument("--file", default="stock.json", type=Path, help="the data file")
    commands = ap.add_subparsers(dest="command", required=True)

    add = commands.add_parser("add", help="add an item")
    add.add_argument("code")
    add.add_argument("name")
    add.add_argument("--unit", default="0", help="the unit price")
    add.add_argument("--reorder", default="0", help="order when on hand is at or below this")

    change = commands.add_parser("change", help="change an item's name, price or reorder level")
    change.add_argument("code")
    change.add_argument("--name")
    change.add_argument("--unit")
    change.add_argument("--reorder")

    for verb, text in (
        ("receive", "stock came in"),
        ("issue", "stock went out"),
        ("adjust", "set right what a count found"),
    ):
        move = commands.add_parser(verb, help=text)
        move.add_argument("code")
        move.add_argument("quantity")
        move.add_argument("--note", default="")
        move.add_argument("--day", help="YYYY-MM-DD, today where not given")

    commands.add_parser("list", help="every item")
    one = commands.add_parser("show", help="one item")
    one.add_argument("code")
    commands.add_parser("low", help="what needs ordering")
    commands.add_parser("value", help="what the stock is worth")
    past = commands.add_parser("history", help="an item's movements")
    past.add_argument("code")
    out = commands.add_parser("export", help="the items as CSV")
    out.add_argument("path", type=Path)
    return ap


def change_store(store: Store, args: argparse.Namespace) -> list[str]:
    """A command that writes. Returns what to print; the caller saves."""
    code = parse_code(args.code)
    if args.command == "add":
        item = service.add_item(
            store, code, args.name, parse_amount(args.unit), parse_level(args.reorder)
        )
    elif args.command == "change":
        item = service.change_item(
            store,
            code,
            args.name,
            None if args.unit is None else parse_amount(args.unit),
            None if args.reorder is None else parse_level(args.reorder),
        )
    else:
        day = parse_day(args.day) if args.day else date.today()
        quantity = parse_quantity(args.quantity, signed=args.command == "adjust")
        move = getattr(service, args.command)
        item = move(store, code, quantity, day, args.note)
    return [show.item_line(item)]


def read_store(store: Store, args: argparse.Namespace) -> list[str]:
    """A command that only reads."""
    if args.command == "list":
        return [show.item_line(i) for i in store.sorted()]
    if args.command == "show":
        return show.item_detail(store.get(parse_code(args.code)))
    if args.command == "low":
        return show.low_report(reports.low_items(store.sorted()))
    if args.command == "value":
        return show.value_report(store.sorted())
    if args.command == "history":
        return show.history_report(store.get(parse_code(args.code)))
    count = export.write_csv(args.path, store.sorted())
    return [f"wrote {count} items to {args.path}"]


WRITES = ("add", "change", "receive", "issue", "adjust")


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        store = Store.open(args.file)
        if args.command in WRITES:
            lines = change_store(store, args)
            store.save()
        else:
            lines = read_store(store, args)
    except StockError as e:
        print(f"stock: {e}", file=sys.stderr)
        return 1
    for line in lines:
        print(line)
    return 0
