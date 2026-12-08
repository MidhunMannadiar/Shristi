
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction

from .models import (
    Wallet,
    WalletTransaction,
    WalletReservation,
)


CENT = Decimal("0.01")


def _validate_amount(amount):
    try:
        amount = Decimal(str(amount)).quantize(CENT)
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError("Invalid wallet amount.")

    if not amount.is_finite() or amount <= 0:
        raise ValidationError("Amount must be greater than zero.")

    return amount


def _get_reserved_amount(wallet):
    """
    Calculate the total amount reserved for pending orders.
    """

    reserved_amount = sum(
        WalletReservation.objects.filter(
            wallet=wallet,
            status=WalletReservation.Status.RESERVED
        ).values_list("amount", flat=True),
        Decimal("0.00")
    )

    return reserved_amount


def _apply_wallet_transaction(
    wallet_id,
    amount,
    transaction_type,
    reference,
    description=""
):
    amount = _validate_amount(amount)

    if not reference or len(reference) > 100:
        raise ValidationError(
            "A valid transaction reference is required."
        )

    with transaction.atomic():

        wallet = Wallet.objects.select_for_update().get(
            pk=wallet_id
        )

        # Prevent duplicate transactions.
        existing = WalletTransaction.objects.filter(
            reference=reference
        ).first()

        if existing:

            if (
                existing.wallet_id == wallet.id
                and existing.transaction_type == transaction_type
                and existing.amount == amount
                and existing.status == WalletTransaction.Status.SUCCESS
            ):
                return existing

            raise ValidationError(
                "This transaction reference has already been used."
            )

        if transaction_type == WalletTransaction.TransactionType.DEBIT:

            reserved_amount = _get_reserved_amount(wallet)

            available_balance = wallet.balance - reserved_amount

            if available_balance < amount:
                raise ValidationError(
                    "Insufficient available wallet balance."
                )

            wallet.balance -= amount

        else:
            wallet.balance += amount

        wallet.save(
            update_fields=["balance", "updated_at"]
        )

        return WalletTransaction.objects.create(
            wallet=wallet,
            transaction_type=transaction_type,
            amount=amount,
            status=WalletTransaction.Status.SUCCESS,
            description=description,
            reference=reference
        )


def credit_wallet(wallet_id, amount, reference, description=""):
    """
    Add money to a customer's wallet.
    """

    return _apply_wallet_transaction(
        wallet_id=wallet_id,
        amount=amount,
        transaction_type=WalletTransaction.TransactionType.CREDIT,
        reference=reference,
        description=description
    )


def debit_wallet(wallet_id, amount, reference, description=""):
    """
    Deduct money from a customer's wallet.
    """

    return _apply_wallet_transaction(
        wallet_id=wallet_id,
        amount=amount,
        transaction_type=WalletTransaction.TransactionType.DEBIT,
        reference=reference,
        description=description
    )


def refund_wallet(wallet_id, amount, reference, description=""):
    """
    Credit a refund to the customer's wallet.
    """

    return _apply_wallet_transaction(
        wallet_id=wallet_id,
        amount=amount,
        transaction_type=WalletTransaction.TransactionType.REFUND,
        reference=reference,
        description=description
    )


def reserve_wallet(wallet_id, order, amount):
    """
    Reserve wallet funds for an order without deducting the balance.
    """

    amount = _validate_amount(amount)

    with transaction.atomic():

        wallet = Wallet.objects.select_for_update().get(
            pk=wallet_id
        )

        existing = WalletReservation.objects.filter(
            order=order
        ).first()

        if existing:

            if (
                existing.wallet_id == wallet.id
                and existing.amount == amount
                and existing.status == WalletReservation.Status.RESERVED
            ):
                return existing

            raise ValidationError(
                "This order already has a wallet reservation."
            )

        reserved_amount = _get_reserved_amount(wallet)

        available_balance = wallet.balance - reserved_amount

        if available_balance < amount:
            raise ValidationError(
                "Insufficient available wallet balance."
            )

        return WalletReservation.objects.create(
            wallet=wallet,
            order=order,
            amount=amount,
            status=WalletReservation.Status.RESERVED
        )


def consume_wallet_reservation(order):
    """
    Deduct reserved wallet funds after successful payment verification.
    """

    with transaction.atomic():

        reservation = WalletReservation.objects.select_for_update().get(
            order=order
        )

        wallet = Wallet.objects.select_for_update().get(
            pk=reservation.wallet_id
        )

        if reservation.status == WalletReservation.Status.CONSUMED:
            return reservation

        if reservation.status != WalletReservation.Status.RESERVED:
            raise ValidationError(
                "This wallet reservation is no longer active."
            )

        reference = f"WALLET_ORDER_{order.pk}"

        existing = WalletTransaction.objects.filter(
            reference=reference
        ).first()

        if existing:
            raise ValidationError(
                "Wallet transaction already exists."
            )

        if wallet.balance < reservation.amount:
            raise ValidationError(
                "Insufficient wallet balance."
            )

        wallet.balance -= reservation.amount

        wallet.save(
            update_fields=["balance", "updated_at"]
        )

        WalletTransaction.objects.create(
            wallet=wallet,
            transaction_type=WalletTransaction.TransactionType.DEBIT,
            amount=reservation.amount,
            status=WalletTransaction.Status.SUCCESS,
            description=f"Wallet payment for order {order.order_id}",
            reference=reference
        )

        reservation.status = WalletReservation.Status.CONSUMED

        reservation.save(
            update_fields=["status", "updated_at"]
        )

        return reservation


def release_wallet_reservation(order):
    """
    Release reserved wallet funds without changing wallet balance.
    """

    with transaction.atomic():

        reservation = WalletReservation.objects.select_for_update().get(
            order=order
        )

        if reservation.status == WalletReservation.Status.RELEASED:
            return reservation

        if reservation.status == WalletReservation.Status.CONSUMED:
            raise ValidationError(
                "A consumed wallet reservation cannot be released."
            )

        reservation.status = WalletReservation.Status.RELEASED

        reservation.save(
            update_fields=["status", "updated_at"]
        )

        return reservation
