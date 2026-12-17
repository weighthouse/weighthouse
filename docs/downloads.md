# Downloads

## Download modes

Choose what you want on the model page, start downloading, and safely close your browser. The queue runs on the server so you don't have to worry about it.

| Mode | Selection |
| --- | --- |
| Full repository | All files at the resolved revision, subject to exclusions |
| SafeTensors | `*.safetensors` and the usual metadata files |
| One GGUF | The GGUF you select and the usual metadata files |
| Metadata only | Configuration, tokenizer and documentation patterns |
| Custom | At least one include pattern and any excludes you need |

For a custom selection, try `*.safetensors, *.json, tokenizer*` in the include field. To skip legacy weights in a broader selection, try `*.bin, *.pt, *.pth` in the exclude field. Review the selected files, especially for multi-part weights.

## Gated and private models

Accept the repository's terms using the account that will fetch the model. Set a read token in the server's `.env` (`HF_TOKEN` for Hugging Face or `MODELSCOPE_API_TOKEN` for ModelScope) and run `docker compose up -d`. See [Sources](sources.md) for named profiles.

These are installation credentials. Users who can queue downloads use the configured source's access. The upstream service can deny a request during planning or during transfer. Being able to browse a model card doesn't establish access to its weights.

## Revisions

Choose a revision when downloading. A branch or tag can change over time. Weighthouse resolves the request to a commit when it plans the job and uses that revision for the transfer. The managed copy's `.modelmanifest.json` records the source, resolved revision and selected files.

## Which revision is on disk?

Say you've got 180 GB of weights on the NAS. Somebody fixed the chat template upstream and replaced the weights in the same release. You just want the template.

Review the diff and select the template file. Once it finishes, the **job** is complete. The **copy** is **Partially updated**. As long as tracked changes are outstanding, neither commit describes your selection.

| What you want to know | Where to look |
| --- | --- |
| Which files did I select? | `selection.files`, including the upstream content IDs when available |
| Where did I start and what was I updating to? | `update.from_sha` and `update.to_sha` in the latest update record |
| What's left from that update? | `update.pending_paths` |
| Can I report one pinned revision? | `sha` is null for a mixed copy. Watched keeps it in **Needs attention**. |

When you apply the remaining changes, Weighthouse records a single SHA again for the current selection. Review the new diff first if upstream has changed in the meantime. The manifest describes the last managed operation but it can't tell you which files a running inference process loaded or whether someone edited a file by hand.

**Requesting a revision from Weighthouse Hub is still a little different.** In 2.2.0 Weighthouse Hub serves the stored copy, even if a client asks for a different revision. [Check the stored revision before deployment](hub.md#which-revision-does-a-client-get).

## Watch and updates

A download normally adds to the watch list. You can also watch a repository before downloading it. The default check interval is 120 minutes (`WATCH_POLL_MINUTES`). A watch compares against the source's default branch, even when you originally downloaded a particular commit.

Open **Watched** and review the file diff. Weighthouse compares recorded content IDs with upstream and checks for missing tracked files. It reports changes, additions covered by your selection, missing files, and upstream removals. An unknown content ID can cause a file to appear changed. A watch never automatically applies the diff. And even when you update all available files, an upstream removal leaves your local file in place.

Tracked updates need a local copy with a tracked manifest and an enabled source. Restore an evicted S3 copy first. Uploaded repositories have no upstream to check.

## What does Verify check?

Verify compares the files on disk with the manifest. It reports missing files, size differences and unexpected files without contacting the upstream model source. Two different files can have the same size. This check doesn't hash every byte or authenticate the publisher. See [Security](security.md#what-does-verification-prove).

## Cancel and resume

Pause a job to keep its place for later. Resume requeues it. Cancel ends the job and leaves downloaded files on disk. To try again, queue the same selection. Keep the client's local metadata alongside the files so it can reuse completed work.

## Interrupted files

**Does Weighthouse resume interrupted downloads?** Yes. Completed files can be reused across interruptions and restarts. The Hugging Face or ModelScope client decides whether it can continue an individual partial file. If it can't establish that the partial file is still valid, it starts that file over.

## Performance and resources

Transfers run in worker processes. The default HTTP transport streams data to disk. On a small NAS, start with the defaults and watch memory and disk use before increasing concurrency.

### Xet transport (opt-in)

`ENABLE_XET=1` enables Hugging Face's Xet client. It can help on fast connections and use substantially more memory. The job records the configured transport. Xet client reports go under `<DATA_DIR>/xet/<job id>.log`. ModelScope uses its own client.

### Levers

- `MAX_CONCURRENT_DOWNLOADS` (default `2`, cap `8`) — jobs running at once.
- `DOWNLOAD_WORKERS_PER_JOB` (default `4`, cap `16`) — files transferred in parallel within a job.
- `DOWNLOAD_MAX_ATTEMPTS` (default `3`, cap `10`) — total attempts for transient transfer failures.
- `DOWNLOAD_RETRY_SECONDS` (default `2`, cap `30`) — pause between attempts.

Memory pressure scales with job concurrency and per-job parallelism. Lower them before abandoning a transfer.

### Reading a failed job

The job shows the transport that ran and, on failure, the worker's final output. If the worker received SIGKILL, check the host and container logs for memory pressure. If confirmed, reduce concurrency or try `ENABLE_XET=0`.

## GGUF inspection

Use the **GGUF** tab to inspect a file's metadata, tensors and quantization before downloading the weights. It makes a bounded range request to the selected source. Access restrictions still apply.
