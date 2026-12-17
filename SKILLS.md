# Using Weighthouse with an agent

> Which coding models are worth trying this weekend? Check the NAS first. I've got 12 GiB of downloads to play with.

The first part of that question is up to your agent. Weighthouse can answer the parts that usually involve opening a dozen browser tabs and looking through several directories. Which quant do I have? Where is it? What's changed? How much would I actually have to download?

You can do all of that with a key that can't change a single model in your library. [Walk through the research example](#what-should-i-try-this-weekend) or start with an inventory of your own files.

## Choose a skill

Each directory contains a standalone `SKILL.md`. Install just the ones you want. These six workflows end with a report.

| Ask your agent | Skill | Key scopes |
| --- | --- | --- |
| “Compare three coding models with the ones I already have.” | [Research](skills/weighthouse-research/SKILL.md) | `search` and `read` for catalog comparisons, `read` for local candidates only |
| “Which of these variants overlap? Is anything missing?” | [Library review](skills/weighthouse-library-review/SKILL.md) | `read` |
| “Give me the morning briefing. Did any weights change or was it just the chat template?” | [Update review](skills/weighthouse-update-review/SKILL.md) | `read`, contacts upstream |
| “Which models can I fit on the SSD if I leave 100 GiB free?” | [Storage planning](skills/weighthouse-storage-planning/SKILL.md) | `read` |
| “I restored the NAS. Check the tracked copies for missing files or size differences.” | [Integrity review](skills/weighthouse-integrity-review/SKILL.md) | `read` |
| “I need 300 GiB back. Give me a list to review. Leave my fine-tunes alone.” | [Cleanup proposal](skills/weighthouse-cleanup/SKILL.md) | `read`, no deletion |

For a specific job, start here. Inventory is also read-only. Download, Update and Move can change the library when requested and authorized.

| Ask your agent | Skill | Key scopes |
| --- | --- | --- |
| “Which GGUFs do I have and where are they?” | [Inventory](skills/weighthouse-inventory/SKILL.md) | `read` |
| “Plan a download of this GGUF. Show me the files before you queue it.” | [Download](skills/weighthouse-download/SKILL.md) | `read` to plan, `search` for discovery, `queue` to transfer |
| “Update just the tokenizer in this copy.” | [Update](skills/weighthouse-update/SKILL.md) | `read` for the diff, `queue` to apply it |
| “Move this copy from the NAS to NVMe.” | [Move](skills/weighthouse-move/SKILL.md) | `read` for preflight, `mutate` to move |

## Install a skill

1. [Connect your MCP client](docs/agent-api.md) to your Weighthouse server. Keep its bearer key in the client's secret store.
2. Pick a skill below and review its instructions. Copy the **whole named directory** from `skills/` into the skills directory your agent loads. For example, the file should end up at `<skills-directory>/weighthouse-inventory/SKILL.md`. Reload skills as your client requires. A client without skill support can use the same instructions as a runbook.
3. Test with a read-only request first. Check the tool calls and the key's history. Installing a skill grants no permissions. The server enforces the key's scopes.

For a first test, ask for the five largest copies visible to the key. Check the answer against **Library**. In **Settings / Agent keys / History**, look for a successful `library_list` call. If the key was meant for inventory, that's all the agent needs for this question.

## Which setup fits?

**One computer.** Try Inventory with a `read` key. Ask which files you already have before downloading another quant. Add a separate research key with `search` and `read` if you want the agent to compare those files with public models.

**A NAS and several GPU machines.** Tell the storage planner which named locations share a disk, how much space is free and which workloads depend on the old paths. Weighthouse knows the library layout. It can't see which models your inference servers have loaded. Use read-only mounts or [Hub credentials](docs/hub.md#turn-it-on) for consumers. Keep download credentials separate.

**Shared research lab.** Choose the key owner deliberately. Use a dedicated key for a briefing and supply the source and repository pairs your group follows. MCP can check individual tracked copies but can't enumerate the Watched page. Your agent harness can run the prompt on a schedule. If you want someone to approve a proposed move, have a person with `library:move` perform it. A `mutate` key can also delete files.

