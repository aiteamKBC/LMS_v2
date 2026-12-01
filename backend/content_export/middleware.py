"""Service requests cannot renew a browser/student session as a side effect."""


class ServiceRequestIsolation:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path_info.startswith("/login_api/content-export/v1/"):
            request.META.pop("HTTP_COOKIE", None)
            request.COOKIES = {}
        return self.get_response(request)
