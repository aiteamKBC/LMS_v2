# Messaging: realtime delivery on AWS

For the AWS administrator. Nothing here has been deployed yet; try it on a
non-production account or stack first.

The template creates an AppSync Event API, a small Lambda that checks tokens, and
permission for the LMS server's role to publish. It bills per use; set a billing
alarm. Messages are stored only in the LMS database.

The LMS runs on ECS, so the server role is the **task role** of the API services
(`taskRoleArn`), not the execution role. If day and night services use different
task roles, give the other one the same permission.

From this folder, in the region the LMS runs in:

```
aws cloudformation package --template-file appsync.yaml --s3-bucket <bucket> --output-template-file <temporary file>
aws cloudformation deploy --template-file <temporary file> --stack-name lms-messaging \
  --capabilities CAPABILITY_IAM \
  --parameter-overrides RealtimeSecret=<secret> ServerRoleName=<LMS server role>
```

Then set on the LMS server, through its usual secret store and never in Git:

| Setting | Value |
|---|---|
| `MESSAGING_APPSYNC_HOST` | the stack's `AppSyncHost` output |
| `MESSAGING_REALTIME_SECRET` | the same random value given to the stack, at least 32 characters |

With either one missing, messages are still saved and simply not pushed. To turn
realtime delivery off, remove both settings and restart.

To change the secret, update the stack and the server together. Open connections
stop receiving until the client renews, within 10 minutes, or reconnects.