**Closed library.** [Disable upstream sources](docs/sources.md#running-without-an-upstream-the-closed-library) and enforce the network boundary. Use Inventory and Integrity review locally. For Research specify “use only the models already here.” Avoid upstream checks and plans. Even a `read` key can make those calls on a connected installation. Listing uncached files can contact S3. Keep agent processing, prompts and logs inside the approved boundary.

**Audited installation.** Give each automation [its own identity](docs/agent-api.md#give-a-research-agent-its-own-identity). Compare key history with [audit decisions](docs/enterprise.md#check-an-agents-access) and your collector. A permitted request can still fail. Check the tool result and any resulting job. Retain the agent's report separately if you need its recommendations.

## What should I try this weekend?

Suppose you're experimenting with coding models on a DGX Spark. You already have a model you like and want a fair comparison. Give the research agent `search` and `read`.

> Find three coding models worth trying, including a baseline from my NAS. I want a GGUF for each. Check recently updated repositories on Hugging Face. Give me the exact file, revision, reported license and estimated transfer. Keep the total new downloads under 12 GiB. Don't queue anything.

Here's an **illustrative** report. All three repositories are fictional Hugging Face examples. The revisions are abbreviated and the sizes rounded.

| Repository and file | Revision / reported license | New transfer | Recommendation |
| --- | --- | ---: | --- |
| `acme/code-small` / `small-Q8.gguf` | `a11ce01` / MIT | 0 GiB | Already on the NAS. Run this first as the baseline. |
| `acme/code-next` / `next-Q4.gguf` | `b22ce02` / Apache-2.0 | 8 GiB | Try this one against the baseline. The plan includes just this quant and supporting files. |
| `acme/code-large` / `large-Q4.gguf` | `c33ce03` / unknown | 15 GiB | Even this quant exceeds the budget. Leave it for another weekend. |

Only two candidates fit the brief. I'd rather hear that than get a third recommendation that costs me another 15 GiB. That leaves 4 GiB of the download budget. To decide whether the new model runs well on the Spark, I'd try both on the same coding task with the context length I actually use.

### How the agent gets there

These examples are JSON-RPC request bodies for [POST /api/mcp](docs/agent-api.md#mcp-endpoint). Use your own repository IDs and the source IDs from `tools/list`. Read `result.structuredContent` after checking for errors.

Start with the library. Verify the baseline file in the local listing. A repository can contain a dozen quants upstream even if you only downloaded one.

```json
{"jsonrpc":"2.0","id":101,"method":"tools/call","params":{"name":"library_list","arguments":{}}}
```

```json
{"jsonrpc":"2.0","id":102,"method":"tools/call","params":{"name":"model_files","arguments":{"source":"huggingface","repo_id":"acme/code-small"}}}
```

Search for candidates, then examine the files and metadata for each finalist. A recent edit can bring an old model back to the top of the list. Check the creation date separately when available.

```json
{"jsonrpc":"2.0","id":103,"method":"tools/call","params":{"name":"search_models","arguments":{"source":"huggingface","query":"code GGUF","sort":"updated","limit":10}}}
```

```json
{"jsonrpc":"2.0","id":104,"method":"tools/call","params":{"name":"model_details","arguments":{"source":"huggingface","repo_id":"acme/code-next"}}}
```

Use the exact path from `files`. Check `plan.resolved_sha` against the revision reviewed, then compare `plan.selection.selected_bytes` and `plan.selection.transfer_bytes`. Repeat for the other finalist. If the source moved, reassess the files before recommending them.

```json
{"jsonrpc":"2.0","id":105,"method":"tools/call","params":{"name":"plan_download","arguments":{"source":"huggingface","repo_id":"acme/code-next","mode":"gguf","gguf_path":"next-Q4.gguf"}}}
```

That's where the research job ends. Check the five types of calls under the research key. You can queue a selection yourself or hand the exact source, repository, revision and file to a [download agent](skills/weighthouse-download/SKILL.md).

## Worked examples

The following requests use fictional examples. Substitute your own values. The queue and move requests change your library.

### Find the right copy

> I have the same model on Hugging Face and ModelScope. Check just the ModelScope copy for missing files.

```json
{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"library_list","arguments":{"query":"acme/tiny"}}}
```

Match the exact repository and source in `result.structuredContent.items`. A custom source may have a different ID. For a tracked local copy you can then ask for a manifest check.

```json
{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"verify_copy","arguments":{"source":"modelscope","repo_id":"acme/tiny"}}}
```

Report `summary`, `drifted` and `extras_beyond_manifest` separately. [What does verification prove?](docs/security.md#what-does-verification-prove)

### Plan a download, then queue that plan

> How much would I need to download for the SafeTensors selection? Show me the files first.

```json
{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"plan_download","arguments":{"source":"huggingface","repo_id":"acme/tiny","mode":"safetensors"}}}
```

Review `plan.resolved_sha`, `plan.selection.files`, `selected_bytes` and `transfer_bytes`. If the user wants that selection and no new watch, pass the resolved revision back as `revision`. Replace the placeholder below.

```json
{"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"queue_download","arguments":{"source":"huggingface","repo_id":"acme/tiny","revision":"<resolved_sha>","mode":"safetensors","watch":false}}}
```

Use `job.id` from the response. Don't queue again if the response was lost. Check recent jobs first.

```json
{"jsonrpc":"2.0","id":5,"method":"tools/call","params":{"name":"download_status","arguments":{"download_id":"<job.id>"}}}
```

### Review a selective update

> Did the tokenizer change? Leave the weights alone.

```json
{"jsonrpc":"2.0","id":6,"method":"tools/call","params":{"name":"check_updates","arguments":{"source":"huggingface","repo_id":"acme/tiny"}}}
```

That answers the question. Only if the user asks to apply the tokenizer change, check the diff again and supply the exact path.

```json
{"jsonrpc":"2.0","id":7,"method":"tools/call","params":{"name":"queue_update","arguments":{"source":"huggingface","repo_id":"acme/tiny","paths":["tokenizer.json"]}}}
```

**Omitting `paths` or sending an empty list selects all eligible files.** The server recomputes the diff at queue time and the tool has no expected-revision condition. If the operation must be restricted to one exact SHA, stop here. After a successful job, check the diff again. Outstanding changes can leave the copy [partially updated](docs/downloads.md).

### Move a copy to faster storage

> Move the ModelScope copy from the NAS to the location named nvme.

Check `library_list` and `storage_locations`. Confirm the current location, destination and that nobody depends on the old path. The operation moves the copy. If you need a second copy, stop.

```json
{"jsonrpc":"2.0","id":8,"method":"tools/call","params":{"name":"move_copy","arguments":{"source":"modelscope","repo_id":"acme/tiny","destination":"nvme"}}}
```

Confirm the new location in `library_list`. Updating a runtime's configuration or loading a model is a separate operation outside Weighthouse.
