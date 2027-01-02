"""Run with python -m studio_community.check_postgres. Fixed isolated target only."""
import os
os.environ['DJANGO_SETTINGS_MODULE'] = 'studio_community.test_settings'
import django
django.setup()
import io
import logging
import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch
from django.db import connections, IntegrityError, transaction
from django.test import Client, RequestFactory
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image
from login.models import LoginAccount
from learner_api.models import LearnerProfile
from .fixture_models import PlacementGroup
from .fixtures import install, seed, verify_target
from . import views, identity
from .models import Community, Profile, Membership, Conversation, Message, ReadCursor, Report
from django.test.utils import CaptureQueriesContext
from django.db import connection
from django.conf import settings
from login.sessions import issue_session

# Expected CSRF rejection remains asserted, without PowerShell treating Django's
# diagnostic stderr as a failed process exit.
logging.getLogger('django.security.csrf').addHandler(logging.NullHandler())
logging.getLogger('django.security.csrf').propagate = False

install(); seed(); verify_target()
checks = []
factory = RequestFactory()

def check(name, condition):
    assert condition, name
    checks.append(name)

def call(account_id, fn, data=None, **kwargs):
    request = factory.get('/') if data is None else factory.post('/', json.dumps(data), content_type='application/json')
    request.login_account = LoginAccount.objects.get(pk=account_id) if account_id else None
    request._dont_enforce_csrf_checks = True
    return fn(request, **kwargs)

def decoded(response):
    return json.loads(response.content)

with connection.cursor() as cursor:
    cursor.execute("SELECT table_schema, table_name FROM information_schema.tables WHERE table_name LIKE 'studio_community_%' ORDER BY table_name")
    community_tables = cursor.fetchall()
check('All seven Community tables live only in Learner schema',len(community_tables)==7 and all(schema=='Learner' for schema, table in community_tables))

check('Unauthenticated request denied', call(None, views.bootstrap).status_code == 401)
check('GET does not create Community data', call(1, views.bootstrap).status_code == 200 and Community.objects.count() == 0 and Profile.objects.count() == 0)
check('CSRF required for writes', Client(enforce_csrf_checks=True).post('/learner_api/community/join/', {'displayName':'Imposter'}, content_type='application/json').status_code == 403)
for account_id in (1,2,3,4):
    check(f'Canonical learner {account_id} joins own group', call(account_id, views.join, {'displayName': f'Member {account_id}'}).status_code == 200)
check('Duplicate join idempotent', call(1, views.join, {'displayName':'Alex Morgan'}).status_code == 200 and Membership.objects.count() == 4)
check('Group injection rejected', call(1, views.join, {'displayName':'Alex', 'groupId':'group-two'}).status_code == 400)
group = Conversation.objects.get(kind='group', community__group_id='group-one')
outsider = Conversation.objects.get(kind='group', community__group_id='group-two')
check('Same names across canonical groups stay separate', Community.objects.count() == 2)
check('Cross-group history denied', call(3, views.messages, conversation_id=group.pk).status_code == 403)
check('Cross-group sending denied', call(3, views.messages, {'body':'Forbidden', 'clientId':str(uuid.uuid4())}, conversation_id=group.pk).status_code == 403)
check('Invalid text rejected', call(1, views.messages, {'body':' ', 'clientId':str(uuid.uuid4())}, conversation_id=group.pk).status_code == 400)
check('Invalid nonce type rejected without 500', call(1, views.messages, {'body':'Example', 'clientId':123}, conversation_id=group.pk).status_code == 400)
private = decoded(call(1, views.conversations, {'memberId':'2'}))
check('Both directions return same private conversation', decoded(call(2, views.conversations, {'memberId':'1'}))['id'] == private['id'])
check('Outsider cannot open private chat', call(1, views.conversations, {'memberId':'3'}).status_code == 403)
check('Third group member cannot read private chat', call(4, views.messages, conversation_id=private['id']).status_code == 403)
check('Private sender comes from session', call(1, views.messages, {'body':'Secret', 'clientId':str(uuid.uuid4()), 'senderId':'2'}, conversation_id=private['id']).status_code == 400)
secret = decoded(call(1, views.messages, {'body':'Private synthetic message', 'clientId':str(uuid.uuid4())}, conversation_id=private['id']))
check('Private body excluded from group', decoded(call(2, views.messages, conversation_id=group.pk))['messages'] == [])
check('Private unread counted', next(t for t in decoded(call(2, views.conversations))['conversations'] if t['id']==private['id'])['unread']==1)
check('Read cursor updates', call(2, views.read, {'messageId':secret['id']}, conversation_id=private['id']).status_code == 200 and next(t for t in decoded(call(2, views.conversations))['conversations'] if t['id']==private['id'])['unread']==0)
check('Foreign message cannot advance cursor', call(2, views.read, {'messageId':secret['id']}, conversation_id=group.pk).status_code == 400)
token, _, _ = issue_session(LoginAccount.objects.get(pk=2))
browser = Client(enforce_csrf_checks=True)
browser.cookies['kbc_session'] = token
session_data = decoded(browser.get('/learner_api/community/'))
check('Real server session accepted', session_data['profile']['id']=='2')
check('Valid CSRF session write accepted', browser.post('/learner_api/community/profile/', json.dumps({'displayName':'Sam Taylor'}),content_type='application/json',HTTP_X_CSRFTOKEN=session_data['csrfToken']).status_code==200)
check('Cross-origin write refused', browser.post('/learner_api/community/profile/',json.dumps({'displayName':'Forged'}),content_type='application/json',HTTP_X_CSRFTOKEN=session_data['csrfToken'],HTTP_ORIGIN='https://untrusted.example').status_code==403)

