"""Keep existing server wrappers compatible without starting foreign sync jobs.

England's GOV.UK refresh is owned by england_holidays.auto_sync_if_due.
"""


def start_scheduler():
    return False


class CountryCalendarWSGI:
    def __init__(self, application):
        self.application = application

    def __call__(self, environ, start_response):
        return self.application(environ, start_response)


class CountryCalendarASGI:
    def __init__(self, application):
        self.application = application

    async def __call__(self, scope, receive, send):
        return await self.application(scope, receive, send)
