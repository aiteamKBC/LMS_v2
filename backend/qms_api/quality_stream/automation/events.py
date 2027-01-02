"""Optional scheduled wake-up for a parked coach coordinator.

The function role and scope come from an approved task definition, never an
event payload. Package the ordinary Django backend without model dependencies.
"""
import os
import re


def handler(event, context):
    if os.getenv('QUALITY_HUB_AWS_ENABLED')!='true' or os.getenv('QUALITY_HUB_AWS_EXTERNAL_TICKS')!='true':
        return {'state':'disabled'}
    role = os.getenv('QUALITY_HUB_AWS_ROLE')
    region = os.getenv('QUALITY_HUB_AWS_REGION','')
    account = os.getenv('QUALITY_HUB_AWS_ACCOUNT','')
    name = os.getenv('AWS_LAMBDA_FUNCTION_NAME','')
    if (event!={'job':'quality-hub-v1'} or role not in ('dispatcher','receipts') or
        not re.fullmatch('[0-9]{12}',account) or not re.fullmatch('[a-z]{2}-[a-z]+-[0-9]',region) or
        os.getenv('AWS_REGION')!=region or not os.getenv('AWS_LAMBDA_RUNTIME_API') or
        not re.fullmatch('[A-Za-z0-9_-]+',name) or not re.fullmatch(
            re.escape(f'arn:aws:lambda:{region}:{account}:function:{name}')+r'(?::[A-Za-z0-9_-]+)?',
            getattr(context,'invoked_function_arn',''))):
        raise RuntimeError('invalid_control_event')
    if role=='dispatcher' and any(os.getenv('QUALITY_HUB_BUNNY_'+key) for key in (
            'API_KEY','EMBED_TOKEN_KEY','RECEIPTS_READ_KEY')):
        raise RuntimeError('separate_dispatch_credentials')
    if context.get_remaining_time_in_millis()<60000:
        raise RuntimeError('short_control_window')
    try:
        import django
        from django.db import connections
        os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
        django.setup()
        try:
            if role=='dispatcher':
                from .server import tick
                return tick()
            from .receipts import drain
            return drain()
        finally:
            connections.close_all()
    except Exception:
        # Avoid leaking provider payloads or infrastructure URLs to CloudWatch.
        raise RuntimeError('quality_control_deferred') from None
