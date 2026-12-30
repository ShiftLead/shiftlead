# The builder's runs

One row per complete run of `pdm run judge builder --profile <p> --model <id> --go` (design §4.9b *A builder's
fitness, before it builds*, TD-3454): the date; the profile; the tool and its version; the model; the brief's and the
set's hashes; which run of that tool, model, brief and set it is; the attempts passed and unfinished; the cases failed
on every attempt; the median tokens and minutes of an attempt; and whether the bar holds. A run with `--brief` is a
comparison and adds no row. Each run's record is `builder/<date>-<profile>-<model>.json`.

**The bar:** 20 of the 24 attempts pass, and no case fails all three. The first complete run of a tool, model, brief
and set counts.

| date | profile | tool | model | brief | set | run | passed | unfinished | cases failed | tokens | minutes | holds |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
