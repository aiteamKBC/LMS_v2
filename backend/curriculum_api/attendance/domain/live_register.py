"""Which saved series belong in a module's monthly attendance view."""


class AmbiguousModuleSessions(Exception):
    """A module view cannot choose between multiple eligible saved series."""


def select_month_sessions(sessions, module_catalogue_id):
    if module_catalogue_id:
        # Module views follow the weekly series; group views retain one-offs.
        recurring = [session for session in sessions if (session["repeat_pattern"] or "none") != "none"]
        sessions = recurring or sessions
    if module_catalogue_id and len(sessions) != 1:
        raise AmbiguousModuleSessions("The selected module has more than one active live session.")
    return sessions
