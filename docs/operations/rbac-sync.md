# RBAC: `sync-rbac` for shared environments, `init-rbac` for empty databases

New admin features add resources to `portal/cli/datas/rbac_seed_data.py` (for example `support:fellowship_report`, ROO-145). Use this page to pick the command that puts them in a database.

| Database | Command |
| --- | --- |
| Staging, production, any database with real Admin Users | `uv run python -m portal.cli.main sync-rbac` |
| Empty or development database | `uv run python -m portal.cli.main init-rbac` |

## `sync-rbac` (shared environments)

```bash
uv run python -m portal.cli.main sync-rbac
```

Run it after a deploy whose seed data adds RBAC entries. It only inserts rows, in one transaction:

- Missing verbs, parent resources, resources, and their translations. A new resource goes to the end of its menu; existing entries keep their order.
- Missing permissions (each seeded leaf resource, such as `support:feedback`, × each seeded verb) and their translations.
- The `admin` role, only if it does not exist, and its translations.
- Grants `admin` every seed permission it does not have yet. Like `init-rbac`, it skips `system:resource:*`, `system:verb:*`, `system:fcm_device:*`, and `comms:notification*`.

It never deletes or updates a row:

- Existing resources keep their key, icon, path, menu order (`sequence`), and names, even if the seed data now differs.
- Other roles keep their permissions. Only `admin` gets new grants.
- Admin Users keep their roles (`auth.user_role` is not touched).

It is safe to repeat. When nothing is missing, it prints `Already up to date; nothing written.`

### Prerequisites

The `zh-TW`, `zh-CN`, and `en` locales must exist (`init-locales`). Without them it stops and writes nothing.

### Not handled

- Resources or permissions removed from the seed data stay in the database.
- Changed fields of an existing resource are not applied. Edit them in the Admin console.
- Roles other than `admin` get no new permissions. Grant them in the Admin console.

## `init-rbac` (empty or development databases only)

`init-rbac` deletes every role and creates `admin` again, so every user-role assignment and custom role is lost. It also rewrites the fields and menu order of existing resources. Do not run it in staging or production.
