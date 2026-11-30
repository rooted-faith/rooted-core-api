"""Localized push copy for Fellowship notifications (ROO-150).

Keyed by the locale tags the App registers its Device with (`en`, `zh-Hant`, `zh-Hans`); English covers
any other or unknown locale. Copy never quotes user-written text: no names, titles, bodies, or care
details. Only the Fellowship's name appears, as the title, and care copy leaves even that out.
"""

from portal.domain.fellowship.notifications import FellowshipNotificationEvent, NotificationType
from portal.domain.push.entities import LocalizedNotificationCopy, NotificationCopy

DEFAULT_LOCALE = "en"

# (type, approved) -> locale -> body. `approved` matters only for the application outcome.
_BODIES: dict[tuple[NotificationType, bool | None], dict[str, str]] = {
    (NotificationType.APPLICATION_SUBMITTED, None): {"en": "Someone has applied to join.", "zh-Hant": "有新的加入申請。", "zh-Hans": "有新的加入申请。"},
    (NotificationType.APPLICATION_DECIDED, True): {
        "en": "Your application to join was approved.",
        "zh-Hant": "你的加入申請已通過。",
        "zh-Hans": "你的加入申请已通过。",
    },
    (NotificationType.APPLICATION_DECIDED, False): {
        "en": "Your application to join was not approved.",
        "zh-Hant": "你的加入申請未獲通過。",
        "zh-Hans": "你的加入申请未获通过。",
    },
    (NotificationType.MEMBER_GROUP_CHANGED, None): {"en": "Your Group has changed.", "zh-Hant": "你的小組已變更。", "zh-Hans": "你的小组已变更。"},
    (NotificationType.MEMBER_ROLE_CHANGED, None): {"en": "Your role has changed.", "zh-Hant": "你的角色已變更。", "zh-Hans": "你的角色已变更。"},
    (NotificationType.GROUP_AWAITING_LEADER, None): {
        "en": "A Group is waiting for a new Group Leader.",
        "zh-Hant": "有小組正在等待新的小組長。",
        "zh-Hans": "有小组正在等待新的小组长。",
    },
    (NotificationType.ANNOUNCEMENT_PUBLISHED, None): {"en": "There is a new Announcement.", "zh-Hant": "有一則新公告。", "zh-Hans": "有一则新公告。"},
    (NotificationType.GATHERING_PUBLISHED, None): {"en": "There is a new activity.", "zh-Hant": "有一個新活動。", "zh-Hans": "有一个新活动。"},
    (NotificationType.GATHERING_SCHEDULE_CHANGED, None): {
        "en": "A gathering's time or place has changed.",
        "zh-Hant": "聚會的時間或地點已變更。",
        "zh-Hans": "聚会的时间或地点已变更。",
    },
    (NotificationType.GATHERING_CANCELLED, None): {"en": "A gathering has been cancelled.", "zh-Hant": "有一次聚會已取消。", "zh-Hans": "有一次聚会已取消。"},
    (NotificationType.COMMENT_CREATED, None): {"en": "You have a new comment.", "zh-Hant": "你有一則新回應。", "zh-Hans": "你有一条新回应。"},
    (NotificationType.PRAYER_RECEIVED, None): {
        "en": "Someone prayed for your prayer request.",
        "zh-Hant": "有人為你的代禱事項禱告。",
        "zh-Hans": "有人为你的代祷事项祷告。",
    },
    (NotificationType.CARE_REQUESTED, None): {
        "en": "Someone has asked for care. Open the App to follow up.",
        "zh-Hant": "有人需要關懷，請開啟 App 查看。",
        "zh-Hans": "有人需要关怀，请打开 App 查看。",
    },
}

# Care copy shows no Fellowship name either: one fixed title per locale.
_CARE_TITLES = {"en": "Care request", "zh-Hant": "關懷請求", "zh-Hans": "关怀请求"}


def fellowship_notification_copy(event: FellowshipNotificationEvent, *, fellowship_name: str) -> LocalizedNotificationCopy:
    """The title and body for every supported locale; the default is English."""
    approved = event.approved if event.type == NotificationType.APPLICATION_DECIDED else None
    bodies = _BODIES[(event.type, approved)]
    generic = event.spec.generic_copy
    by_locale = {locale: NotificationCopy(title=_CARE_TITLES[locale] if generic else fellowship_name, body=body) for locale, body in bodies.items()}
    return LocalizedNotificationCopy(default=by_locale[DEFAULT_LOCALE], by_locale=by_locale)
