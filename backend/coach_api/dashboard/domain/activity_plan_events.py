"""Compatibility middleware path; database triggers own plan invalidation.

Keeping this no-op avoids breaking settings during a rolling release. Neither
HTTP middleware nor Django signals duplicate the committed database events.
SQL imports and bulk writes use exactly the same contract as ordinary saves.
"""


class ActivityPlanInvalidationMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)
