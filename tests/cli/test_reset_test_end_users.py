"""
Public CLI tests for `reset-test-end-users` against real PostgreSQL (ROO-226).

Exercises the Click command through CliRunner with real PostgreSQL persistence,
real EndUserProvisioningService, real FirebaseCredentialsProjectValidator (using
in-memory RSA service-account credentials), and an in-memory OtpTokenPort stub.
"""

import asyncio
import copy
import json
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Callable, Optional
from uuid import UUID, uuid4

import firebase_admin
import pytest
import sqlalchemy as sa
from click.testing import CliRunner
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from firebase_admin import remote_config

from portal.application.app.end_user_provisioning_service import EndUserProvisioningService
from portal.cli import reset_test_end_users as reset_cli_module
from portal.cli.main import cli
from portal.config import settings
from portal.domain.app.constants import FIXED_TEST_END_USER_BIBLE_VERSION_ID, FIXED_TEST_END_USERS
from portal.domain.app.ports import OtpTestPolicyConflictError
from portal.domain.auth.constants import OtpDeliveryMode
from portal.domain.auth.entities import OtpChallenge
from portal.infrastructure.firebase.firebase_otp_test_policy import FirebaseOtpTestPolicy
from portal.infrastructure.firebase.firebase_otp_test_policy_sync import FirebaseOtpTestPolicySynchronizer
from portal.infrastructure.persistence.repositories.user_repository import UserRepository
from portal.libs.database import Session
from portal.libs.database.aio_pg import PostgresConnection
from portal.models.app import AppUser, AppUserPreferences
from portal.models.auth import AuthDevice, AuthIdentityLink, AuthIdentityProvider, AuthRefreshToken, AuthRole, AuthUser, AuthUserRole
from portal.models.bible import BibleVersion
from portal.models.devotion import EncounterDay, EncounterStreak, LessonNote
from portal.models.fellowship import (
    FellowshipApplication,
    FellowshipCareRequest,
    FellowshipCareTracking,
    FellowshipFellowship,
    FellowshipGatheringRsvp,
    FellowshipGroup,
    FellowshipInvitation,
    FellowshipMembership,
    FellowshipNotificationPreference,
    FellowshipPublication,
    FellowshipPublicationAudienceGroup,
    FellowshipPublicationComment,
    FellowshipPublicationGathering,
    FellowshipPublicationPrayer,
    FellowshipReentryRestriction,
    FellowshipReport,
)
from portal.models.push import PushDevice, PushNotification, PushNotificationDelivery

_PRIVATE_KEY = (
    rsa.generate_private_key(public_exponent=65537, key_size=2048)
    .private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    .decode()
)

FIXED_EMAILS = [email for email, _ in FIXED_TEST_END_USERS]


def _firebase_credentials(project_id: str = "rooted-app-dev") -> dict:
    return {
        "type": "service_account",
        "project_id": project_id,
        "private_key": _PRIVATE_KEY,
        "client_email": f"backend@{project_id}.iam.gserviceaccount.com",
        "token_uri": "https://oauth2.googleapis.com/token",
    }


class FakeOtpTokenStore:
    """In-memory OtpTokenPort for testing challenge clearing and post-commit failure reporting."""

    def __init__(self, *, fail_on_emails: Optional[set[str]] = None) -> None:
        self.challenges: dict[str, OtpChallenge] = {}
        self.cleared_emails: list[str] = []
        self.fail_on_emails: set[str] = fail_on_emails or set()

    async def store(self, email: str, challenge: OtpChallenge, ttl_seconds: int) -> None:
        self.challenges[email.strip().lower()] = challenge

    async def get(self, email: str) -> Optional[OtpChallenge]:
        return self.challenges.get(email.strip().lower())

    async def consume(self, email: str, challenge: OtpChallenge) -> bool:
        key = email.strip().lower()
        if self.challenges.get(key) != challenge:
            return False
        self.challenges.pop(key, None)
        return True

    async def clear(self, email: str) -> None:
        key = email.strip().lower()
        if key in self.fail_on_emails:
            raise RuntimeError(f"redis unavailable for {key}")
        self.challenges.pop(key, None)
        self.cleared_emails.append(key)

    async def list_fixed(self) -> list[tuple[str, OtpChallenge]]:
        return [(email, ch) for email, ch in self.challenges.items() if ch.delivery_mode is OtpDeliveryMode.FIXED]

    async def allow_request(self, email: str, *, max_requests: int, window_seconds: int) -> bool:
        return True


def _default_server_template() -> dict[str, Any]:
    return {
        "parameters": {
            "otp_test_mode_enabled": {"defaultValue": {"value": "false"}, "valueType": "BOOLEAN"},
            "otp_test_allowlist": {"defaultValue": {"value": "[]"}, "valueType": "JSON"},
        },
        "conditions": [],
        "version": {"versionNumber": "1"},
    }


def _delete_all_firebase_apps() -> None:
    for app in list(firebase_admin._apps.values()):
        firebase_admin.delete_app(app)


class FakeServerTemplateStore:
    """Controlled Firebase Remote Config Server template store with ETag optimistic concurrency."""

    def __init__(self, template: Optional[dict[str, Any]] = None, *, etag: str = "etag-1") -> None:
        self.template: dict[str, Any] = copy.deepcopy(template) if template is not None else _default_server_template()
        self.etag: str = etag
        self._version_counter: int = 1
        self.fetch_calls: list[str] = []
        self.publish_calls: list[tuple[str, dict[str, Any], str]] = []
        self.fetch_error: Optional[Exception] = None
        self.publish_error: Optional[Exception] = None
        self.on_before_publish: Optional[Callable[["FakeServerTemplateStore"], None]] = None

    async def fetch_server_template(self, app: firebase_admin.App) -> tuple[dict[str, Any], str]:
        self.fetch_calls.append(app.project_id)
        if self.fetch_error is not None:
            raise self.fetch_error
        return copy.deepcopy(self.template), self.etag

    async def publish_server_template(self, app: firebase_admin.App, template_data: dict[str, Any], etag: str) -> tuple[dict[str, Any], str]:
        self.publish_calls.append((app.project_id, copy.deepcopy(template_data), etag))
        if self.on_before_publish is not None:
            self.on_before_publish(self)
        if self.publish_error is not None:
            raise self.publish_error
        if etag != self.etag:
            raise OtpTestPolicyConflictError(
                f"Concurrent edit conflict while publishing Firebase Remote Config Server template (expected {self.etag!r}, got {etag!r}); "
                "refused to force overwrite"
            )
        self._version_counter += 1
        self.etag = f"etag-{self._version_counter}"
        published = copy.deepcopy(template_data)
        published["version"] = {"versionNumber": str(self._version_counter)}
        self.template = published
        return copy.deepcopy(published), self.etag

    async def as_sdk_get_server_template(self, app=None, default_config=None):
        """Serve the current stored template through the real firebase_admin ServerTemplate evaluator."""
        return remote_config.init_server_template(app=app, default_config=default_config, template_data_json=json.dumps(self.template))


def _run_db(coro):
    return asyncio.run(coro)


async def _open_session_or_skip() -> Session:
    session = Session(echo=False, use_poll=False, postgres_connection=PostgresConnection())
    try:
        await asyncio.wait_for(session.fetchval("SELECT 1"), timeout=3)
    except Exception as error:  # noqa: BLE001
        await session.close()
        pytest.skip(f"PostgreSQL not reachable: {error}")
    return session


async def _purge_emails_and_extras(emails: list[str], fellowship_ids: list[UUID], role_ids: list[UUID]) -> None:
    session = Session(echo=False, use_poll=False, postgres_connection=PostgresConnection())
    try:
        if fellowship_ids:
            await session.delete(FellowshipMembership).where(FellowshipMembership.fellowship_id.in_(fellowship_ids)).execute()
            await session.delete(FellowshipFellowship).where(FellowshipFellowship.id.in_(fellowship_ids)).execute()
        if emails:
            normalized = [e.strip().lower() for e in emails]
            auth_ids = await session.select(AuthUser.id).where(sa.func.lower(AuthUser.email).in_(normalized)).fetchvals() or []
            if auth_ids:
                end_ids = await session.select(AppUser.id).where(AppUser.auth_user_id.in_(auth_ids)).fetchvals() or []
                if end_ids:
                    owned_fids = (
                        await session.select(FellowshipMembership.fellowship_id)
                        .distinct()
                        .where(FellowshipMembership.user_id.in_(end_ids))
                        .where(FellowshipMembership.role == "owner")
                        .fetchvals()
                        or []
                    )
                    if owned_fids:
                        await session.delete(FellowshipMembership).where(FellowshipMembership.fellowship_id.in_(owned_fids)).execute()
                        await session.delete(FellowshipFellowship).where(FellowshipFellowship.id.in_(owned_fids)).execute()
                    await session.delete(FellowshipPublication).where(FellowshipPublication.author_user_id.in_(end_ids)).execute()
                    await session.delete(FellowshipInvitation).where(FellowshipInvitation.created_by_user_id.in_(end_ids)).execute()
                    await session.delete(FellowshipReport).where(FellowshipReport.reporter_user_id.in_(end_ids)).execute()
                    await session.delete(AppUser).where(AppUser.id.in_(end_ids)).execute()
                await session.delete(AuthUser).where(AuthUser.id.in_(auth_ids)).execute()
        if role_ids:
            await session.delete(AuthRole).where(AuthRole.id.in_(role_ids)).execute()
        await session.commit()
    finally:
        await session.close()


