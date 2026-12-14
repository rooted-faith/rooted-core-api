"""Tests for push API response mappings."""

from datetime import datetime, timezone
from uuid import uuid4

from portal.application.push.mappers import device_to_api
from portal.domain.push.entities import Device


def test_device_to_api_maps_domain_device_to_registration_payload() -> None:
    device_id = uuid4()
    end_user_id = uuid4()
    last_used_at = datetime(2026, 3, 14, 12, 0, tzinfo=timezone.utc)
    device = Device(
        id=device_id,
        device_key="install-key-1",
        token="fcm-token",
        platform="ios",
        end_user_id=end_user_id,
        is_active=True,
        last_used_at=last_used_at,
        app_version="1.2.3",
        locale="en",
    )

    payload = device_to_api(device).model_dump(by_alias=True)

    assert payload == {
        "id": str(device_id),
        "deviceKey": "install-key-1",
        "platform": "ios",
        "endUserId": str(end_user_id),
        "isActive": True,
        "lastUsedAt": last_used_at,
        "appVersion": "1.2.3",
        "locale": "en",
    }
