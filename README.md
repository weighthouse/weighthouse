<p align="center">
  <img src="frontend/public/brand-mark.svg" width="92" alt="Weighthouse">
</p>

<h1 align="center">Weighthouse</h1>

<p align="center">
  <b>A self-hosted model library and download manager for Hugging Face and ModelScope.</b>
</p>

You have a couple machines with GPUs and a NAS. You downloaded 180 GB of weights last week. Which machine did you put them on? Which revision did you get? And did the publisher change the chat template again recently?

Weighthouse keeps track of all that. Search for a model, pick a revision, and download the files you want to storage you control. Close the laptop. The server will finish the download. If and when something changes upstream, you can review the diff and decide what to update—or not.

**You own your models. That includes the freedom to stop using Weighthouse.**

The weights, tokenizer and configuration are just ordinary files. You can just stop the container and point your inference engine at the directory your models are in. [What happens to the rest of my library?](docs/storage.md#what-happens-if-i-stop-using-weighthouse)

[Run it](#run-it) / [Use an existing collection](docs/storage.md#can-i-use-an-existing-model-collection) / [Agent skills](SKILLS.md) / [Upgrading](docs/upgrading.md) / [What's new in 2.2.0](#whats-new-in-220)

![Weighthouse Library filtered to speech models, showing local sizes, file counts, and available updates](docs/images/library-speech-models.png)

## Give your agent a library

> I just added another DGX Spark. Take a look at what I already have on the NAS, check what's new on Hugging Face, and pick three coding models worth trying this weekend. Tell me how much I'd have to download. Don't queue anything.

Sometimes, the answer to that last question is *The model I want to try is already on my NAS*, and your agent will be able to tell you that.

Give an MCP client a named key with just `search` and `read`. It can compare what's in your library with what's available upstream and estimate the transfer for a particular quant. It can't queue a download, move a model, or delete a file with that key.

Weighthouse ships with [ten agent skills](SKILLS.md). Try the [research example](SKILLS.md#what-should-i-try-this-weekend), ask for a morning briefing on upstream changes, or have an agent work out what would fit on your SSD. You can see which tools it called in **Settings / Agent keys / History**.

## Where Weighthouse fits

Your inference infrastructure will change. *Your model library should endure.*

You want to be able to move a model from the NAS to an SSD, try it with a different inference engine tomorrow, and still know exactly which files you downloaded. You also want to be able to hand the job to an agent and see what it did.

- **On one machine**, run a single container with SQLite. Download a whole repository, a GGUF, or just the files you need. Weighthouse itself doesn't need a GPU.
- **Across a few machines**, [move models between named storage locations](docs/storage.md#named-locations). Let workloads read a shared directory or pull from [Weighthouse Hub](docs/hub.md).
- **In a shared lab**, keep personal shortlists, share notes and upload your own fine-tunes. Give people and agents the access they need. Turn on [auditing](docs/enterprise.md#the-audit-log) if you need a record of those decisions.

### Does Weighthouse work with vLLM?

Yes. Point vLLM at a compatible model directory it can read. If the inference server can't see the NAS, a [supported Hub client](docs/hub.md#try-a-client) can pull the files there first. Your runtime or orchestrator decides when and how to load them.

Weighthouse manages the library. Your workloads pull from it when they're ready. Do you want a download to decide what runs on your GPUs? An [agent](SKILLS.md) can check what's already there, plan a download or move a copy. It doesn't need control of the inference server to do any of that.

### Why doesn't Weighthouse have a pull-through cache?

A request to read a file shouldn't automatically authorize a download from the Internet.

If you want it to, you can [use a compatible mirror or cache as a source](docs/sources.md#configuration-details), choose what to bring into your library, or [disable every upstream](docs/sources.md#running-without-an-upstream-the-closed-library). The [Weighthouse Hub guide](docs/hub.md) explains what's served and how revision requests work.

## Run it

Weighthouse ships as a container. You need Docker and two host directories, one for model files, one for application state. The defaults are `./models` and `./data`.

```bash
mkdir weighthouse && cd weighthouse
curl -fLO https://raw.githubusercontent.com/weighthouse/weighthouse/main/docker-compose.yml
curl -fL -o .env https://raw.githubusercontent.com/weighthouse/weighthouse/main/.env.example
```

Set `MODEL_STORAGE_PATH` in `.env` to the host directory that holds your models. Choose how you'll reach Weighthouse before starting it for the first time. The first person to complete setup creates the administrator account.

- **On this computer only** / Set `APP_PORT=127.0.0.1:7860` and open `http://localhost:7860`.
- **On a NAS or shared server** / The default `APP_PORT=7860` publishes the port on all host interfaces under Docker's standard settings. Restrict access to yourself during setup. For a reverse proxy on the same host, use the loopback setting above and open your HTTPS address. For a separate proxy, restrict the backend port to that proxy. Use HTTPS from first sign-in, including for clients that send API keys.

```bash
docker compose up -d
```

Create your administrator account before sharing access. Add other accounts in Settings. Session cookies are Secure by default. If you deliberately run HTTP on a trusted network, `ALLOW_INSECURE_COOKIES=true` relaxes that requirement. HTTP leaves credentials and session traffic unencrypted.

After changing `.env`, run `docker compose up -d` again to apply the new values. Keep your Compose file current when upgrading so it passes new settings to the container.

See the [deployment notes](deploy/README.md) for Windows desktop helpers, NAS permissions and building from source.

## First download

Open **Models**, search Hugging Face and pick a small model. Review the [file selection and revision](docs/downloads.md) before you queue it. Follow the job in **Downloads** and open **Library** to see the copy. **Watched** shows you what changed upstream. Updates are your call.

Already have a directory full of models? Start with **Library / Scan storage**. Weighthouse can [index existing files in place](docs/storage.md#can-i-use-an-existing-model-collection). Files brought in this way may have no recorded revision.

## Upgrading

[Find your starting version in the upgrade guide](docs/upgrading.md). If your models are already laid out as `owner/model`, you can leave them there. Reorganizing those folders is optional.

## What's new in 2.2.0

Hey, this is Toks. This release has been long in the planning stages, and it lays the groundwork for what's to come. I think of this as the **Identity** release. Once you let another machine pull a model from your library, the next step should be to start asking your library a few questions: Who's asking? Can they see this model? Can they download it? Was that me, or was it my agent? I wanted to be able to answer that, and more.

- **Weighthouse Hub** serves stored models over supported Hugging Face and ModelScope routes. You can run a closed library with every upstream disabled.
- **Access groups and upload grants** let you give a viewer permission to queue a download or share one private repository with a research team.
- **Agent key history** shows which tool ran and how it went. The optional audit log records which key asked and whether Weighthouse allowed it. [Ten agent skills](SKILLS.md) cover research, library reviews and day-to-day operations.
- **Settings** now has separate panels for your preferences, accounts, storage, sources and server status.

The Weighthouse Hub and audit log are both off by default. [Full changelog](CHANGELOG.md)

## Documentation

| I want to… | Start here |
| --- | --- |
| Choose files, pin a revision, resume a transfer, or review updates | [Downloads](docs/downloads.md) |
| Add ModelScope, a mirror, or another Weighthouse server | [Sources](docs/sources.md) |
| Use a NAS, local SSDs, or S3 and plan backups | [Storage](docs/storage.md) |
| Share uploads and manage access | [Accounts](docs/accounts.md) / [Permissions matrix](docs/rbac-matrix.md) |
| Let clients pull from the library | [Weighthouse Hub](docs/hub.md) |
| Connect an agent or give it a job | [MCP and keys](docs/agent-api.md) / [Skills and examples](SKILLS.md) |
| Review a deployment and collect audit events | [Deployment review](docs/enterprise.md) / [Network requirements](docs/network.md) / [Security model](docs/security.md) |
| Use PostgreSQL or upgrade an existing server | [PostgreSQL](docs/postgres.md) / [Upgrading](docs/upgrading.md) |
| Run tests or report a vulnerability | [Development](docs/development.md) / [Security policy](SECURITY.md) |

## License

Weighthouse is released under the MIT License (see `LICENSE`). It was originally based on the open-source [HuggingHack](https://github.com/tyedalwaves/HuggingHack) project.

## AI assistance

toks.love developed Weighthouse using AI assistance. toks.love owns the code, as well as any mistakes or omissions.