async def _ensure_active_bible_1392() -> tuple[Optional[UUID], Optional[bool]]:
    """Ensure active Traditional Chinese Bible version 1392 exists; return (created_id, previous_is_active)."""
    session = await _open_session_or_skip()
    try:
        row = await (
            session.select(BibleVersion.id, BibleVersion.is_active).where(BibleVersion.youversion_bible_id == FIXED_TEST_END_USER_BIBLE_VERSION_ID).fetchrow()
        )
        if row is None:
            created_id = uuid4()
            await (
                session.insert(BibleVersion)
                .values(
                    id=created_id,
                    youversion_bible_id=FIXED_TEST_END_USER_BIBLE_VERSION_ID,
                    abbreviation="RCUV",
                    title="Revised Chinese Union Version",
                    language_tag="zh-Hant",
                    is_active=True,
                )
                .execute()
            )
            await session.commit()
            return created_id, None
        previous_active = bool(row["is_active"])
        if not previous_active:
            await session.update(BibleVersion).values(is_active=True).where(BibleVersion.id == row["id"]).execute()
            await session.commit()
        return None, previous_active
    finally:
        await session.close()


async def _restore_bible_1392(created_id: Optional[UUID], previous_active: Optional[bool]) -> None:
    session = Session(echo=False, use_poll=False, postgres_connection=PostgresConnection())
    try:
        if created_id is not None:
            await session.delete(BibleVersion).where(BibleVersion.id == created_id).execute()
        elif previous_active is not None:
            await (
                session.update(BibleVersion)
                .values(is_active=previous_active)
                .where(BibleVersion.youversion_bible_id == FIXED_TEST_END_USER_BIBLE_VERSION_ID)
                .execute()
            )
        await session.commit()
    finally:
        await session.close()


class ResetEnvFixture:
    """Tracks extra rows created by a test so teardown leaves PostgreSQL clean."""

    def __init__(self, otp_store: FakeOtpTokenStore, remote_config_store: FakeServerTemplateStore) -> None:
        self.otp_store = otp_store
        self.remote_config_store = remote_config_store
        self.extra_emails: list[str] = []
        self.extra_fellowship_ids: list[UUID] = []
        self.extra_role_ids: list[UUID] = []


@pytest.fixture
def reset_env(monkeypatch: pytest.MonkeyPatch):
    _delete_all_firebase_apps()
    created_bible_id, previous_bible_active = _run_db(_ensure_active_bible_1392())
    _run_db(_purge_emails_and_extras(FIXED_EMAILS, [], []))

    otp_store = FakeOtpTokenStore()
    remote_config_store = FakeServerTemplateStore()
    monkeypatch.setattr(settings, "ENV", "dev")
    monkeypatch.setattr(settings, "FIREBASE_CREDENTIALS", _firebase_credentials("rooted-app-dev"))
    monkeypatch.setattr(reset_cli_module, "_create_otp_token_store", lambda _container: otp_store)
    monkeypatch.setattr(
        reset_cli_module,
        "_create_remote_config_synchronizer",
        lambda: FirebaseOtpTestPolicySynchronizer(settings.FIREBASE_CREDENTIALS, template_client=remote_config_store),
    )

    env = ResetEnvFixture(otp_store, remote_config_store)
    try:
        yield env
    finally:
        _delete_all_firebase_apps()
        _run_db(_purge_emails_and_extras(FIXED_EMAILS + env.extra_emails, env.extra_fellowship_ids, env.extra_role_ids))
        _run_db(_restore_bible_1392(created_bible_id, previous_bible_active))


async def _fetch_fixed_users_state() -> dict[str, dict]:
    session = Session(echo=False, use_poll=False, postgres_connection=PostgresConnection())
    try:
        rows = await (
            session.select(
                AuthUser.id.label("auth_user_id"),
                AuthUser.email.label("email"),
                AuthUser.password_hash.label("password_hash"),
                AuthUser.is_admin.label("is_admin"),
                AuthUser.is_superuser.label("is_superuser"),
                AuthUser.verified.label("verified"),
                AuthUser.is_active.label("is_active"),
                AppUser.id.label("end_user_id"),
                AppUserPreferences.display_name.label("display_name"),
                AppUserPreferences.bible_version.label("bible_version"),
                AppUserPreferences.theme.label("theme"),
                AppUserPreferences.font_scale.label("font_scale"),
                AppUserPreferences.week_start.label("week_start"),
                AppUserPreferences.primary_fellowship_id.label("primary_fellowship_id"),
            )
            .select_from(AuthUser)
            .outerjoin(AppUser, AppUser.auth_user_id == AuthUser.id)
            .outerjoin(AppUserPreferences, AppUserPreferences.user_id == AppUser.id)
            .where(sa.func.lower(AuthUser.email).in_(FIXED_EMAILS))
            .fetch()
        )
        return {row["email"]: dict(row) for row in (rows or [])}
    finally:
        await session.close()


async def _create_end_user(
    session: Session,
    *,
    email: str,
    display_name: str,
    password_hash: Optional[str] = None,
    is_admin: bool = False,
    is_superuser: bool = False,
    create_end_user: bool = True,
    bible_version: str = "1392",
    primary_fellowship_id: Optional[UUID] = None,
) -> tuple[UUID, Optional[UUID]]:
    auth_id = uuid4()
    await (
        session.insert(AuthUser)
        .values(id=auth_id, email=email, password_hash=password_hash, verified=True, is_active=True, is_admin=is_admin, is_superuser=is_superuser)
        .execute()
    )
    if not create_end_user:
        return auth_id, None
    end_id = uuid4()
    await session.insert(AppUser).values(id=end_id, auth_user_id=auth_id).execute()
    await (
        session.insert(AppUserPreferences)
        .values(
            id=uuid4(),
            user_id=end_id,
            display_name=display_name,
            theme="system",
            font_scale="M",
            bible_version=bible_version,
            week_start="sunday",
            primary_fellowship_id=primary_fellowship_id,
        )
        .execute()
    )
    return auth_id, end_id


def test_first_creation_provisions_ten_fixed_users_with_zh_tw_defaults_and_no_options(reset_env: ResetEnvFixture) -> None:
    runner = CliRunner()

    # Command must not expose arbitrary count/email/force options.
    bad_option = runner.invoke(cli, ["reset-test-end-users", "--force"])
    assert bad_option.exit_code != 0

    result = runner.invoke(cli, ["reset-test-end-users"])
    assert result.exit_code == 0, result.output

    state = _run_db(_fetch_fixed_users_state())
    assert len(state) == 10
    for email, expected_name in FIXED_TEST_END_USERS:
        row = state[email]
        assert row["display_name"] == expected_name
        assert row["bible_version"] == "1392"
        assert row["theme"] == "system"
        assert row["font_scale"] == "M"
        assert row["week_start"] == "sunday"
        assert row["primary_fellowship_id"] is None
        assert row["password_hash"] is None
        assert row["is_admin"] is False
        assert row["is_superuser"] is False
        assert row["verified"] is True
        assert row["is_active"] is True
        assert email in result.output
        assert str(row["auth_user_id"]) in result.output
        assert str(row["end_user_id"]) in result.output

    # Output reports DB and Remote Config outcomes without printing OTPs, tokens, or credentials.
    assert "Database reset: committed (10 created, 0 replaced" in result.output
    assert "Remote Config: published to rooted-app-dev Server template" in result.output
    assert "otp_test_mode_enabled=true" in result.output
    assert "123456" not in result.output
    assert "BEGIN PRIVATE KEY" not in result.output
    assert reset_env.otp_store.cleared_emails == FIXED_EMAILS
    assert len(reset_env.remote_config_store.publish_calls) == 1


