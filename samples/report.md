# Weekly report

A sample document to check how **mdview** renders. Edit and save it: the window follows.

## Table

| Service | Status | Latency (ms) | Notes |
|:--------|:------:|-------------:|:------|
| api     | ok     |           42 | `GET /health` answers 200 |
| worker  | slow   |          910 | the queue grows after the *nightly* import |
| web     | ok     |           18 | — |

## Code

```python
def total(items: list[dict]) -> float:
    """Sum the amounts, skipping drafts."""
    return sum(i["amount"] for i in items if not i.get("draft"))
```

```bash
git fetch && git status -sb
```

## Tasks

- [x] render tables
- [ ] read the [other notes](notes.md) (opens in its own window)
- [ ] jump to the [accents](#testo-in-italiano) section

## Image

![A small diagram](diagram.svg)

## Testo in italiano

> Perché la città è così: più «virgolette», trattini — e l'apostrofo.

Bare links work too: https://commonmark.org/help/.
