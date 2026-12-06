
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction

from .models import Wallet, WalletTransaction


CENT = Decimal("0.01")


def _validate_amount(amount):
    try:
        amount = Decimal(str(amount)).quantize(CENT)
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError("Invalid wallet amount.")

    if not amount.is_finite() or amount <= 0:
        raise ValidationError("Amount must be greater than zero.")

    return amount


def _apply_wallet_transaction(
    wallet_id,
    amount,
    transaction_type,
    reference,
    description=""
):
    amount = _validate_amount(amount)

    if not reference or len(reference) > 100:
        raise ValidationError("A valid transaction reference is required.")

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

            if wallet.balance < amount:
                raise ValidationError(
                    "Insufficient wallet balance."
                )

            wallet.balance -= amount

        else:
            wallet.balance += amount

        wallet.save(update_fields=["balance", "updated_at"])

        wallet_transaction = WalletTransaction.objects.create(
            wallet=wallet,
            transaction_type=transaction_type,
            amount=amount,
            status=WalletTransaction.Status.SUCCESS,
            description=description,
            reference=reference
        )

        return wallet_transaction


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
    Credit a refund to a customer's wallet.
    """

    return _apply_wallet_transaction(
        wallet_id=wallet_id,
        amount=amount,
        transaction_type=WalletTransaction.TransactionType.REFUND,
        reference=reference,
        description=description
    )
