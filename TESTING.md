# Test commands

Run the offline unit suite with:

```powershell
.\scripts\test.ps1
```

Run the HTTP integration probe against a running API with:

```powershell
.\scripts\test.ps1 -Live
```

The `cl100k_base` tokenizer data is stored under `data/tokenizers` and is
loaded from the repository cache, so unit tests do not need network access.
