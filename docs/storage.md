# Model storage

## The model folder

`MODEL_STORAGE_PATH` in `.env` is the host directory that holds model files. The container sees it as `/models`. Each source has its own directory for new managed copies:

```text
models/
  huggingface/
    organization/
      repository/
        .modelmanifest.json
        config.json
        model.safetensors
        ...
  modelscope/
    ...
  user-upload/
    your-username/
      ...
```

On a filesystem, a managed copy is an ordinary directory. Older copies at `owner/model` still work. See [Upgrading](upgrading.md) if you'd like to reorganize them.

## What happens if I stop using Weighthouse?

**You own your models. That includes the freedom to stop using Weighthouse.**

Suppose the GGUF you want to use is on your NAS. Just stop the Weighthouse container and point your inference engine at the file and continue to use it without Weighthouse. There's no export step and the Weighthouse process doesn't have to be running. For a multi-file model, keep the directory together, including any configuration, tokenizer, and shard index files and point your engine at the directory. Your files remain yours, always.

- **Filesystem copies** stay on the host volumes you mounted. Keep the hidden `.modelmanifest.json` alongside each managed copy to preserve the recorded file selection and revision. It's ordinary JSON.
- **S3 copies** stay in your bucket. For a copy that's only in S3, retrieve the complete prefix with your storage client. See [the example below](#s3-compatible-storage).
- **Accounts, grants, notes, collections, watches, and audit events** live in the application database. Save the database if you want to keep that state. Another inference engine doesn't need the database to read the weights.

Stopping a container and deleting a model are very different operations. Deleting a managed copy can remove the files and objects themselves. Keep the underlying storage and make a backup before retiring a deployment. If you give someone direct access to the files, access controls on the filesystem or bucket apply there.

## Can I use an existing model collection?

Yes. Set `MODEL_STORAGE_PATH` to the host directory, then choose **Library / Scan storage**. Weighthouse looks for recognizable configurations and weights (including `config.json`, `.safetensors` and `.gguf`) in model directories up to three levels down. It skips hidden directories and stops descending when it finds a model directory. Put unrelated models in separate folders.

Scanning indexes what it recognizes in place. It doesn't download the model again or invent a source revision for a file you copied in six months ago. A [managed download](downloads.md#which-revision-is-on-disk) records the selection and upstream identifiers needed for tracked updates and verification.

## Named locations

Say your primary directory is on an SSD and the NAS is already mounted at `/mnt/nas/models` on that host. Mount it in the container too. Add the third line alongside the existing volumes for the `weighthouse` service in `docker-compose.yml`:

```yaml
volumes:
  - "${MODEL_STORAGE_PATH:-./models}:/models"
  - "./data:/data"
  - "/mnt/nas/models:/archive"
```

Name the **container path** in `.env`.

```dotenv
LOCATIONS_JSON=[{"name":"archive","root":"/archive"}]
```

Run `docker compose up -d`. Check both mounts and write permissions before moving a copy. Use distinct roots and short lowercase names (up to 40 characters). `primary` is reserved. The model page moves the managed directory and manifest to the selected location. It's a move, so update any consumer using the old path. Stop workloads that depend on that path first.

## S3-compatible storage

`MODEL_STORAGE_BACKEND=s3` keeps complete managed repositories in AWS S3, MinIO, Ceph, Cloudflare R2, or any compatible service. `/models` remains a working cache, because serving model weights locally needs filesystem paths:

```dotenv
MODEL_STORAGE_BACKEND=s3
MODEL_STORAGE_PATH=./models
S3_BUCKET=my-model-bucket
S3_PREFIX=models
S3_REGION=us-east-1
AWS_ACCESS_KEY_ID=replace-me
AWS_SECRET_ACCESS_KEY=replace-me
```

For an S3-compatible service you can specify the endpoint and addressing style:

```dotenv
S3_ENDPOINT_URL=https://objects.example.com
S3_ADDRESSING_STYLE=path
```

On AWS you can use boto3's credential chain, including an attached IAM role. The bucket identity needs `s3:ListBucket` on the bucket and `s3:GetObject`, `s3:PutObject`, `s3:DeleteObject` on the prefix.

New S3 copies use `<prefix>/.sources/<source>/<owner>/<model>/`. A Hugging Face model, a ModelScope model, and an upload can all keep the same repository name.

Existing flat copies stay in place. Weighthouse reads the source from the manifest and treats older manifests without a source as Hugging Face. The next sync writes to the new path. Both copies can occupy space in the bucket until you remove the older one. Deleting a whole copy from Weighthouse removes both paths for that source when the flat manifest matches.

Downloads and finalized uploads are synced automatically. We write the manifest last, so a partial transfer isn't indexed as if it were complete.

To retrieve a model independently, locate its actual prefix, and copy it into a fresh directory. For example, with the AWS CLI already configured for your bucket, a new Hugging Face copy might look like this:

```sh
aws s3 cp s3://my-model-bucket/models/.sources/huggingface/acme/tiny/ ./tiny/ --recursive
```

For a legacy copy check `models/acme/tiny/` and its manifest. If both prefixes exist, check the source, revision, and file selection before choosing one. Keep them separate. For custom storage, use the corresponding endpoint and credentials.

## Moving a deployment to another host

Stop writes, restore the items below to the new host, recreate the mounts, and adjust host paths in Compose. Check the paths the container sees before starting it. Sign in and check an existing copy, its notes, and its ownership before resuming transfers.

## What to back up

- Back up every model location, including hidden manifests and any S3 bucket. Restoring the cache alone can leave out evicted models.
- Preserve your Compose files, overrides, and `.env` securely. Keep the `data` directory, which includes `hub-cache` and the default SQLite database (`library.sqlite3`). Stop the application before copying a live SQLite directory.
- For PostgreSQL, take a consistent [database backup](postgres.md) separately. Include the audit checkpoint if you're retaining audit events.

Back up the model files and application state together. The database contains account and session information so restrict access to backups and test your restore process before relying on them.