def test_partially_existing_set_replaces_existing_and_preserves_unrelated_local_domain(reset_env: ResetEnvFixture) -> None:
    other_local_email = "test011@test.local"
    unrelated_email = f"unrelated-{uuid4().hex[:8]}@example.com"
    reset_env.extra_emails.extend([other_local_email, unrelated_email])

    async def seed() -> tuple[UUID, UUID, UUID, UUID]:
        session = Session(echo=False, use_poll=False, postgres_connection=PostgresConnection())
        try:
            old_auth_1, old_end_1 = await _create_end_user(session, email="test001@test.local", display_name="Old One", bible_version="111")
            old_auth_5, old_end_5 = await _create_end_user(session, email="test005@test.local", display_name="Old Five", bible_version="111")
            other_local_auth, _ = await _create_end_user(session, email=other_local_email, display_name="Keep Local 11")
            unrelated_auth, _ = await _create_end_user(session, email=unrelated_email, display_name="Keep Unrelated")
            assert old_end_1 is not None and old_end_5 is not None
            await session.insert(LessonNote).values(id=uuid4(), user_id=old_end_1, date=date(2026, 12, 1), body="old private note").execute()
            await session.commit()
            return old_auth_1, old_end_1, other_local_auth, unrelated_auth
        finally:
            await session.close()

    old_auth_1, old_end_1, other_local_auth, unrelated_auth = _run_db(seed())

    runner = CliRunner()
    result = runner.invoke(cli, ["reset-test-end-users"])
    assert result.exit_code == 0, result.output
    assert "8 created, 2 replaced" in result.output

    state = _run_db(_fetch_fixed_users_state())
    assert len(state) == 10
    assert state["test001@test.local"]["auth_user_id"] != old_auth_1
    assert state["test001@test.local"]["end_user_id"] != old_end_1
    assert state["test001@test.local"]["display_name"] == "Test User 01"
    assert state["test001@test.local"]["bible_version"] == "1392"

    async def verify_survivors() -> tuple[int, int, int]:
        session = Session(echo=False, use_poll=False, postgres_connection=PostgresConnection())
        try:
            survivors = await session.select(sa.func.count()).select_from(AuthUser).where(AuthUser.id.in_([other_local_auth, unrelated_auth])).fetchval()
            old_notes = await session.select(sa.func.count()).select_from(LessonNote).where(LessonNote.user_id == old_end_1).fetchval()
            new_notes = (
                await session.select(sa.func.count()).select_from(LessonNote).where(LessonNote.user_id == state["test001@test.local"]["end_user_id"]).fetchval()
            )
            return int(survivors or 0), int(old_notes or 0), int(new_notes or 0)
        finally:
            await session.close()

    survivors, old_notes, new_notes = _run_db(verify_survivors())
    assert survivors == 2
    assert old_notes == 0
    assert new_notes == 0


