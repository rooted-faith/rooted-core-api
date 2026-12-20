"""Production gates and transactional provisioning against an isolated PostgreSQL transaction."""

import pytest
from click.testing import CliRunner
from pydantic import SecretStr

from portal.application.app.account_deletion_service import AccountDeletionService
from portal.application.auth.review_passcode_service import ReviewPasscodeService
from portal.cli.main import cli
from portal.cli.provision_review_accounts import build_review_service
from portal.config import settings
from portal.domain.app.review_accounts import ReviewConflict
from portal.domain.auth.constants import REVIEW_STORES
from portal.infrastructure.persistence.repositories.app.account_deletion_repository import AccountDeletionRepository
from portal.infrastructure.persistence.repositories.app.end_user_repository import EndUserRepository
from portal.infrastructure.persistence.repositories.fellowship.fellowship_repository import FellowshipRepository
from portal.infrastructure.persistence.repositories.user_repository import UserRepository
from tests.infrastructure.firebase.test_firebase_otp_test_policy import _credentials
from tests.infrastructure.persistence.db import open_session_or_skip


@pytest.mark.parametrize(("env", "project"), [("stg", "rooted-app-prod"), ("prod", "rooted-app-dev"), ("prod", None)])
def test_rejects_unexpected_environment_or_project(monkeypatch, env, project):
    monkeypatch.setattr(settings, "ENV", env)
    monkeypatch.setattr(settings, "FIREBASE_CREDENTIALS", _credentials(project) if project else None)
    result = CliRunner().invoke(cli, ["provision-review-accounts", "--apply"])
    assert result.exit_code == 1
    assert "Requires explicit ENV=prod" in result.output


@pytest.mark.asyncio
async def test_provision_is_isolated_repeatable_and_recovers_after_deletion(container, monkeypatch):
    session = await open_session_or_skip()
    try:
        if await session.fetchval('SELECT 1 FROM auth."user" WHERE lower(email)=ANY($1::text[])', list(REVIEW_STORES)):
            pytest.skip("Requires unused review addresses")
        await session.execute("""INSERT INTO bible.versions (id,youversion_bible_id,abbreviation,title,localized_title,language_tag,is_active,created_at,updated_at)
            VALUES (uuidv7(),'111','TEST','Test','Test','en',true,now(),now()) ON CONFLICT (youversion_bible_id) DO UPDATE SET is_active=true""")
        service = build_review_service(session, container)
        first = await service.provision("both")
        apple = first["apple"][1]
        google = first["google"][1]
        assert apple.fellowship_id != google.fellowship_id
        again = await service.provision("both")
        assert again == {"apple": ("unchanged", apple), "google": ("unchanged", google)}

        class EnabledPolicy:
            async def generation(self, email):
                return "1"

        login = ReviewPasscodeService(
            EnabledPolicy(), UserRepository(session), EndUserRepository(session), AccountDeletionRepository(session), FellowshipRepository(session)
        )
        monkeypatch.setattr(settings, "ENV", "prod")
        monkeypatch.setattr(settings, "JWT_SECRET_KEY", "synthetic-signing-key")
        monkeypatch.setattr(settings, "OTP_FIXED_CODE", "")
        for store, reviewer, code in (("apple", apple, "290451"), ("google", google, "078291")):
            monkeypatch.setattr(settings, f"REVIEW_{store.upper()}_AUTH_ID", str(reviewer.auth_id))
            monkeypatch.setattr(settings, f"REVIEW_{store.upper()}_FELLOWSHIP_ID", str(reviewer.fellowship_id))
            monkeypatch.setattr(settings, f"REVIEW_{store.upper()}_CODE", SecretStr(code))
            email = f"{store}-review@rootedfaith.app"
            challenge = await login.issue(email)
            assert challenge is not None
            assert (await login.verify(email, code, challenge)).end_user_id == reviewer.user_id
            assert await session.fetchval("SELECT count(*) FROM journal.diaries WHERE user_id=$1", reviewer.user_id) == 1
            assert await session.fetchval("SELECT count(*) FROM journal.personal_prayers WHERE user_id=$1", reviewer.user_id) == 1
            assert (
                await session.fetchval("SELECT count(*) FROM fellowship.publication WHERE fellowship_id=$1 AND visibility='internal'", reviewer.fellowship_id)
                == 2
            )
            assert await session.fetchval(
                """SELECT NOT a.is_active FROM fellowship.membership m JOIN app."user" u ON u.id=m.user_id
                JOIN auth."user" a ON a.id=u.auth_user_id WHERE m.fellowship_id=$1 AND m.role='owner'""",
                reviewer.fellowship_id,
            )
        await AccountDeletionService(EndUserRepository(session), FellowshipRepository(session), AccountDeletionRepository(session)).delete_account(
            auth_user_id=apple.auth_id
        )
        action, recovered = (await service.provision("apple"))["apple"]
        assert action == "recovered"
        assert recovered.auth_id != apple.auth_id and recovered.fellowship_id == apple.fellowship_id
        assert await login.issue("apple-review@rootedfaith.app") is None
        assert (await service.provision("google"))["google"] == ("unchanged", google)
        await session.execute('UPDATE auth."user" SET is_admin=true WHERE id=$1', google.auth_id)
        with pytest.raises(ReviewConflict):
            await service.provision("google")
        await session.execute('UPDATE auth."user" SET is_admin=false,remark=NULL WHERE id=$1', google.auth_id)
        with pytest.raises(ReviewConflict):
            await service.provision("google")
    finally:
        await session.rollback()
        await session.close()
