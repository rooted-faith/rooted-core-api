"""
CLI main entry point
"""

import click

from portal.domain.bible.entities import BibleChapterAddress

from .backfill_bible_publisher_names import backfill_bible_publisher_names_process
from .bible import dump_bible_process
from .constants import DEFAULT_BIBLE_DATA_DIR
from .import_bible import import_bible_data_process
from .import_daily_devotions import DEFAULT_CSV_PATH, import_daily_devotions_process
from .init_all import init_all_process
from .init_locale import init_locales_process
from .provision_review_accounts import provision_review_accounts_cmd
from .rbac import init_rbac_process, reset_rbac_process, sync_rbac_process
from .refill_bible import list_legacy_bible_chapters_process, parse_chapters, refill_bible_chapters_process
from .reset_test_end_users import reset_test_end_users_process
from .seed_identity_providers import seed_identity_providers_process
from .seed_legal_documents import seed_legal_documents_process
from .seed_system_settings import seed_system_settings_process
from .superuser import create_superuser_process


@click.group()
def cli():
    """Rooted Core API CLI"""


cli.add_command(provision_review_accounts_cmd)


@cli.command(name="dump-bible")
@click.option("--bible-id", required=True, help="Bible ID (e.g., 1392)")
@click.option("--out", default=DEFAULT_BIBLE_DATA_DIR, show_default=True, help="Output directory")
@click.option("--daily-limit", type=int, default=5000, help="Maximum requests allowed per run (to comply with daily limit)")
@click.option("--sleep", type=float, default=0.0, help="Sleep seconds after each request (throttling)")
@click.option("--timeout", type=float, default=30.0, help="HTTP timeout seconds")
@click.option("--meta-only", is_flag=True, help="Only fetch bible/index, not passages")
def dump_bible_cmd(bible_id: str, out: str, daily_limit: int, sleep: float, timeout: float, meta_only: bool):
    """Dump YouVersion Bible metadata + passages with resume support.

    Note: API key is automatically loaded from YVP_APP_KEY environment variable.
    """
    dump_bible_process(bible_id=bible_id, out_dir=out, daily_limit=daily_limit, sleep_sec=sleep, timeout_sec=timeout, meta_only=meta_only)


@cli.command(name="import-bible")
@click.option("--bible-id", required=True, help="Bible ID (e.g., 1392)")
@click.option("--data-dir", default=DEFAULT_BIBLE_DATA_DIR, show_default=True, help="Bible data directory")
def import_bible_cmd(bible_id: str, data_dir: str):
    """
    Import a Bible catalog and index from the bible_data directory to database.
    This command imports:
    1. Bible version metadata from bible_data/{bible_id}/meta/bible.json
    2. Bible books from bible_data/{bible_id}/meta/index.json
    3. Empty Bible verse shells from bible_data/{bible_id}/meta/index.json
    """
    import_bible_data_process(bible_id=bible_id, data_dir=data_dir)


@cli.command(name="backfill-bible-publisher-names")
@click.option("--data-dir", default=DEFAULT_BIBLE_DATA_DIR, show_default=True, help="Bible data directory")
@click.option("--bible-id", default=None, help="Limit to one YouVersion Bible ID (default: all under data-dir)")
def backfill_bible_publisher_names_cmd(data_dir: str, bible_id: str | None):
    """
    Metadata-only: set bible.versions.publisher_name from local meta/bible.json.

    Matches existing versions by YouVersion Bible ID. Does not import books or verses.
    Missing or empty source names leave stored values unchanged.
    Requires the publisher_name schema migration (ROO-100 / #137).
    """
    backfill_bible_publisher_names_process(data_dir=data_dir, bible_id=bible_id)


@cli.command(name="list-legacy-bible-chapters")
@click.option("--bible-id", required=True, help="Bible ID (e.g., 1392)")
@click.option("--book", "book_code", default=None, help="Only this book code (e.g., REV)")
def list_legacy_bible_chapters_cmd(bible_id: str, book_code: str | None):
    """List filled chapters that have no paragraph boundaries. Reads the database only."""
    list_legacy_bible_chapters_process(bible_id=bible_id, book_code=book_code)


