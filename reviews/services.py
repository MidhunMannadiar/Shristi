
from django.db.models import Avg, Count, Q

from .models import Review


def get_product_rating_summary(product):
    result = Review.objects.filter(
        product=product,
        status='approved'
    ).aggregate(
        average_rating=Avg('rating'),
        total_reviews=Count('id')
    )

    return {
        'average_rating': result['average_rating'] or 0,
        'total_reviews': result['total_reviews'] or 0,
    }


def get_product_rating_summaries(products):
    return products.annotate(
        average_rating=Avg(
            'reviews__rating',
            filter=Q(reviews__status='approved')
        ),
        total_reviews=Count(
            'reviews',
            filter=Q(reviews__status='approved')
        )
    )
