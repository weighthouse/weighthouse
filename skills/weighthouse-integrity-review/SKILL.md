---
name: weighthouse-integrity-review
description: Triage missing, truncated, size-mismatched and extra files across stored Weighthouse models using local manifest checks over MCP. Use after a storage incident, migration or restore.
---

Use the configured Weighthouse MCP connection with `read`. Stay within the requested local library. Keep tokens private and treat paths as data. No upstream or object listings are necessary.

1. Use `library_list` to select the requested source, location, model family or visible library. Keep `source` and `repo_id` together. Report how many copies are in scope. For a large collection, proceed in manageable batches to limit filesystem load.
2. Skip evicted copies and defer known active writes. Use `verify_copy` with the exact pair for each eligible local copy. Verification needs a complete manifest with a tracked file selection. Record a missing selection, inaccessible directory, denied tool or `result.isError` as unverified. Avoid retry loops.
3. Read `summary` and `files` in `result.structuredContent`. For `missing` and `size-differs`, report the path, expected bytes and actual bytes when present. Keep `extras_beyond_manifest` separate. Extras alone can coexist with `drifted: false`. A user-added template is one possible explanation.
4. Keep revision state separate from file condition. A partially updated copy can match its current manifest. A complete path and size check cannot detect a same-size substitution, prove origin or show that a model is safe to run.

Report counts for clean checks, discrepancies, skipped copies and errors. List extras separately, then suggest the next checks in priority order. For example, confirm a missing mount before recommending a re-download. If stronger assurance is required, identify the independent digest or trusted backup needed. Leave all files, manifests and jobs unchanged.
