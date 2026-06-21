# costrep-cli

Reads a JSONL log of API calls and a small prices file, then prints per-day and
per-model cost tables. Standard library only; no network access and no database.

```
python -m costrep usage.jsonl --prices prices.json
```

Prices are quoted per million tokens:

```
{
  "models": {
    "gpt-4o-mini": {"input": 0.15, "output": 0.6}
  }
}
```

Tests: `python -m unittest discover -s tests`
