from django.db import transaction
from django.utils import timezone
from .models import Referral, ReferralProgram, ReferralCode
from wallet.models import ReferralRewardNotification


def attach_referral_to_new_customer(user, code):
    if not code:
        return None
    code_obj = ReferralCode.objects.select_related("user").filter(code__iexact=code).first()
    if not code_obj or code_obj.user_id == user.pk:
        return None
    return create_referral_relationship(code_obj.user, user)


def create_referral_relationship(referrer, referred_user):
    if not referrer or not referred_user or referrer.pk == referred_user.pk:
        return None
    if Referral.objects.filter(referred_user=referred_user).exists():
        return None
    program = ReferralProgram.current()
    if not program.is_active:
        return None
    code = Referral.generate_code()
    while Referral.objects.filter(referral_code=code).exists():
        code = Referral.generate_code()
    return Referral.objects.create(
        referrer=referrer,
        referred_user=referred_user,
        referral_code=code,
        referrer_reward=program.referrer_reward,
        referee_reward=program.referee_reward,
    )


@transaction.atomic
def reward_referral_for_delivered_order(order):
    if order.status != "delivered" or order.payment_status != "paid":
        return False
    referral = Referral.objects.select_for_update().filter(
        referred_user=order.user,
        status=Referral.Status.PENDING,
    ).first()
    if not referral:
        return False
    program = ReferralProgram.current()
    qualifying_total = max(order.product_total - order.coupon_discount, 0)
    if not program.is_active or qualifying_total < program.minimum_order_amount:
        return False
    # By default, a coupon-discounted order does not also qualify for
    # referral rewards. Admins can explicitly enable this combination.
    if order.coupon_id and not program.allow_coupon_stacking:
        return False
    from wallet.models import Wallet
    from wallet.services import credit_wallet
    for user, amount, suffix, description, reward_type in (
        (
            referral.referrer,
            referral.referrer_reward,
            "REFERRER",
            "Referral reward",
            ReferralRewardNotification.RewardType.REFERRER,
        ),
        (
            referral.referred_user,
            referral.referee_reward,
            "REFERRED",
            "Welcome referral reward",
            ReferralRewardNotification.RewardType.REFERRED,
        ),
    ):

        if amount <= 0:
            continue

        wallet, _ = Wallet.objects.get_or_create(
            user=user
        )

        wallet_transaction = credit_wallet(
            wallet_id=wallet.pk,
            amount=amount,
            reference=f"REFERRAL_{referral.pk}_{suffix}",
            description=description,
        )

        # Create notification only after successful wallet credit.
        ReferralRewardNotification.objects.get_or_create(
            transaction_reference=wallet_transaction.reference,
            defaults={
                "user": user,
                "reward_type": reward_type,
                "amount": wallet_transaction.amount,
            }
        )
    referral.status = Referral.Status.REWARDED
    referral.qualifying_order = order
    referral.rewarded_at = timezone.now()
    referral.save(update_fields=["status", "qualifying_order", "rewarded_at"])
    return True
