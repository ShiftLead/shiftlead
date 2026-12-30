# stock

A small command-line stock keeper.

```sh
python3 -m stock add BOLT-M6 "M6 bolt" --unit 0.12 --reorder 100
python3 -m stock receive BOLT-M6 500 --note "supplier order 14"
python3 -m stock issue BOLT-M6 40 --note "bench 2"
python3 -m stock show BOLT-M6
python3 -m stock low
python3 -m stock value
python3 -m stock history BOLT-M6
python3 -m stock export items.csv
```

The data is one JSON file, `stock.json` in the current directory; `--file` names another.