def test_repeat_reset_purges_private_owned_and_non_owned_data_while_preserving_unrelated_users(reset_env: ResetEnvFixture) -> None:
    runner = CliRunner()
    first = runner.invoke(cli, ["reset-test-end-users"])
    assert first.exit_code == 0, first.output
    first_state = _run_db(_fetch_fixed_users_state())

    other_owner_email = f"owner-{uuid4().hex[:8]}@example.com"
    other_member_email = f"member-{uuid4().hex[:8]}@example.com"
    other_applicant_email = f"applicant-{uuid4().hex[:8]}@example.com"
    reset_env.extra_emails.extend([other_owner_email, other_member_email, other_applicant_email])

    now = datetime.now(UTC)
    owned_active_fid = uuid4()
    owned_dissolved_fid = uuid4()
    non_owned_fid = uuid4()
    reset_env.extra_fellowship_ids.extend([owned_active_fid, owned_dissolved_fid, non_owned_fid])

    async def populate_rich_graph() -> dict[str, UUID]:
        session = Session(echo=False, use_poll=False, postgres_connection=PostgresConnection())
        try:
            t1_auth, t1_end = first_state["test001@test.local"]["auth_user_id"], first_state["test001@test.local"]["end_user_id"]
            t2_end = first_state["test002@test.local"]["end_user_id"]
            t3_end = first_state["test003@test.local"]["end_user_id"]
            t4_end = first_state["test004@test.local"]["end_user_id"]

            other_owner_auth, other_owner_end = await _create_end_user(session, email=other_owner_email, display_name="Other Owner")
            other_member_auth, other_member_end = await _create_end_user(session, email=other_member_email, display_name="Other Member")
            other_applicant_auth, other_applicant_end = await _create_end_user(session, email=other_applicant_email, display_name="Other Applicant")
            assert other_owner_end and other_member_end and other_applicant_end

            # 1) Private devotion, push, auth device, identity link, refresh token on test001
            await session.insert(EncounterDay).values(id=uuid4(), user_id=t1_end, date=date(2026, 12, 1)).execute()
            await session.insert(LessonNote).values(id=uuid4(), user_id=t1_end, date=date(2026, 12, 1), body="t1 note").execute()
            await session.insert(EncounterStreak).values(id=uuid4(), user_id=t1_end, current_streak_length=3, longest_streak=5).execute()
            push_dev_id = uuid4()
            push_notif_id = uuid4()
            await (
                session.insert(PushDevice)
                .values(id=push_dev_id, end_user_id=t1_end, device_key=f"dev-{uuid4().hex}", token=f"fcm-{uuid4().hex}", platform="ios")
                .execute()
            )
            await session.insert(PushNotification).values(id=push_notif_id, end_user_id=t1_end, category="fellowship", title="Hi", body="Body").execute()
            await session.insert(PushNotificationDelivery).values(id=uuid4(), notification_id=push_notif_id, device_id=push_dev_id, status="sent").execute()
            auth_dev_id = uuid4()
            await session.insert(AuthDevice).values(id=auth_dev_id, user_id=t1_auth).execute()
            await (
                session.insert(AuthRefreshToken)
                .values(
                    id=uuid4(), user_id=t1_auth, device_id=auth_dev_id, token_hash=f"hash-{uuid4().hex}", family_id=uuid4(), expires_at=now + timedelta(days=7)
                )
                .execute()
            )
            provider_exists = await session.select(AuthIdentityProvider.code).where(AuthIdentityProvider.code == "google").fetchval()
            if provider_exists:
                await session.insert(AuthIdentityLink).values(id=uuid4(), user_id=t1_auth, provider="google", provider_subject=f"sub-{uuid4().hex}").execute()

            # Unrelated user private devotion data (must survive!)
            await session.insert(LessonNote).values(id=uuid4(), user_id=other_member_end, date=date(2026, 12, 1), body="other note").execute()

            # 2) Active Fellowship owned by test001 (with group, other_member, primary_fellowship_id, publications, comments, application, invitation)
            await session.insert(FellowshipFellowship).values(id=owned_active_fid, name="T1 Owned Active", discoverability="private").execute()
            owned_group_id = uuid4()
            await session.insert(FellowshipGroup).values(id=owned_group_id, fellowship_id=owned_active_fid, name="T1 Group").execute()
            t1_owned_mem_id = uuid4()
            other_in_owned_mem_id = uuid4()
            await (
                session.insert(FellowshipMembership)
                .values(id=t1_owned_mem_id, fellowship_id=owned_active_fid, user_id=t1_end, role="owner", group_id=owned_group_id)
                .execute()
            )
            await (
                session.insert(FellowshipMembership)
                .values(id=other_in_owned_mem_id, fellowship_id=owned_active_fid, user_id=other_member_end, role="member", group_id=owned_group_id)
                .execute()
            )
            await (
                session.update(AppUserPreferences)
                .values(primary_fellowship_id=owned_active_fid)
                .where(AppUserPreferences.user_id == other_member_end)
                .execute()
            )
            owned_inv_id = uuid4()
            await (
                session.insert(FellowshipInvitation)
                .values(
                    id=owned_inv_id,
                    fellowship_id=owned_active_fid,
                    token=f"tok-{uuid4().hex}",
                    admission_policy="approval",
                    validity="permanent",
                    created_by_user_id=t1_end,
                )
                .execute()
            )
            await (
                session.insert(FellowshipApplication)
                .values(
                    id=uuid4(),
                    fellowship_id=owned_active_fid,
                    invitation_id=owned_inv_id,
                    user_id=other_applicant_end,
                    status="pending",
                    covenant_accepted_at=now,
                )
                .execute()
            )
            await (
                session.insert(FellowshipReentryRestriction)
                .values(id=uuid4(), fellowship_id=owned_active_fid, user_id=other_applicant_end, restricted_by_user_id=t1_end)
                .execute()
            )
            other_post_in_owned = uuid4()
            await (
                session.insert(FellowshipPublication)
                .values(
                    id=other_post_in_owned,
                    fellowship_id=owned_active_fid,
                    kind="post",
                    status="active",
                    audience_scope="groups",
                    body="Other member post in T1 owned fellowship",
                    author_user_id=other_member_end,
                    author_membership_id=other_in_owned_mem_id,
                )
                .execute()
            )
            await (
                session.insert(FellowshipPublicationAudienceGroup)
                .values(id=uuid4(), publication_id=other_post_in_owned, fellowship_id=owned_active_fid, group_id=owned_group_id)
                .execute()
            )
            await (
                session.insert(FellowshipPublicationComment)
                .values(
                    id=uuid4(),
                    publication_id=other_post_in_owned,
                    fellowship_id=owned_active_fid,
                    author_user_id=other_member_end,
                    author_membership_id=other_in_owned_mem_id,
                    body="comment in owned",
                    status="active",
                )
                .execute()
            )

            # 3) Already-dissolved Fellowship attributable to test002 (must also be physically purged!)
            await (
                session.insert(FellowshipFellowship)
                .values(id=owned_dissolved_fid, name="T2 Already Dissolved", discoverability="private", is_deleted=True, delete_reason="dissolved")
                .execute()
            )
            dissolved_group_id = uuid4()
            await session.insert(FellowshipGroup).values(id=dissolved_group_id, fellowship_id=owned_dissolved_fid, name="Old Group").execute()
            await (
                session.insert(FellowshipMembership)
                .values(
                    id=uuid4(),
                    fellowship_id=owned_dissolved_fid,
                    user_id=t2_end,
                    role="owner",
                    group_id=dissolved_group_id,
                    is_deleted=True,
                    delete_reason="dissolved",
                )
                .execute()
            )
            await (
                session.insert(FellowshipPublication)
                .values(
                    id=uuid4(),
                    fellowship_id=owned_dissolved_fid,
                    kind="announcement",
                    status="active",
                    audience_scope="fellowship",
                    title="Old Dissolved Announcement",
                    body="body",
                    author_user_id=t2_end,
                )
                .execute()
            )

            # 4) Non-owned Fellowship owned by other_owner; test003 is sole Group Leader + authors all 5 kinds + invitation + report + care + notif pref
            await session.insert(FellowshipFellowship).values(id=non_owned_fid, name="Unrelated Fellowship", discoverability="private").execute()
            non_owned_group_id = uuid4()
            await session.insert(FellowshipGroup).values(id=non_owned_group_id, fellowship_id=non_owned_fid, name="Group Led By T3").execute()
            other_owner_mem_id = uuid4()
            other_member_non_owned_mem_id = uuid4()
            t3_non_owned_mem_id = uuid4()
            await (
                session.insert(FellowshipMembership).values(id=other_owner_mem_id, fellowship_id=non_owned_fid, user_id=other_owner_end, role="owner").execute()
            )
            await (
                session.insert(FellowshipMembership)
                .values(id=other_member_non_owned_mem_id, fellowship_id=non_owned_fid, user_id=other_member_end, role="member", group_id=non_owned_group_id)
                .execute()
            )
            await (
                session.insert(FellowshipMembership)
                .values(id=t3_non_owned_mem_id, fellowship_id=non_owned_fid, user_id=t3_end, role="group_leader", group_id=non_owned_group_id)
                .execute()
            )
            await session.insert(FellowshipCareRequest).values(id=uuid4(), membership_id=t3_non_owned_mem_id, status="open").execute()
            await (
                session.insert(FellowshipCareTracking).values(id=uuid4(), membership_id=t3_non_owned_mem_id, status="pending", status_updated_at=now).execute()
            )
            await session.insert(FellowshipNotificationPreference).values(id=uuid4(), membership_id=t3_non_owned_mem_id).execute()
            await (
                session.insert(FellowshipApplication)
                .values(id=uuid4(), fellowship_id=non_owned_fid, user_id=t4_end, status="pending", covenant_accepted_at=now)
                .execute()
            )

            # Other owner's publications (must survive!)
            owner_pub_id = uuid4()
            await (
                session.insert(FellowshipPublication)
                .values(
                    id=owner_pub_id,
                    fellowship_id=non_owned_fid,
                    kind="prayer",
                    status="active",
                    audience_scope="fellowship",
                    body="Owner prayer",
                    prayer_outcome="ongoing",
                    author_user_id=other_owner_end,
                    author_membership_id=other_owner_mem_id,
                )
                .execute()
            )
            owner_gathering_id = uuid4()
            await (
                session.insert(FellowshipPublication)
                .values(
                    id=owner_gathering_id,
                    fellowship_id=non_owned_fid,
                    kind="gathering",
                    status="active",
                    audience_scope="fellowship",
                    title="Owner Gathering",
                    body="Owner gathering body",
                    author_user_id=other_owner_end,
                    author_membership_id=other_owner_mem_id,
                )
                .execute()
            )
            await (
                session.insert(FellowshipPublicationGathering)
                .values(
                    id=uuid4(),
                    publication_id=owner_gathering_id,
                    fellowship_id=non_owned_fid,
                    schedule="one_time",
                    time_zone="Asia/Taipei",
                    start_date=date(2026, 12, 12),
                    start_time=time(10, 0),
                    format="online",
                    online_url="https://meet.example.com/owner",
                )
                .execute()
            )
            # test003 RSVP on owner's gathering (must be removed!)
            await (
                session.insert(FellowshipGatheringRsvp)
                .values(id=uuid4(), publication_id=owner_gathering_id, user_id=t3_end, membership_id=t3_non_owned_mem_id, answer="attending", answered_at=now)
                .execute()
            )
            # test003 comment, prayer, report on owner's publication (must be removed!)
            await (
                session.insert(FellowshipPublicationComment)
                .values(
                    id=uuid4(),
                    publication_id=owner_pub_id,
                    fellowship_id=non_owned_fid,
                    author_user_id=t3_end,
                    author_membership_id=t3_non_owned_mem_id,
                    body="T3 comment on owner pub",
                    status="active",
                )
                .execute()
            )
            await session.insert(FellowshipPublicationPrayer).values(id=uuid4(), publication_id=owner_pub_id, user_id=t3_end).execute()
            t3_report_id = uuid4()
            await (
                session.insert(FellowshipReport)
                .values(
                    id=t3_report_id,
                    publication_id=owner_pub_id,
                    fellowship_id=non_owned_fid,
                    reporter_user_id=t3_end,
                    reporter_membership_id=t3_non_owned_mem_id,
                    reason="spam",
                    status="open",
                )
                .execute()
            )
            # test003 invitation in non-owned fellowship (must be removed!)
            t3_inv_id = uuid4()
            await (
                session.insert(FellowshipInvitation)
                .values(
                    id=t3_inv_id,
                    fellowship_id=non_owned_fid,
                    token=f"tok-{uuid4().hex}",
                    admission_policy="direct",
                    validity="7d",
                    expires_at=now + timedelta(days=7),
                    created_by_user_id=t3_end,
                )
                .execute()
            )

            # test003 authors ALL 5 kinds in non-owned fellowship, including announcement & gathering,
            # with other_member dependent comments/prayers/RSVPs/reports on them!
            t3_pub_ids: list[UUID] = []
            for kind in ("post", "share", "prayer", "announcement", "gathering"):
                pub_id = uuid4()
                t3_pub_ids.append(pub_id)
                pub_values = {
                    "id": pub_id,
                    "fellowship_id": non_owned_fid,
                    "kind": kind,
                    "status": "active",
                    "audience_scope": "fellowship",
                    "title": f"T3 {kind}",
                    "body": f"T3 {kind} body",
                    "author_user_id": t3_end,
                    "author_membership_id": t3_non_owned_mem_id,
                }
                if kind == "prayer":
                    pub_values["prayer_outcome"] = "ongoing"
                await session.insert(FellowshipPublication).values(**pub_values).execute()
                await (
                    session.insert(FellowshipPublicationComment)
                    .values(
                        id=uuid4(),
                        publication_id=pub_id,
                        fellowship_id=non_owned_fid,
                        author_user_id=other_member_end,
                        author_membership_id=other_member_non_owned_mem_id,
                        body="Other member comment on T3 pub",
                        status="active",
                    )
                    .execute()
                )
                if kind == "prayer":
                    await session.insert(FellowshipPublicationPrayer).values(id=uuid4(), publication_id=pub_id, user_id=other_member_end).execute()
                if kind == "gathering":
                    await (
                        session.insert(FellowshipPublicationGathering)
                        .values(
                            id=uuid4(),
                            publication_id=pub_id,
                            fellowship_id=non_owned_fid,
                            schedule="one_time",
                            time_zone="Asia/Taipei",
                            start_date=date(2026, 12, 10),
                            start_time=time(19, 30),
                            format="online",
                            online_url="https://meet.example.com/t3",
                        )
                        .execute()
                    )
                    await (
                        session.insert(FellowshipGatheringRsvp)
                        .values(
                            id=uuid4(),
                            publication_id=pub_id,
                            user_id=other_member_end,
                            membership_id=other_member_non_owned_mem_id,
                            answer="attending",
                            answered_at=now,
                        )
                        .execute()
                    )
                if kind == "announcement":
                    await (
                        session.insert(FellowshipReport)
                        .values(
                            id=uuid4(),
                            publication_id=pub_id,
                            fellowship_id=non_owned_fid,
                            reporter_user_id=other_member_end,
                            reporter_membership_id=other_member_non_owned_mem_id,
                            reason="other",
                            status="open",
                        )
                        .execute()
                    )

            await session.commit()
            return {
                "other_owner_auth": other_owner_auth,
                "other_owner_end": other_owner_end,
                "other_member_auth": other_member_auth,
                "other_member_end": other_member_end,
                "other_applicant_auth": other_applicant_auth,
                "owner_pub_id": owner_pub_id,
                "owner_gathering_id": owner_gathering_id,
                "non_owned_group_id": non_owned_group_id,
                "t3_non_owned_mem_id": t3_non_owned_mem_id,
                "t3_inv_id": t3_inv_id,
                "t3_report_id": t3_report_id,
            }
        finally:
            await session.close()

    ids = _run_db(populate_rich_graph())

    second = runner.invoke(cli, ["reset-test-end-users"])
    assert second.exit_code == 0, second.output
    assert "0 created, 10 replaced, 2 owned Fellowship(s) dissolved and purged" in second.output

    second_state = _run_db(_fetch_fixed_users_state())
    assert len(second_state) == 10
    for email, _ in FIXED_TEST_END_USERS:
        assert second_state[email]["auth_user_id"] != first_state[email]["auth_user_id"]
        assert second_state[email]["end_user_id"] != first_state[email]["end_user_id"]

    async def verify_cleanup() -> None:
        session = Session(echo=False, use_poll=False, postgres_connection=PostgresConnection())
        try:
            old_t1_auth = first_state["test001@test.local"]["auth_user_id"]
            old_t1_end = first_state["test001@test.local"]["end_user_id"]

            # Old private/auth/push state gone
            assert await session.select(sa.func.count()).select_from(EncounterDay).where(EncounterDay.user_id == old_t1_end).fetchval() == 0
            assert await session.select(sa.func.count()).select_from(LessonNote).where(LessonNote.user_id == old_t1_end).fetchval() == 0
            assert await session.select(sa.func.count()).select_from(EncounterStreak).where(EncounterStreak.user_id == old_t1_end).fetchval() == 0
            assert await session.select(sa.func.count()).select_from(PushDevice).where(PushDevice.end_user_id == old_t1_end).fetchval() == 0
            assert await session.select(sa.func.count()).select_from(PushNotification).where(PushNotification.end_user_id == old_t1_end).fetchval() == 0
            assert await session.select(sa.func.count()).select_from(AuthDevice).where(AuthDevice.user_id == old_t1_auth).fetchval() == 0
            assert await session.select(sa.func.count()).select_from(AuthRefreshToken).where(AuthRefreshToken.user_id == old_t1_auth).fetchval() == 0
            assert await session.select(sa.func.count()).select_from(AuthIdentityLink).where(AuthIdentityLink.user_id == old_t1_auth).fetchval() == 0

            # Owned Fellowships (both active and already-dissolved) physically purged!
            assert (
                await session.select(sa.func.count())
                .select_from(FellowshipFellowship)
                .where(FellowshipFellowship.id.in_([owned_active_fid, owned_dissolved_fid]))
                .fetchval()
                == 0
            )
            assert (
                await session.select(sa.func.count())
                .select_from(FellowshipGroup)
                .where(FellowshipGroup.fellowship_id.in_([owned_active_fid, owned_dissolved_fid]))
                .fetchval()
                == 0
            )
            assert (
                await session.select(sa.func.count())
                .select_from(FellowshipPublication)
                .where(FellowshipPublication.fellowship_id.in_([owned_active_fid, owned_dissolved_fid]))
                .fetchval()
                == 0
            )

            # Surviving unrelated users & their private data + cleared primary_fellowship_id
            assert (
                await session.select(sa.func.count())
                .select_from(AuthUser)
                .where(AuthUser.id.in_([ids["other_owner_auth"], ids["other_member_auth"], ids["other_applicant_auth"]]))
                .fetchval()
                == 3
            )
            other_member_primary = await (
                session.select(AppUserPreferences.primary_fellowship_id).where(AppUserPreferences.user_id == ids["other_member_end"]).fetchval()
            )
            assert other_member_primary is None
            assert await session.select(sa.func.count()).select_from(LessonNote).where(LessonNote.user_id == ids["other_member_end"]).fetchval() == 1

            # Non-owned Fellowship preserved, T3's publications (all 5 kinds), invitation, report, comments, prayers,
            # RSVPs, care, notification preferences, and T4's application gone;
            # Group remains operating with 0 active Group Leaders (Awaiting Group Leader)!
            assert await session.select(sa.func.count()).select_from(FellowshipFellowship).where(FellowshipFellowship.id == non_owned_fid).fetchval() == 1
            remaining_pubs = set(await session.select(FellowshipPublication.id).where(FellowshipPublication.fellowship_id == non_owned_fid).fetchvals() or [])
            assert remaining_pubs == {ids["owner_pub_id"], ids["owner_gathering_id"]}
            assert await session.select(sa.func.count()).select_from(FellowshipInvitation).where(FellowshipInvitation.id == ids["t3_inv_id"]).fetchval() == 0
            assert await session.select(sa.func.count()).select_from(FellowshipReport).where(FellowshipReport.id == ids["t3_report_id"]).fetchval() == 0
            assert (
                await session.select(sa.func.count())
                .select_from(FellowshipCareRequest)
                .where(FellowshipCareRequest.membership_id == ids["t3_non_owned_mem_id"])
                .fetchval()
                == 0
            )
            assert (
                await session.select(sa.func.count())
                .select_from(FellowshipCareTracking)
                .where(FellowshipCareTracking.membership_id == ids["t3_non_owned_mem_id"])
                .fetchval()
                == 0
            )
            assert (
                await session.select(sa.func.count())
                .select_from(FellowshipNotificationPreference)
                .where(FellowshipNotificationPreference.membership_id == ids["t3_non_owned_mem_id"])
                .fetchval()
                == 0
            )
            assert (
                await session.select(sa.func.count())
                .select_from(FellowshipApplication)
                .where(FellowshipApplication.fellowship_id.in_([owned_active_fid, owned_dissolved_fid, non_owned_fid]))
                .fetchval()
                == 0
            )
            assert (
                await session.select(sa.func.count())
                .select_from(FellowshipReentryRestriction)
                .where(FellowshipReentryRestriction.fellowship_id.in_([owned_active_fid, owned_dissolved_fid]))
                .fetchval()
                == 0
            )
            assert (
                await session.select(sa.func.count())
                .select_from(FellowshipPublicationAudienceGroup)
                .where(FellowshipPublicationAudienceGroup.fellowship_id.in_([owned_active_fid, owned_dissolved_fid]))
                .fetchval()
                == 0
            )
            assert (
                await session.select(sa.func.count())
                .select_from(FellowshipGatheringRsvp)
                .where(FellowshipGatheringRsvp.publication_id == ids["owner_gathering_id"])
                .fetchval()
                == 0
            )
            assert (
                await session.select(sa.func.count())
                .select_from(FellowshipPublicationGathering)
                .where(FellowshipPublicationGathering.fellowship_id == non_owned_fid)
                .fetchval()
                == 1
            )
            assert (
                await session.select(sa.func.count())
                .select_from(FellowshipPublicationComment)
                .where(FellowshipPublicationComment.fellowship_id == non_owned_fid)
                .fetchval()
                == 0
            )
            assert (
                await session.select(sa.func.count())
                .select_from(FellowshipPublicationPrayer)
                .where(FellowshipPublicationPrayer.publication_id == ids["owner_pub_id"])
                .fetchval()
                == 0
            )
            group_active = await (
                session.select(FellowshipGroup.id)
                .where(FellowshipGroup.id == ids["non_owned_group_id"])
                .where(FellowshipGroup.is_deleted == False)
                .where(FellowshipGroup.archived_at.is_(None))
                .fetchval()
            )
            assert group_active == ids["non_owned_group_id"]
            group_leaders = await (
                session.select(sa.func.count())
                .select_from(FellowshipMembership)
                .where(FellowshipMembership.group_id == ids["non_owned_group_id"])
                .where(FellowshipMembership.role.in_(["group_leader", "admin", "owner"]))
                .where(FellowshipMembership.is_deleted == False)
                .fetchval()
            )
            assert group_leaders == 0
            # other_member is still in the group
            other_still_member = await (
                session.select(sa.func.count())
                .select_from(FellowshipMembership)
                .where(FellowshipMembership.fellowship_id == non_owned_fid)
                .where(FellowshipMembership.user_id == ids["other_member_end"])
                .where(FellowshipMembership.is_deleted == False)
                .fetchval()
            )
            assert other_still_member == 1
        finally:
            await session.close()

    _run_db(verify_cleanup())


