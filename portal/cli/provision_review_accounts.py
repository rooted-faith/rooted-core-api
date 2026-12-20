"""Provision isolated store review accounts without publishing credentials or policy."""

import asyncio

import click

from portal.application.app.end_user_provisioning_service import EndUserProvisioningService
from portal.application.cli.review_account_service import ReviewAccountService
from portal.config import settings
from portal.container import Container
from portal.domain.app.review_accounts import ReviewAccount, ReviewConflict
from portal.domain.auth.constants import REVIEW_FIREBASE_PROJECT_ID, REVIEW_STORES
from portal.infrastructure.firebase.project_validator import FirebaseCredentialsProjectValidator
from portal.infrastructure.persistence.repositories.app.end_user_repository import EndUserRepository, PreferencesRepository
from portal.infrastructure.persistence.repositories.app.review_seed_repository import ReviewSeedRepository
from portal.infrastructure.persistence.repositories.bible.bible_repository import BibleRepository
from portal.infrastructure.persistence.repositories.user_repository import UserRepository
from portal.libs.database import Session


def build_review_service(session: Session, container: Container) -> ReviewAccountService:
    provisioning = EndUserProvisioningService(
        user_repository=UserRepository(session),
        end_user_repository=EndUserRepository(session),
        preferences_repository=PreferencesRepository(session),
        bible_repository=BibleRepository(session),
        password_provider=container.password_provider(),
    )
    return ReviewAccountService(ReviewSeedRepository(session), provisioning)


async def _provision(store: str, apply: bool) -> dict[str, tuple[str, ReviewAccount]]:
    if settings.explicit_env != "prod" or FirebaseCredentialsProjectValidator(settings.FIREBASE_CREDENTIALS).get_project_id() != REVIEW_FIREBASE_PROJECT_ID:
        raise ReviewConflict("Requires explicit ENV=prod and rooted-app-prod Firebase credentials.")
    container = Container()
    session = container.db_session()
    try:
        await session.execute("SELECT pg_advisory_xact_lock(hashtext('rooted.provision-review-accounts'))")
        result = await build_review_service(session, container).provision(store)
        if apply:
            await session.commit()
        else:
            await session.rollback()
        return result
    finally:
        await session.close()


@click.command(name="provision-review-accounts")
@click.option("--store", type=click.Choice(["both", *REVIEW_STORES.values()]), default="both", show_default=True)
@click.option("--apply", is_flag=True, help="Commit the transaction. The default performs a trial and rolls it back.")
def provision_review_accounts_cmd(store: str, apply: bool) -> None:
    """Create synthetic store reviewers and private Fellowships. Leave Firebase and secrets unchanged."""
    try:
        results = asyncio.run(_provision(store, apply))
    except ReviewConflict as error:
        raise click.ClickException(str(error)) from error
    except Exception as error:
        raise click.ClickException(f"Provisioning failed ({type(error).__name__}). Check database, Firebase credentials and active Bible 111.") from error
    if not apply:
        click.echo("Dry run rolled back. Use --apply to persist.")
    for key, (action, account) in results.items():
        click.echo(f"{key}: {action}")
        if apply:
            click.echo(f"REVIEW_{key.upper()}_AUTH_ID={account.auth_id}")
            click.echo(f"REVIEW_{key.upper()}_FELLOWSHIP_ID={account.fellowship_id}")
