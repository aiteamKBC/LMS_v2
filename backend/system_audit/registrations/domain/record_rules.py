"""The row timestamps that decide create versus first recorded; no I/O.

Moved from system_audit/records.py unchanged.
"""

#: The model attributes that say when a row was made and last saved. Passed as
#: ``timestamps=`` rather than listed in ``columns``: they decide whether a save
#: is reported as a create or as "first recorded", and must not show up as a
#: changed field on every edit. Named only for models that genuinely store both
#: -- a record type without the pair stays "first recorded" on its first sight.
ROW_TIMESTAMPS = ('created_at', 'updated_at')