@pytest.mark.parametrize("admin_marker", ["is_admin", "is_superuser", "password_hash", "role"])
def test_admin_collision_rejects_whole_batch_without_mutations(reset_env: ResetEnvFixture, admin_marker: str) -> None:
    async def seed_collision() -> tuple[UUID, UUID]:
        session = Session(echo=False, use_poll=False, postgres_connection=PostgresConnection())
        try:
            existing_normal_auth, _ = await _create_end_user(session, email="test001@test.local", display_name="Keep Untouched")
            admin_auth, _ = await _create_end_user(
                session,
                email="test004@test.local",
                display_name="Admin Collision",
                is_admin=(admin_marker == "is_admin"),
                is_superuser=(admin_marker == "is_superuser"),
                password_hash=("hashed-pw" if admin_marker == "password_hash" else None),
                create_end_user=False,
            )
            if admin_marker == "role":
                role_id = uuid4()
                reset_env.extra_role_ids.append(role_id)
                await session.insert(AuthRole).values(id=role_id, code=f"test_role_{uuid4().hex[:8]}").execute()
                await session.insert(AuthUserRole).values(user_id=admin_auth, role_id=role_id).execute()
            await session.commit()
            return existing_normal_auth, admin_auth
        finally:
            await session.close()

    existing_normal_auth, admin_auth = _run_db(seed_collision())

    runner = CliRunner()
    result = runner.invoke(cli, ["reset-test-end-users"])
    assert result.exit_code != 0
    assert "Admin User" in result.output
    assert "test004@test.local" in result.output

    state = _run_db(_fetch_fixed_users_state())
    assert set(state.keys()) == {"test001@test.local", "test004@test.local"}
    assert state["test001@test.local"]["auth_user_id"] == existing_normal_auth
    assert state["test004@test.local"]["auth_user_id"] == admin_auth
    assert reset_env.otp_store.cleared_emails == []


