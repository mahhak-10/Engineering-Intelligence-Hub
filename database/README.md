# Database migrations and retrieval variants

Apply the ordered SQL files in `migrations/` using the Supabase SQL editor or
the project's migration runner. The migrations are idempotent and additive.
The `documents`, `chunks`, `conversations`, `messages`, and `eval_runs` tables
are the persisted data model. `public.chunks` remains the v0.0.2-compatible
retrieval table.

## Ablations

`evaluation/run_ablation.py --dry-run` prints the experiment matrix. `--run`
creates a separate `abl_<8 hex>.chunks` table for each configuration, embeds
its chunks through the local content/model cache, evaluates against that
schema, writes JSON, and appends the run to `public.eval_runs`. It does not
write into `public.chunks`. Remove a variant only with the explicit
`--cleanup-schema abl_<8 hex>` command.

## Promoting a selected configuration

Do not update or truncate `public.chunks` in place. After the ablation report
selects a config, record it in `evaluation/selected_retrieval_config.json`,
create a versioned table such as `public.chunks_cfg_<8 hex>` from the chosen
isolated schema, verify row count and indexes, and switch the backend table
name through an explicit configuration flag. Keep `public.chunks` and the
`v0.0.2` tag available for reproducibility. A promotion migration must contain
the exact selected config hash and table name; do not apply a placeholder
config before the evaluations have run.
# Uploaded documents and conversation history

Apply `migrations/20261106_001_web_mvp.sql` after the core data-model and eval-runs migrations. It adds columns and indexes. The upload library is scoped to rows with `repo='uploads'` and `source_path` under `uploads/`; document deletion is restricted to those rows. Review the target schema before applying.
