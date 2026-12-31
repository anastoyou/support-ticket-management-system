from rest_framework.pagination import PageNumberPagination


class UnfilteredListPagination(PageNumberPagination):
    """
    Pages a list only when the request does not narrow it down.

    The screens always ask for one ticket (or one worker's dates) and expect a plain array, so
    those responses stay as they are. Without a filter the whole table would be sent, so that
    is returned as {count, next, previous, results} instead. ?page= / ?page_size= always page.

    The view says which query parameters count as a filter in `unpaged_filters`: each entry is
    a tuple of parameters that must all be present.
    """
    page_size = 100
    page_size_query_param = 'page_size'
    max_page_size = 500

    def paginate_queryset(self, queryset, request, view=None):
        params = request.query_params
        asks_for_page = params.get(self.page_query_param) or params.get(self.page_size_query_param)
        if not asks_for_page and any(
                all(params.get(name) for name in names)
                for names in getattr(view, 'unpaged_filters', ())):
            return None

        # Rows that sort equally could otherwise be repeated or skipped between pages.
        ordering = queryset.query.order_by or queryset.model._meta.ordering
        queryset = queryset.order_by(*ordering, 'pk')
        return super().paginate_queryset(queryset, request, view)
