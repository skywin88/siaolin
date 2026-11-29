from rest_framework.pagination import PageNumberPagination


class SafePageNumberPagination(PageNumberPagination):
    """Mandatory bounded pagination to prevent ?page_size=999999 OOM attacks."""

    page_size = 24
    page_size_query_param = 'page_size'
    max_page_size = 100
