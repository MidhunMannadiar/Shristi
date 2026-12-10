from .models import ReferralRewardNotification


def referral_reward_notification(request):

    if not request.user.is_authenticated:
        return {}

    notification = (
        ReferralRewardNotification.objects
        .filter(
            user=request.user,
            dismissed_at__isnull=True
        )
        .first()
    )

    return {
        "pending_referral_reward_notification": notification
    }