@pytest.mark.parametrize(
    ("env_value", "firebase_creds", "expected_fragment"),
    [
        ("prod", _firebase_credentials("rooted-app-dev"), "ENV must be explicitly set"),
        (None, _firebase_credentials("rooted-app-dev"), "ENV must be explicitly set"),
        ("local", _firebase_credentials("rooted-app-dev"), "ENV must be explicitly set"),
        ("dev", {}, "Firebase credentials are not configured"),
        ("dev", {"project_id": "rooted-app-dev"}, "Firebase credentials are invalid"),
        ("dev", _firebase_credentials("rooted-app-prod"), "does not match required 'rooted-app-dev'"),
    ],
)
def test_environment_and_firebase_project_guards_reject_before_writes(
    reset_env: ResetEnvFixture, monkeypatch: pytest.MonkeyPatch, env_value: Optional[str], firebase_creds: dict, expected_fragment: str
) -> None:
    if env_value is None:
        monkeypatch.setattr(type(settings), "explicit_env", property(lambda _self: None))
    else:
        monkeypatch.setattr(settings, "ENV", env_value)
    monkeypatch.setattr(settings, "FIREBASE_CREDENTIALS", firebase_creds)

    runner = CliRunner()
    result = runner.invoke(cli, ["reset-test-end-users"])
    assert result.exit_code != 0
    assert expected_fragment in result.output
    assert _run_db(_fetch_fixed_users_state()) == {}
    assert reset_env.otp_store.cleared_emails == []
    assert reset_env.remote_config_store.fetch_calls == []
    assert reset_env.remote_config_store.publish_calls == []


