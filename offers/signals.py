from django.db.models.signals import post_save
from django.dispatch import receiver
from orders.models import Order
from .referrals import reward_referral_for_delivered_order, attach_referral_to_new_customer

try:
    from allauth.account.signals import user_signed_up
except ImportError:  # allauth is a project dependency, kept defensive for test environments
    user_signed_up = None


@receiver(post_save, sender=Order)
def reward_referral_when_order_delivered(sender, instance, **kwargs):
    if instance.status == Order.OrderStatus.DELIVERED and instance.payment_status == Order.PaymentStatus.PAID:
        reward_referral_for_delivered_order(instance)


if user_signed_up is not None:
    @receiver(user_signed_up)
    def attach_referral_after_allauth_signup(request, user, **kwargs):
        code = request.session.pop("shristi_referral_code", None)
        if code:
            attach_referral_to_new_customer(user, code)
