# Walkthrough: data generator and planning engine (V1 steps 1 and 2)

Read the code in this order. Each file is short. Try to explain each one out loud before moving on.

## 1. `src/copilot/models.py`: what the world looks like

Plain Python objects (dataclasses). A `Dataset` holds suppliers, items, the bill of materials (BOM),
stock, customer orders and orders already on the way.

Ideas to be able to explain:
- Why items have three kinds: finished (sold), subassembly (made in-house), raw (bought).
- What `lot_size` means: orders come in multiples, so a shortfall of 40 with lot size 25 becomes 50.
- Low-level codes: why we plan the top of the BOM first. A component can be used at several levels,
  so it is planned only after all its parents (see `low_level_codes` and its test).

## 2. `src/copilot/data/generator.py`: making believable data

- The seed makes the data repeatable (same seed, same data).
- Demand has a seasonal wave and random noise (`lognormvariate`).
- Safety stock and starting stock come from the average daily demand, so numbers make sense.
- Chennai has three suppliers on purpose, so a "Chennai port closed" story has an effect.

## 3. `src/copilot/planning/engine.py`: the planner

The module docstring lists the steps. The core loop is in `plan()`:
1. Customer orders become requirements.
2. Items are handled top-down. Each requirement takes stock first, then open receipts.
3. Any shortfall becomes a planned order, rounded up to the lot size.
4. A planned order creates requirements for its components (BOM explosion), dated at its release date.
5. `_resolve` works out what is really possible: an order cannot start in the past or before its
   components arrive. Lateness then flows up to the customer orders.
6. `_trace` follows a late order back to the root cause item.

Key words, in your own words in `notes/glossary.md`: netting, BOM explosion, lead time,
safety stock, reorder point, release date, need date.

## 4. Tests

`tests/test_engine.py` builds tiny supply chains with answers worked out by hand. Read the comments.
They are the best way to see what the engine is supposed to do. One test failed on my first run
because my own hand calculation was wrong (the engine gives scarce stock to the earliest-due order).
That is normal: the test forced me to think the rule through properly.

## Try it

```
.venv/bin/python scripts/run_baseline.py
.venv/bin/python -m pytest -q
```

## Questions to test yourself

1. Stock is 20, an order for 60 is due on day 30, lead time 5, lot size 25. What gets planned, and when is it released?
2. Why does the engine not let an order use safety stock?
3. A raw material takes 30 days. A customer wants the finished product in 20. Why is the order late, and by how much if the finished product takes 5 days?
4. Why do we sort items by low-level code and not just by name?
5. Why can one late raw-material order make a second customer order late as well?
