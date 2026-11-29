
from .models import OrderRequest


def admin_pending_order_requests(request):

    pending_count = 0

    resolver_match = getattr(
        request,
        "resolver_match",
        None
    )

    # Check whether the current page belongs
    # to the custom admin panel.
    is_admin_page = (
        resolver_match
        and resolver_match.namespace in [
            "accounts",
            "products",
            "orders",
        ]
        and request.user.is_authenticated
        and getattr(request.user, "is_admin", False)
    )

    if is_admin_page:

        pending_count = OrderRequest.objects.filter(
            status=OrderRequest.RequestStatus.PENDING
        ).count()

    return {
        "admin_pending_order_requests_count": pending_count,
    }
