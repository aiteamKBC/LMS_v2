"""Expose an attested read-only connection identity to scoped reader policies.

The audit gateway keeps network access blocked. No credentials or connection
configuration are installed; only HOST/NAME metadata used by Dev-only policies.
"""
def install(db, environment):
    from django.conf import settings
    from django.db import connections
    expected={'development':'br-raspy-sky-abvs8lq9','production':'br-lucky-resonance-abhjt0li'}[environment]
    identity=db.execute("SELECT current_database() db,current_setting('neon.branch_id') branch,current_setting('transaction_read_only') ro").fetchone()
    if identity!={'db':'neondb','branch':expected,'ro':'on'}:
        raise RuntimeError('Read-only policy metadata requires the attested database identity')
    for alias in ('default','enrolment'):
        values={'HOST':db.info.host,'NAME':db.info.dbname}
        settings.DATABASES[alias].update(values)
        connections[alias].settings_dict.update(values)
    return dict(branch=expected,database='neondb',read_only=True)