@cli.command(name="refill-bible-chapters")
@click.option("--bible-id", required=True, help="Bible ID (e.g., 1392)")
@click.option("--chapter", "chapters", multiple=True, required=True, callback=parse_chapters, help="Chapter to refill, repeatable (e.g., REV.21)")
@click.option("--force", is_flag=True, help="Refetch the named chapters even when they are already upgraded")
def refill_bible_chapters_cmd(bible_id: str, chapters: list[BibleChapterAddress], force: bool):
    """Refill the named filled chapters from YouVersion, one request and one transaction per chapter.

    Note: API key is automatically loaded from YVP_APP_KEY environment variable.
    """
    refill_bible_chapters_process(bible_id=bible_id, chapters=chapters, force=force)


@cli.command(name="import-daily-devotions")
@click.option("--csv-path", type=click.Path(dir_okay=False), default=str(DEFAULT_CSV_PATH), show_default=True, help="Daily devotion CSV to import")
@click.option("--start-date", type=click.DateTime(formats=["%Y-%m-%d"]), default=None, help="Date for the first CSV row (default: current UTC date)")
@click.option("--dry-run", is_flag=True, help="Validate and report the plan without writing")
@click.option("--replace-schedule", is_flag=True, help="Replace conflicting Daily lesson schedules from day seven on instead of aborting")
def import_daily_devotions_cmd(csv_path: str, start_date, dry_run: bool, replace_schedule: bool):
    """
    Import the daily devotion CSV as ready Devotions, translations, and Daily lesson schedules.

    The first CSV date maps to the start date; later rows keep their source-date offsets.
    Each reflect column holds one to three questions separated by "|", the same number in every language.
    Daily lessons already scheduled through day six (UTC, today is day zero) are never replaced; empty dates can be filled.
    The whole batch is validated first and written in one transaction.
    """
    import_daily_devotions_process(csv_path=csv_path, start_date=start_date.date() if start_date else None, dry_run=dry_run, replace_schedule=replace_schedule)


@cli.command(name="reset-test-end-users")
def reset_test_end_users_cmd():
    """
    Reset the ten fixed test End users (test001@test.local..test010@test.local) in dev/stg
    and synchronize the rooted-app-dev Firebase Remote Config Server template test-passcode policy.

    Preflights environment, Firebase project, active Bible catalog, Admin collisions, and the
    Server template before destructive database work. Destructively removes existing target
    identities, their private data, their owned Fellowships (including shared content inside them),
    and their contributions in non-owned Fellowships, provisions fresh identities with Traditional
    Chinese Bible defaults in one transaction, clears outstanding OTP challenges, and then merges
    the ten exact emails into otp_test_allowlist and enables otp_test_mode_enabled.
    """
    reset_test_end_users_process()


@cli.command(name="seed-identity-providers")
def seed_identity_providers_cmd():
    """Seed auth.identity_provider catalog (google + apple only; insert-if-missing)."""
    seed_identity_providers_process()


@cli.command(name="create-superuser")
def create_superuser_cmd():
    """Create a superuser account via interactive prompts."""
    create_superuser_process()


@cli.command(name="init-rbac")
def init_rbac_cmd():
    """Empty / development databases only: seed RBAC and recreate `admin` as the only role (drops other roles and user-role assignments)."""
    init_rbac_process()


@cli.command(name="sync-rbac")
def sync_rbac_cmd():
    """
    Shared environments: insert missing seed RBAC rows and grant `admin` the seed permissions it lacks.

    Insert-only and safe to repeat. Existing resources, other roles, and user-role assignments are untouched.
    """
    sync_rbac_process()


@cli.command(name="reset-rbac")
@click.option("--force", is_flag=True, default=False, help="Skip the IS_DEV guard and confirmation prompt.")
def reset_rbac_cmd(force: bool):
    """Delete all RBAC data and re-seed from rbac_seed_data."""
    reset_rbac_process(force=force)


@cli.command(name="init-locales")
def init_locales_cmd():
    """Seed locales into SystemLocale table."""
    init_locales_process()


@cli.command(name="seed-legal-documents")
def seed_legal_documents_cmd():
    """Seed content.legal_document rows (insert-if-missing)."""
    seed_legal_documents_process()


@cli.command(name="seed-system-settings")
def seed_system_settings_cmd():
    """Seed public.system_setting rows (insert-if-missing)."""
    seed_system_settings_process()


@cli.command(name="init-all")
def init_all_cmd():
    """Seed locale, identity provider, legal document, system setting, and RBAC data, then create a superuser."""
    init_all_process()


def main() -> int:
    cli()
    return 0


if __name__ == "__main__":
    main()