def test_stg_environment_is_accepted(reset_env: ResetEnvFixture, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ENV", "stg")
    runner = CliRunner()
    result = runner.invoke(cli, ["reset-test-end-users"])
    assert result.exit_code == 0, result.output
    assert "Environment: stg | Firebase project: rooted-app-dev" in result.output
    assert len(_run_db(_fetch_fixed_users_state())) == 10


def test_missing_active_bible_1392_refuses_before_destructive_writes(reset_env: ResetEnvFixture) -> None:
    async def seed_and_deactivate() -> UUID:
        session = Session(echo=False, use_poll=False, postgres_connection=PostgresConnection())
        try:
            existing_auth, _ = await _create_end_user(session, email="test001@test.local", display_name="Keep Me")
            await session.update(BibleVersion).values(is_active=False).where(BibleVersion.youversion_bible_id == FIXED_TEST_END_USER_BIBLE_VERSION_ID).execute()
            await session.commit()
            return existing_auth
        finally:
            await session.close()

    existing_auth = _run_db(seed_and_deactivate())

    runner = CliRunner()
    result = runner.invoke(cli, ["reset-test-end-users"])
    assert result.exit_code != 0
    assert "1392" in result.output

    state = _run_db(_fetch_fixed_users_state())
    assert list(state.keys()) == ["test001@test.local"]
    assert state["test001@test.local"]["auth_user_id"] == existing_auth


def test_stale_sessions_and_otp_challenges_are_invalidated_and_external_failure_is_reported(reset_env: ResetEnvFixture) -> None:
    runner = CliRunner()
    assert runner.invoke(cli, ["reset-test-end-users"]).exit_code == 0
    before = _run_db(_fetch_fixed_users_state())
    old_auth_1 = before["test001@test.local"]["auth_user_id"]

    # Seed outstanding emailed + fixed OTP challenges before rerun.
    _run_db(reset_env.otp_store.store("test001@test.local", OtpChallenge.of("test001@test.local", "654321", OtpDeliveryMode.EMAIL), 600))
    _run_db(reset_env.otp_store.store("test002@test.local", OtpChallenge.of("test002@test.local", "123456", OtpDeliveryMode.FIXED), 600))

    assert runner.invoke(cli, ["reset-test-end-users"]).exit_code == 0

    # Old OTP challenges cannot authenticate replacement identities.
    assert _run_db(reset_env.otp_store.get("test001@test.local")) is None
    assert _run_db(reset_env.otp_store.get("test002@test.local")) is None

    # Old access-token subject no longer resolves to any auth.user row.
    async def old_subject_exists() -> bool:
        session = Session(echo=False, use_poll=False, postgres_connection=PostgresConnection())
        try:
            return (await UserRepository(session).get_detail_by_id(old_auth_1)) is not None
        finally:
            await session.close()

    assert _run_db(old_subject_exists()) is False

    # External store failure after DB commit reports committed IDs and exits nonzero without claiming rollback.
    reset_env.otp_store.fail_on_emails = {"test003@test.local"}
    after_before_fail = _run_db(_fetch_fixed_users_state())
    failed = runner.invoke(cli, ["reset-test-end-users"])
    assert failed.exit_code != 0
    assert "Database reset: committed" in failed.output
    assert "OTP challenges: FAILED (database changes were NOT rolled back)" in failed.output
    assert "Database changes were NOT rolled back" in failed.output

    after_fail = _run_db(_fetch_fixed_users_state())
    assert after_fail["test001@test.local"]["auth_user_id"] != after_before_fail["test001@test.local"]["auth_user_id"]


def test_mid_batch_failure_rolls_back_entire_database_transaction(reset_env: ResetEnvFixture, monkeypatch: pytest.MonkeyPatch) -> None:
    runner = CliRunner()
    assert runner.invoke(cli, ["reset-test-end-users"]).exit_code == 0
    before = _run_db(_fetch_fixed_users_state())
    old_t1_end = before["test001@test.local"]["end_user_id"]

    owned_fid = uuid4()
    reset_env.extra_fellowship_ids.append(owned_fid)

    async def seed_pre_failure_data() -> None:
        session = Session(echo=False, use_poll=False, postgres_connection=PostgresConnection())
        try:
            await session.insert(LessonNote).values(id=uuid4(), user_id=old_t1_end, date=date(2026, 12, 2), body="must survive rollback").execute()
            await session.insert(FellowshipFellowship).values(id=owned_fid, name="Rollback Fellowship", discoverability="private").execute()
            await session.insert(FellowshipMembership).values(id=uuid4(), fellowship_id=owned_fid, user_id=old_t1_end, role="owner").execute()
            await session.commit()
        finally:
            await session.close()

    _run_db(seed_pre_failure_data())
    _run_db(reset_env.otp_store.store("test001@test.local", OtpChallenge.of("test001@test.local", "111222", OtpDeliveryMode.EMAIL), 600))
    reset_env.otp_store.cleared_emails.clear()

    original_provision = EndUserProvisioningService.provision

    async def failing_provision(self, command):
        if command.email == "test006@test.local":
            raise RuntimeError("simulated mid-batch failure on test006")
        return await original_provision(self, command)

    monkeypatch.setattr(EndUserProvisioningService, "provision", failing_provision)

    failed = runner.invoke(cli, ["reset-test-end-users"])
    assert failed.exit_code != 0
    assert "rolled back" in failed.output

    # Entire batch rolled back: all original IDs, private note, owned fellowship, and OTP challenge are intact!
    after = _run_db(_fetch_fixed_users_state())
    assert after == before
    assert reset_env.otp_store.cleared_emails == []
    assert _run_db(reset_env.otp_store.get("test001@test.local")) is not None
    assert len(reset_env.remote_config_store.publish_calls) == 1  # only from the initial setup run, never from the failed run

    async def verify_intact() -> tuple[int, int]:
        session = Session(echo=False, use_poll=False, postgres_connection=PostgresConnection())
        try:
            note_count = await session.select(sa.func.count()).select_from(LessonNote).where(LessonNote.user_id == old_t1_end).fetchval()
            fellowship_count = await session.select(sa.func.count()).select_from(FellowshipFellowship).where(FellowshipFellowship.id == owned_fid).fetchval()
            return int(note_count or 0), int(fellowship_count or 0)
        finally:
            await session.close()

    assert _run_db(verify_intact()) == (1, 1)


def test_remote_config_merges_exact_emails_preserves_settings_and_deduplicates(reset_env: ResetEnvFixture) -> None:
    reset_env.remote_config_store.template = {
        "parameters": {
            "otp_test_mode_enabled": {
                "defaultValue": {"value": "false"},
                "valueType": "BOOLEAN",
                "description": "Toggle test passcodes",
                "conditionalValues": {"ios_beta": {"value": "false"}},
            },
            "otp_test_allowlist": {
                "defaultValue": {"value": json.dumps(["alice@example.com", "*@qa.example.com", "TEST001@test.local", "alice@example.com"])},
                "valueType": "JSON",
                "description": "Existing allowlist",
                "conditionalValues": {"ios_beta": {"value": '["ios@example.com"]'}},
            },
            "unrelated_server_flag": {"defaultValue": {"value": "keep-me"}, "valueType": "STRING"},
        },
        "parameterGroups": {
            "other_group": {"description": "Unrelated group", "parameters": {"group_param": {"defaultValue": {"value": "42"}, "valueType": "NUMBER"}}}
        },
        "conditions": [
            {
                "name": "ios_beta",
                "condition": {
                    "customSignal": {"customSignalOperator": "STRING_EXACTLY_MATCHES", "customSignalKey": "platform", "targetCustomSignalValues": ["ios-beta"]}
                },
            }
        ],
        "version": {"versionNumber": "7"},
    }
    reset_env.remote_config_store.etag = "etag-7"

    runner = CliRunner()
    first = runner.invoke(cli, ["reset-test-end-users"])
    assert first.exit_code == 0, first.output
    assert "Remote Config: published to rooted-app-dev Server template" in first.output
    assert "otp_test_mode_enabled=true" in first.output
    assert "otp_test_allowlist=12 entries, 9 added" in first.output
    assert "123456" not in first.output
    assert "BEGIN PRIVATE KEY" not in first.output

    assert len(reset_env.remote_config_store.publish_calls) == 1
    project_id, published_body, sent_etag = reset_env.remote_config_store.publish_calls[0]
    assert project_id == "rooted-app-dev"
    assert sent_etag == "etag-7"

    params = published_body["parameters"]
    assert params["otp_test_mode_enabled"]["defaultValue"] == {"value": "true"}
    assert params["otp_test_mode_enabled"]["valueType"] == "BOOLEAN"
    assert params["otp_test_mode_enabled"]["description"] == "Toggle test passcodes"
    assert params["otp_test_mode_enabled"]["conditionalValues"] == {"ios_beta": {"value": "false"}}

    allowlist = json.loads(params["otp_test_allowlist"]["defaultValue"]["value"])
    assert allowlist == [
        "alice@example.com",
        "*@qa.example.com",
        "TEST001@test.local",
        "test002@test.local",
        "test003@test.local",
        "test004@test.local",
        "test005@test.local",
        "test006@test.local",
        "test007@test.local",
        "test008@test.local",
        "test009@test.local",
        "test010@test.local",
    ]
    assert "*@test.local" not in allowlist
    assert params["otp_test_allowlist"]["description"] == "Existing allowlist"
    assert params["otp_test_allowlist"]["conditionalValues"] == {"ios_beta": {"value": '["ios@example.com"]'}}
    assert params["unrelated_server_flag"] == {"defaultValue": {"value": "keep-me"}, "valueType": "STRING"}
    assert published_body["parameterGroups"] == {
        "other_group": {"description": "Unrelated group", "parameters": {"group_param": {"defaultValue": {"value": "42"}, "valueType": "NUMBER"}}}
    }
    assert len(published_body["conditions"]) == 1
    assert published_body["conditions"][0]["name"] == "ios_beta"

    # Second run adds 0 duplicates and uses the updated ETag.
    second = runner.invoke(cli, ["reset-test-end-users"])
    assert second.exit_code == 0, second.output
    assert "otp_test_allowlist=12 entries, 0 added" in second.output
    assert len(reset_env.remote_config_store.publish_calls) == 2
    assert reset_env.remote_config_store.publish_calls[1][2] != "etag-7"


@pytest.mark.parametrize(
    ("template", "etag"),
    [
        ({"parameters": {"otp_test_mode_enabled": {"defaultValue": {"value": "yes"}}}, "conditions": []}, "etag-1"),
        ({"parameters": {"otp_test_allowlist": {"defaultValue": {"value": "not-json"}}}, "conditions": []}, "etag-1"),
        ({"parameters": {"otp_test_allowlist": {"defaultValue": {"value": '["alice@example.com", "*"]'}}}, "conditions": []}, "etag-1"),
        ({"parameters": {"otp_test_mode_enabled": {"defaultValue": {"useInAppDefault": True}}}, "conditions": []}, "etag-1"),
        ({"parameters": None, "conditions": []}, "etag-1"),
        (_default_server_template(), ""),
        (_default_server_template(), "*"),
    ],
    ids=["bad-flag", "bad-json", "wildcard-rule", "in-app-default", "null-parameters", "missing-etag", "wildcard-etag"],
)
def test_remote_config_rejects_invalid_existing_policy_before_destructive_db_writes(reset_env: ResetEnvFixture, template: dict[str, Any], etag: str) -> None:
    async def seed() -> UUID:
        session = Session(echo=False, use_poll=False, postgres_connection=PostgresConnection())
        try:
            auth_id, _ = await _create_end_user(session, email="test001@test.local", display_name="Keep Untouched")
            await session.commit()
            return auth_id
        finally:
            await session.close()

    existing_auth = _run_db(seed())
    reset_env.remote_config_store.template = template
    reset_env.remote_config_store.etag = etag

    runner = CliRunner()
    result = runner.invoke(cli, ["reset-test-end-users"])
    assert result.exit_code != 0
    assert "Remote Config preflight failed" in result.output
    assert reset_env.remote_config_store.publish_calls == []

    state = _run_db(_fetch_fixed_users_state())
    assert list(state.keys()) == ["test001@test.local"]
    assert state["test001@test.local"]["auth_user_id"] == existing_auth


def test_remote_config_preflight_fetch_failure_prevents_destructive_db_reset(reset_env: ResetEnvFixture) -> None:
    async def seed() -> UUID:
        session = Session(echo=False, use_poll=False, postgres_connection=PostgresConnection())
        try:
            auth_id, _ = await _create_end_user(session, email="test001@test.local", display_name="Keep Untouched")
            await session.commit()
            return auth_id
        finally:
            await session.close()

    existing_auth = _run_db(seed())
    reset_env.remote_config_store.fetch_error = RuntimeError("permission denied")

    runner = CliRunner()
    result = runner.invoke(cli, ["reset-test-end-users"])
    assert result.exit_code != 0
    assert "Remote Config preflight failed" in result.output
    assert reset_env.remote_config_store.publish_calls == []

    state = _run_db(_fetch_fixed_users_state())
    assert list(state.keys()) == ["test001@test.local"]
    assert state["test001@test.local"]["auth_user_id"] == existing_auth


@pytest.mark.parametrize(
    "template",
    [
        {
            "parameters": {
                "otp_test_mode_enabled": {"defaultValue": {"value": "false"}, "valueType": "BOOLEAN", "conditionalValues": {"always_off": {"value": "false"}}},
                "otp_test_allowlist": {"defaultValue": {"value": "[]"}, "valueType": "JSON"},
            },
            "conditions": [{"name": "always_off", "condition": {"true": {}}}],
        },
        {
            "parameters": {
                "otp_test_mode_enabled": {"defaultValue": {"value": "false"}, "valueType": "BOOLEAN"},
                "otp_test_allowlist": {
                    "defaultValue": {"value": "[]"},
                    "valueType": "JSON",
                    "conditionalValues": {"always_other": {"value": '["other@example.com"]'}},
                },
            },
            "conditions": [{"name": "always_other", "condition": {"true": {}}}],
        },
    ],
    ids=["flag-override", "allowlist-override"],
)
def test_remote_config_detects_effective_conditional_override_blocking_eligibility(reset_env: ResetEnvFixture, template: dict[str, Any]) -> None:
    async def seed() -> UUID:
        session = Session(echo=False, use_poll=False, postgres_connection=PostgresConnection())
        try:
            auth_id, _ = await _create_end_user(session, email="test001@test.local", display_name="Keep Untouched")
            await session.commit()
            return auth_id
        finally:
            await session.close()

    existing_auth = _run_db(seed())
    reset_env.remote_config_store.template = template

    runner = CliRunner()
    result = runner.invoke(cli, ["reset-test-end-users"])
    assert result.exit_code != 0
    assert "conditional override" in result.output
    assert reset_env.remote_config_store.publish_calls == []

    state = _run_db(_fetch_fixed_users_state())
    assert list(state.keys()) == ["test001@test.local"]
    assert state["test001@test.local"]["auth_user_id"] == existing_auth


def test_remote_config_concurrent_edit_conflict_reports_partial_success_without_force_overwrite(reset_env: ResetEnvFixture) -> None:
    concurrent_template = {
        "parameters": {
            "otp_test_mode_enabled": {"defaultValue": {"value": "false"}, "valueType": "BOOLEAN"},
            "otp_test_allowlist": {"defaultValue": {"value": '["concurrent@example.com"]'}, "valueType": "JSON"},
            "concurrent_edit_marker": {"defaultValue": {"value": "must-not-be-overwritten"}, "valueType": "STRING"},
        },
        "conditions": [],
        "version": {"versionNumber": "2"},
    }

    def simulate_concurrent_edit(store: FakeServerTemplateStore) -> None:
        store.template = copy.deepcopy(concurrent_template)
        store.etag = "etag-2-concurrent"

    reset_env.remote_config_store.on_before_publish = simulate_concurrent_edit

    runner = CliRunner()
    result = runner.invoke(cli, ["reset-test-end-users"])
    assert result.exit_code != 0
    assert "Database reset: committed" in result.output
    assert "Remote Config: FAILED" in result.output
    assert "Concurrent edit conflict" in result.output
    assert "Database changes were NOT rolled back" in result.output
    assert "rerunning" in result.output.lower()

    # Only one publish attempt with the specific ETag — never retried with If-Match: *.
    assert len(reset_env.remote_config_store.publish_calls) == 1
    assert reset_env.remote_config_store.publish_calls[0][2] == "etag-1"
    # Concurrent edit was preserved rather than overwritten.
    assert reset_env.remote_config_store.template == concurrent_template

    # Database reset DID commit all 10 new identities.
    state = _run_db(_fetch_fixed_users_state())
    assert sorted(state.keys()) == sorted(FIXED_EMAILS)
    for email in FIXED_EMAILS:
        assert str(state[email]["auth_user_id"]) in result.output
        assert str(state[email]["end_user_id"]) in result.output


def test_remote_config_publish_failure_after_commit_reports_partial_success(reset_env: ResetEnvFixture) -> None:
    reset_env.remote_config_store.publish_error = RuntimeError("HTTP 503 service unavailable")

    runner = CliRunner()
    result = runner.invoke(cli, ["reset-test-end-users"])
    assert result.exit_code != 0
    assert "Database reset: committed (10 created, 0 replaced" in result.output
    assert "OTP challenges: cleared" in result.output
    assert "Remote Config: FAILED" in result.output
    assert "Database changes were NOT rolled back" in result.output
    assert "another destructive reset" in result.output

    state = _run_db(_fetch_fixed_users_state())
    assert sorted(state.keys()) == sorted(FIXED_EMAILS)


def test_reset_to_otp_signin_integration_regression(reset_env: ResetEnvFixture, monkeypatch: pytest.MonkeyPatch) -> None:
    """
    End-to-end regression: CLI reset -> controlled Remote Config template -> real FirebaseOtpTestPolicy reader
    -> HTTP POST /auth/otp and POST /auth/otp/verify for a recreated fixed identity.
    """
    import httpx
    from fastapi import FastAPI
    from fastapi.responses import JSONResponse

    from portal.application.auth.app_auth_service import AppAuthService
    from portal.application.auth.member_login_service import MemberLoginService
    from portal.application.auth.otp_test_passcode_service import OtpTestPasscodeService
    from portal.container import Container
    from portal.exceptions.responses import ApiBaseException
    from portal.infrastructure.persistence.repositories.app.end_user_repository import EndUserRepository, PreferencesRepository
    from portal.infrastructure.persistence.repositories.bible.bible_repository import BibleRepository
    from portal.libs.depends.rate_limiters import WRITE_RATE_LIMITERS
    from portal.routers.apis.v1.auth import router as app_auth_router
    from tests.application.auth.test_app_auth_service import (
        StubJwtProvider,
        StubMemberRefreshAppBindingProvider,
        StubMemberWebAppRegistry,
        StubOtpMailer,
        StubPasswordProvider,
        StubRefreshTokenProvider,
    )

    monkeypatch.setattr(settings, "ENV", "stg")
    monkeypatch.setattr(settings, "OTP_FIXED_CODE", "654321")

    runner = CliRunner()
    assert runner.invoke(cli, ["reset-test-end-users"]).exit_code == 0
    before = _run_db(_fetch_fixed_users_state())
    old_auth_id = before["test001@test.local"]["auth_user_id"]
    old_end_user_id = before["test001@test.local"]["end_user_id"]

    # Seed old private state and an outstanding OTP challenge for test001@test.local, then disable Remote Config policy.
    async def seed_old_state() -> None:
        session = Session(echo=False, use_poll=False, postgres_connection=PostgresConnection())
        try:
            await session.insert(LessonNote).values(id=uuid4(), user_id=old_end_user_id, date=date(2026, 12, 3), body="stale note").execute()
            await session.commit()
        finally:
            await session.close()

    _run_db(seed_old_state())
    _run_db(reset_env.otp_store.store("test001@test.local", OtpChallenge.of("test001@test.local", "654321", OtpDeliveryMode.FIXED), 600))
    reset_env.remote_config_store.template = _default_server_template()

    # Run reset again: replaces identities, clears old OTP challenge, and publishes enabled Remote Config policy.
    rerun = runner.invoke(cli, ["reset-test-end-users"])
    assert rerun.exit_code == 0, rerun.output

    after = _run_db(_fetch_fixed_users_state())
    new_auth_id = after["test001@test.local"]["auth_user_id"]
    new_end_user_id = after["test001@test.local"]["end_user_id"]
    assert new_auth_id != old_auth_id
    assert new_end_user_id != old_end_user_id

    async def old_note_count() -> int:
        session = Session(echo=False, use_poll=False, postgres_connection=PostgresConnection())
        try:
            count = await session.select(sa.func.count()).select_from(LessonNote).where(LessonNote.user_id == old_end_user_id).fetchval()
            return int(count or 0)
        finally:
            await session.close()

    assert _run_db(old_note_count()) == 0

    # Expose the published Remote Config Server template to the real FirebaseOtpTestPolicy reader.
    monkeypatch.setattr(remote_config, "get_server_template", reset_env.remote_config_store.as_sdk_get_server_template)
    policy_reader = FirebaseOtpTestPolicy(credentials_dict=settings.FIREBASE_CREDENTIALS)
    mailer = StubOtpMailer()

    container = Container()
    container.wire(modules=["portal.routers.apis.v1.auth"])
    app = FastAPI()
    app.include_router(app_auth_router, prefix="/auth")
    app.dependency_overrides.update({dependency.dependency: lambda: None for dependency in WRITE_RATE_LIMITERS})

    @app.exception_handler(ApiBaseException)
    async def handle_api_exception(_request, exc: ApiBaseException):
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})

    async def verify_http_signin() -> None:
        session = Session(echo=False, use_poll=False, postgres_connection=PostgresConnection())
        try:
            user_repo = UserRepository(session)
            end_user_repo = EndUserRepository(session)
            prefs_repo = PreferencesRepository(session)
            bible_repo = BibleRepository(session)
            provisioning = EndUserProvisioningService(
                user_repository=user_repo,
                end_user_repository=end_user_repo,
                preferences_repository=prefs_repo,
                bible_repository=bible_repo,
                password_provider=StubPasswordProvider(),
            )
            login_service = MemberLoginService(
                user_repository=user_repo,
                preferences_repository=prefs_repo,
                jwt_provider=StubJwtProvider(),
                refresh_token_provider=StubRefreshTokenProvider(),
                member_refresh_app_binding_provider=StubMemberRefreshAppBindingProvider(),
                member_web_app_registry=StubMemberWebAppRegistry(),
            )
            passcode_service = OtpTestPasscodeService(otp_test_policy=policy_reader, otp_token_store=reset_env.otp_store)
            auth_service = AppAuthService(
                provisioning_service=provisioning,
                user_repository=user_repo,
                end_user_repository=end_user_repo,
                otp_token_store=reset_env.otp_store,
                otp_mailer=mailer,
                member_login_service=login_service,
                otp_test_passcode_service=passcode_service,
            )
            container.app_auth_service.override(auth_service)

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                # 1. Pre-reset challenge was cleared: verifying without a fresh request must fail.
                stale_verify = await client.post("/auth/otp/verify", json={"email": "test001@test.local", "code": "654321"})
                assert stale_verify.status_code == 401

                # 2. Fresh OTP request observes the published Remote Config policy and selects fixed delivery mode.
                otp_request = await client.post("/auth/otp", json={"email": "test001@test.local"})
                assert otp_request.status_code == 200
                assert otp_request.json()["deliveryMode"] == "fixed"
                assert mailer.sent == []

                # 3. Verifying the fresh fixed challenge signs into the recreated End user (new ID, not old ID).
                otp_verify = await client.post("/auth/otp/verify", json={"email": "test001@test.local", "code": "654321"})
                assert otp_verify.status_code == 200
                payload = otp_verify.json()
                assert payload["member"]["email"] == "test001@test.local"
                assert payload["member"]["id"] == str(new_end_user_id)
                assert payload["member"]["id"] != str(old_end_user_id)
                assert payload["token"]["accessToken"] == "access-token"

                # 4. Single-use consumption rejects replay of the same fixed challenge.
                replay = await client.post("/auth/otp/verify", json={"email": "test001@test.local", "code": "654321"})
                assert replay.status_code == 401
        finally:
            await session.close()

    try:
        _run_db(verify_http_signin())
    finally:
        container.unwire()
