from .models import OrderRequest


def admin_pending_order_requests(request):

    pending_count = 0

    # Run the count only on custom admin pages.
    resolver_match = getattr(
        request,
        "resolver_match",
        None
    )

    if (
        resolver_match
        and resolver_match.url_name
        and resolver_match.url_name.startswith("admin_")
    ):

        pending_count = OrderRequest.objects.filter(
            status=OrderRequest.RequestStatus.PENDING
        ).count()

    return {
        "admin_pending_order_requests_count": pending_count,
    }