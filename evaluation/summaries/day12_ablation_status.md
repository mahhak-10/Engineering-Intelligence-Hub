# Day 12 — ablation status

The requested ablation grid was not run. Rebuilding the corpus variants safely requires a parameterized chunking path and embeddings in isolated schemas; neither is present in this checkout. The existing chunk pipeline has per-language structural splitting with hard-coded token limits, and its `cl100k_base` encoder attempted a network download during test collection because the local cache is missing. I did not approximate token counts or alter the live `public.chunks` table.

The source-cap and top-k comparisons in the Day 11 report are retrieval-only observations over the same 641 chunks; they are not substitutes for the requested chunk-size, overlap, or header-prefix ablations. No recommended chunk configuration is declared from these partial observations. The live table and v0.0.2 tag are unchanged.

To complete Day 12, first make chunking parameters explicit and deterministic, ensure the tokenizer is locally available, and build variant tables in a dedicated ablation schema. Cache embedding vectors by exact chunk text/model, validate each variant table, then evaluate the strongest vector configuration. The current workspace’s Git metadata is read-only, which also prevents the brief’s required per-task commits.
