# Accounts and uploads

Accounts are local to the installation. The first person to complete setup becomes the administrator, so keep the service private until you've done that. Add accounts in **Settings / Accounts**. You can change your own password in **Settings / My account**. Changing your password signs out your other sessions.

## Which role should I choose?

| Role | Starting access |
| --- | --- |
| Viewer | Browse the library, search, and keep a personal saved list. |
| Member | Same as viewer; plus download, move, and delete library copies; manage uploads; and use the enabled Weighthouse Hub. |
| Admin | All permissions, including account, key, and server administration—including access to audit records. |

Downloads from upstream sources populate the shared library. Uploading a model is personal. For someone who only needs to browse and queue downloads, start with a viewer and add `models:download` through a group.

## Saved models, notes, collections

The heart on a provider hub model saves it without downloading. Saved models can be organized into collections — a project shortlist, a target rig, etc. Notes are per-model threads and are private to their author until shared with the other members of the Weighthouse instance.

## Uploads

The Uploads workspace creates repositories under the signed-in account's name. A local upload looks like this:

```text
models/
  user-upload/
    your-username/
      your-repository/
        .modelmanifest.json
        config.json
        model.safetensors
        ...
```

The metadata database keeps track of the files, while the files themselves live in model storage.

Choose a model folder in the browser. Files are sent in chunks. An interrupted upload can resume from the server's confirmed offset.

Uploads start out private by default. Sharing an uploaded repository makes the repo visible to local accounts. Downloading files from a private repo still requires download access. Use **Uploads / Grants** for narrower access. Grant `repo:read` to see the repository and `repo:download` to retrieve its files. Use `repo:admin` and `repo:delete` only for people who should manage or remove that repository. Deletion requires confirmation of the repository name.

## Groups

An account has its role permissions, plus the permissions of every group it belongs to. Removing a membership takes away only what that group added. Check your effective permissions in Settings / My account. The [permissions matrix](rbac-matrix.md) lists role defaults and individual MCP tool requirements.

`users:admin` opens Accounts and Access groups in Settings and gives access to the full account directory. Grant this only to trusted account administrators who should be able to change group membership and permissions. `keys:admin` opens Agent keys and allows managing keys across the instance. On its own, it gives the key manager just their own account in the directory. Existing keys still identify their owners.

Use repository grants to share specific uploads. A grant applies only to its repository.

## Disabling accounts

`ACCOUNTS_ENABLED=false` removes accounts and sign-in entirely and creates a single local compatibility identity. `ALLOW_ACCOUNTLESS=true` must also be set. Without accounts, everything is shared and unauthenticated, so only use this mode on a trusted network.