def concurrent(fn):
    barrier = Barrier(2)
    def run(i):
        try:
            barrier.wait(timeout=10)
            return fn(i)
        finally: connections.close_all()
    with ThreadPoolExecutor(max_workers=2) as pool: return list(pool.map(run, range(2)))

nonce = str(uuid.uuid4())
codes = concurrent(lambda i: call(1, views.messages, {'body':'Concurrent retry', 'clientId':nonce}, conversation_id=group.pk).status_code)
check('Concurrent retries store exactly one message', sorted(codes)==[200,201] and Message.objects.filter(client_id=nonce).count()==1)
check('Changed retry rejected', call(1, views.messages, {'body':'Changed', 'clientId':nonce}, conversation_id=group.pk).status_code==409)
ids = concurrent(lambda i: decoded(call(1 if i==0 else 4, views.conversations, {'memberId':'4' if i==0 else '1'}))['id'])
check('Concurrent private open creates one conversation', ids[0]==ids[1])
profile1 = Profile.objects.get(pk=1)
for i in range(44): Message.objects.create(conversation=group, sender=profile1, sender_name='Alex', body=f'History {i}', client_id=uuid.uuid4())
latest = decoded(call(2, views.messages, conversation_id=group.pk))
older_request = factory.get('/', {'before': latest['nextBefore']}); older_request.login_account=LoginAccount.objects.get(pk=2)
older = decoded(views.messages(older_request, group.pk))
check('Keyset history has no overlap or omissions', len(latest['messages'])==40 and len(older['messages'])==5 and len({m['id'] for m in latest['messages']+older['messages']})==45)
for i in range(65): Message.objects.create(conversation=group,sender=profile1,sender_name='Alex',body=f'Burst {i}',client_id=uuid.uuid4())
after_request=factory.get('/',{'after':'0'});after_request.login_account=LoginAccount.objects.get(pk=2)
burst=decoded(views.messages(after_request,group.pk))
after_request=factory.get('/',{'after':burst['nextAfter']});after_request.login_account=LoginAccount.objects.get(pk=2)
burst_tail=decoded(views.messages(after_request,group.pk))
check('Polling catches up bursts beyond a response window',len(burst['messages'])==100 and len(burst_tail['messages'])==10)
cursor_results=concurrent(lambda i:call(2,views.read,{'messageId':latest['messages'][-1 if i==0 else 0]['id']},conversation_id=group.pk).status_code)
check('Concurrent read cursors never move backwards',cursor_results==[200,200] and ReadCursor.objects.get(conversation=group,profile_id=2).message_id==int(latest['messages'][-1]['id']))
check('Spam limit enforced', call(1, views.messages, {'body':'Over limit', 'clientId':str(uuid.uuid4())}, conversation_id=group.pk).status_code==429)
profile4=Profile.objects.get(pk=4)
for i in range(29): Message.objects.create(conversation=group,sender=profile4,sender_name='Robin',body='Rate fixture',client_id=uuid.uuid4())
codes=concurrent(lambda i: call(4,views.messages,{'body':'Rate race','clientId':str(uuid.uuid4())},conversation_id=group.pk).status_code)
check('Concurrent rate limit cannot overshoot', sorted(codes)==[201,429])
check('Report is scoped to accessible conversation', call(4,views.report,{'reason':'Forbidden'},conversation_id=private['id'],message_id=secret['id']).status_code==403)
check('Member can report message', call(2,views.report,{'reason':'Please review this synthetic example'},conversation_id=private['id'],message_id=secret['id']).status_code==200 and Report.objects.count()==1)
Message.objects.filter(pk=secret['id']).update(hidden=True)
check('Moderated text not returned', decoded(call(2,views.messages,conversation_id=private['id']))['messages'][0]['body']=='')
public = json.dumps(decoded(call(1, views.members)))
check('Directory excludes contact details and other groups', 'email' not in public and 'phone' not in public and 'Member 3' not in public)
community = group.community
with CaptureQueriesContext(connection) as queries:
    identity.roster(community)
check('Roster uses four set queries instead of N+1 identity queries',len(queries)==4)
PlacementGroup.objects.create(group_id='group-neighbour',group_name='Green Group',programme_id='programme-one',cohort_id='cohort-one')
LearnerProfile.objects.filter(enrolment_id=4).update(group_id='group-neighbour')
check('Different groups within same cohort remain isolated',call(4,views.messages,conversation_id=group.pk).status_code==403)
LearnerProfile.objects.filter(enrolment_id=4).update(group_id='group-one')
LearnerProfile.objects.create(id=999,enrolment_id=4,full_name='Ambiguous fixture',email='ambiguous@example.test',lifecycle_status='active',programme_id='programme-one',cohort_id='cohort-one',group_id='group-one')
check('Ambiguous canonical profile fails closed',call(4,views.bootstrap).status_code==409 and not any(p.pk==4 for p in identity.roster(group.community)))
LearnerProfile.objects.filter(pk=999).update(lifecycle_status='withdrawn')
LearnerProfile.objects.filter(enrolment_id=4).update(group_id=None)
check('Missing group produces unavailable state',call(4,views.bootstrap).status_code==409)
LearnerProfile.objects.filter(enrolment_id=4).update(group_id='group-one')
LoginAccount.objects.filter(pk=4).update(role='staff')
check('Staff cannot use learner Community API',call(4,views.bootstrap).status_code==403)
LoginAccount.objects.filter(pk=4).update(role='learner')

photos={}
def storage(learner_id, content=None):
    if content is not None: photos[learner_id]=content
    return photos.get(learner_id)
image=io.BytesIO();Image.new('RGB',(20,20),'green').save(image,format='PNG')
with patch('learner_api.profile_photo.photo_bytes', side_effect=storage):
    request=factory.post('/',{'photo':SimpleUploadedFile('avatar.png',image.getvalue(),content_type='image/png')})
    request.login_account=LoginAccount.objects.get(pk=1);request._dont_enforce_csrf_checks=True
    check('Photo normalized and persisted through existing storage adapter',views.photo(request,1).status_code==200 and Image.open(io.BytesIO(photos[1])).size==(512,512))
    check('Eligible peer photo read allowed',call(2,views.photo,learner_id=1).status_code==200)
    check('Other group photo denied',call(3,views.photo,learner_id=1).status_code==403)
    request=factory.post('/',{'photo':SimpleUploadedFile('bad.svg',b'<script/>')});request.login_account=LoginAccount.objects.get(pk=1);request._dont_enforce_csrf_checks=True
    check('Invalid image rejected',views.photo(request,1).status_code==400)
    check('Peer photo overwrite denied',call(2,views.photo,{},learner_id=1).status_code==403)
with patch('learner_api.profile_photo.photo_bytes',side_effect=RuntimeError('Synthetic storage failure')):
    check('Storage failure remains explicit',call(1,views.photo,learner_id=1).status_code==503)
LearnerProfile.objects.filter(enrolment_id=2).update(group_id='group-two',cohort_id='cohort-two',programme_id='programme-two')
check('Placement change revokes previous group reads',call(2,views.messages,conversation_id=group.pk).status_code==403)
check('Placement change revokes both sides of old private chat',call(1,views.messages,conversation_id=private['id']).status_code==403)
check('Historical private message preserved',Message.objects.filter(pk=secret['id']).exists())
LearnerProfile.objects.filter(enrolment_id=2).update(group_id='group-one',cohort_id='cohort-one',programme_id='programme-one')
Membership.objects.filter(profile_id=2).update(revoked=True)
check('Revoked membership denied',call(2,views.messages,conversation_id=group.pk).status_code==403)
check('Revoked member cannot acknowledge messages',call(2,views.read,{'messageId':latest['messages'][-1]['id']},conversation_id=group.pk).status_code==403)
check('Revoked member cannot self-rejoin',call(2,views.join,{'displayName':'Sam'}).status_code==403)
Profile.objects.filter(pk=4).update(suspended=True)
check('Suspended member denied',call(4,views.bootstrap).status_code==403)
LoginAccount.objects.filter(pk=1).update(is_active=False)
check('Disabled account denied',call(1,views.bootstrap).status_code==403)
print(json.dumps({'status':'PASS','checks':checks,'count':len(checks),'database':'127.0.0.1:55483/'+settings.DATABASES['default']['NAME'],'externalCalls':0}))
