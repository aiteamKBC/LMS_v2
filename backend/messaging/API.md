# Messaging API for the Kent Learner app

For the Flutter developer. It covers what the app needs for group, coach and
classmate chat. The JSON responses were captured from the API running with
made-up people.

**Status, 30 December 2026:** the API works and is tested on a local machine. It
is not deployed, so there is no server to call yet. You can build the models,
screens and API client from this file now. The staging address and test accounts
will follow. Push notifications are not built yet (see the end).

**Added on 2 January 2027:** [`GET access/`](#get-access). Chat opens first to a few
test accounts, so ask it before showing chat to anybody. Also reactions
(`reactions`, `reactionsVersion` and the live `reaction` event) and `favourite`.

**Added on 30 December:** `GET members/`, `replyTo` on messages, read ticks
(`seenThrough` and the live `read` event), deleting a message (`deleted`), pictures (`images`),
voice messages (`voice`), documents (`file`), photos (`photo`, `senderPhoto`), muting (`muted`),
and search.

## Contents

1. [Rules for every request](#1-rules-for-every-request)
2. [Signing in](#2-signing-in)
3. [Endpoints at a glance](#3-endpoints-at-a-glance)
4. [Who am I, and who can I talk to](#4-who-am-i-and-who-can-i-talk-to)
5. [Conversations](#5-conversations)
6. [Messages](#6-messages)
7. [Report and block](#7-report-and-block)
8. [Instant delivery](#8-instant-delivery)
9. [Errors](#9-errors)
10. [Not available yet](#10-not-available-yet)

## 1. Rules for every request

- Every chat path starts with `/learner_api/messaging/`. Keep the final `/`.
- Send the session cookie: `Cookie: kbc_session=<value>`.
- On `POST` and `DELETE`, also send `X-Requested-With: XMLHttpRequest`.
- On `POST`, send JSON with `Content-Type: application/json`.
- Do not send an `Origin` header.
- Do not send fields that are not listed here. Unknown fields are refused with 400.
- Never send who the sender is. The server knows from the session.

**IDs**

| ID | JSON type |
|---|---|
| Account, person, group and conversation | string |
| Message and report | number |

A person's `id` in `directory/` is the value to send as `recipientId`. It is not
the same as `accountId`.

**Times** are ISO 8601 in UTC. Convert them to local time for display.

**Do not poll.** Do not reload conversations or messages on a timer. Load them
once, then use [instant delivery](#8-instant-delivery).

## 2. Signing in

If the app already signs in to the LMS and holds `kbc_session`, use that session
and skip this section.

`POST /login_api/login/` (with the `X-Requested-With` header)

```json
{"email": "learner1@example.test", "password": "...", "remember": true}
```

The response has the user, and the session arrives in a `Set-Cookie` header:

```
Set-Cookie: kbc_session=<value>; HttpOnly; Max-Age=1209600; Path=/; SameSite=Lax; Secure
```

```json
{
  "user": {
    "id": 2,
    "email": "learner1@example.test",
    "displayName": null,
    "role": "learner",
    "subjectType": "learner",
    "subjectId": 1,
    "hasPassword": true,
    "lastLoginAt": "2026-12-29T09:02:15.905146+00:00",
    "permissions": [
      "self.read",
      "documents.sign"
    ],
    "learnerType": "apprenticeship",
    "programme": null,
    "hasLegacyRecord": false
  }
}
```

- Keep the cookie in secure storage, such as Keychain or Keystore. Never log it.
- Later responses may send `Set-Cookie` again to extend the session. Store the new value and expiry.
- **A 200 does not always mean signed in.** A learner who has never set a password may get
  `{"passwordSetupRequired": true, "setPasswordPath": "..."}` and no cookie. Open that path on the LMS website.
- Failures: 401 wrong details, 423 account locked, 429 too many attempts.

`POST /login_api/logout/` ends the session. No body is needed. Close the live
connection and clear chat data from the phone when the user signs out.

## 3. Endpoints at a glance

| Method | Path after `/learner_api/messaging/` | Use |
|---|---|---|
| GET | `access/` | Whether chat is open to this person |
| GET | `session/` | The signed-in person |
| GET | `directory/` | Classmates, coach and groups |
| GET | `members/` | People in a group |
| POST, DELETE | `photo/` | Add or remove my photo |
| GET | `photos/{photoId}/` | The photo of a person or group |
| GET | `threads/` | All conversations |
| POST | `threads/` | Open a conversation |
| GET | `threads/{threadId}/messages/` | Read messages |
| POST | `threads/{threadId}/messages/` | Send a message |
| POST | `threads/{threadId}/read/` | Mark as read |
| POST | `threads/{threadId}/mute/` | Mute or unmute |
| POST | `threads/{threadId}/favourite/` | Add to or remove from favourites |
| POST | `threads/{threadId}/search/` | Search one conversation |
| GET | `messages/{messageId}/voice/` | One voice message |
| GET | `messages/{messageId}/file/` | One document |
| GET | `images/{imageId}/` | One picture |
| DELETE | `messages/{messageId}/` | Delete my own message |
| POST | `messages/{messageId}/reaction/` | React with an emoji |
| POST | `messages/{messageId}/report/` | Report a message |
| GET | `blocks/` | People I blocked |
| POST | `blocks/` | Block a classmate |
| DELETE | `blocks/{learnerId}/` | Unblock |
| GET | `realtime/` | Details for the live connection |

There are also `reports/` endpoints. They are for staff on the website, not the app.

## 4. Who am I, and who can I talk to

### `GET access/`

Call this first, once after signing in. Show chat only when `open` is `true`.

```json
{"open": true, "reviewer": false, "files": false}
```

It is `false` while chat is switched off, or open only to test accounts and this
is not one of them. Every other chat request then gives 503. Ignore `reviewer`,
which is for staff on the website. `files` says whether documents can be sent.

During such a trial, people who are not test accounts are left out of
`directory/`, `members/` and the member counts, and cannot be written to.

### `GET session/`

```json
{
  "accountId": "2",
  "role": "learner",
  "name": "Learner 1",
  "cohortId": "C1",
  "groupId": "G1",
  "groupName": "Group A"
}
```

`role` is `learner` or `coach`. `groupId` and `groupName` are `""` when the
learner has no group, and always `""` for a coach.

### `GET directory/`

```json
{
  "me": {
    "name": "Learner 1",
    "photo": null
  },
  "people": [
    {
      "id": "2",
      "name": "Learner 2",
      "photo": "0c1f4e5a-3b52-4f0e-8f43-5f4f0b1c9a77"
    }
  ],
  "coach": {
    "id": "900",
    "name": "Coach 900",
    "photo": null
  },
  "groups": [
    {
      "id": "G1",
      "name": "Group A",
      "memberCount": 3,
      "photo": null
    }
  ]
}
```

- `photo`: the id for `GET photos/{photoId}/`, or `null`: then show initials.
- `people`: active classmates in the same group. The learner is not in the list.
- `coach`: `null` when no coach is confirmed.
- `memberCount`: learners and coaches together, including this learner. Their names are in `members/`.

A learner with no group gets empty lists. This is not an error; coach chat still
works if they have a coach:

```json
{
  "me": {"name": "Learner 1", "photo": null},
  "people": [],
  "coach": null,
  "groups": []
}
```

Show group names from the API. Do not keep your own copy: a learner can move to
another group, and the server then changes what they can see.

### `GET members/`

The people in the learner's own group, coaches first. A coach must say which
group: `members/?groupId=G1`. Load it when the learner opens the list.

```json
{
  "members": [
    {"id": "900", "name": "Coach 900", "role": "coach", "isMe": false, "photo": null},
    {"id": "1", "name": "Learner 1", "role": "learner", "isMe": true, "photo": null},
    {"id": "2", "name": "Learner 2", "role": "learner", "isMe": false, "photo": null}
  ]
}
```

A group this person is not in, or having no group, gives 403.

### Photos

A learner can add a photo of themselves for chat. Tell them before they choose it that
their group and coach will see it. It is not the photo on their LMS profile, which stays private.

| Request | What it does |
|---|---|
| `POST photo/` | A form (`multipart/form-data`) with one file, `photo`. Returns `{"photo": "<id>"}` |
| `DELETE photo/` | Removes it. Returns `{"photo": null}` |
| `GET photos/{photoId}/` | The photo itself (`image/jpeg`, 512 x 512), with the session cookie |

- JPG, PNG or WebP, up to 5 MB and 20 megapixels. Make phone photos smaller first: 1024 pixels is enough.
  The server cuts it to a square and removes its hidden details, such as where it was taken.
- Every change gives a new id, so a photo can be kept on the phone by its id.
- 403 means that it was replaced or removed, or that they no longer share a group: show initials.
- `senderPhoto` on a message is that person's photo at the moment the message was loaded.
- Only the coach can change the group's photo (`members/photo/?groupId=G1`, on the website).
- There is no live event for a changed photo. It shows when `directory/` or the messages are loaded again.
- 429 means too many changes in an hour.

## 5. Conversations

There are three kinds:

| `kind` | Who is in it |
|---|---|
| `group` | Active learners in one group, and their coaches |
| `coach` | One learner and their coach |
| `peer` | Two active learners from the same group |

### `POST threads/`: open a conversation

| Conversation | Body |
|---|---|
| My group | `{"kind": "group"}` |
| My coach | `{"kind": "coach"}` |
| A classmate | `{"kind": "peer", "recipientId": "2"}` |

This creates the conversation the first time and returns the same one after
that, always with 200. It is safe to call again. Response for a classmate:

```json
{
  "id": "2ee8a800-d377-4313-80f5-13155119cb64",
  "kind": "peer",
  "name": "Learner 2",
  "unread": 0,
  "updatedAt": "2026-12-29T09:02:17.015410+00:00",
  "lastMessage": null,
  "seenThrough": 0,
  "muted": false,
  "favourite": false,
  "canSend": true,
  "recipientId": "2",
  "blockedByMe": false
}
```

### `GET threads/`: list conversations

Newest activity first. A conversation is listed only after somebody has opened
it with `POST threads/`, so also offer the group, coach and classmates from
`directory/`.

```json
{
  "threads": [
    {
      "id": "2ee8a800-d377-4313-80f5-13155119cb64",
      "kind": "peer",
      "name": "Learner 2",
      "unread": 1,
      "updatedAt": "2026-12-29T09:02:18.971216+00:00",
      "lastMessage": {
        "id": 3,
        "body": "Hi, can we study together?",
        "deleted": false,
        "imageCount": 0,
        "voice": null,
        "file": null,
        "sender": "Learner 2",
        "isMine": false,
        "createdAt": "2026-12-29T09:02:18.971216+00:00"
      },
      "seenThrough": 0,
      "muted": false,
      "favourite": false,
      "canSend": true,
      "recipientId": "2",
      "blockedByMe": false
    },
    {
      "id": "e8d3932f-659f-466a-a296-5948dc7b1146",
      "kind": "group",
      "name": "Group A",
      "unread": 1,
      "updatedAt": "2026-12-29T09:02:18.319572+00:00",
      "lastMessage": {
        "id": 2,
        "body": "Welcome to the group",
        "deleted": false,
        "imageCount": 0,
        "voice": null,
        "file": null,
        "sender": "Coach 900",
        "isMine": false,
        "createdAt": "2026-12-29T09:02:18.319572+00:00"
      },
      "seenThrough": 1,
      "muted": false,
      "favourite": false,
      "groupId": "G1",
      "canSend": true
    },
    {
      "id": "9a1230cb-899f-4dc0-b1f2-874c052d4156",
      "kind": "coach",
      "name": "Coach 900",
      "unread": 0,
      "updatedAt": "2026-12-29T09:02:16.915569+00:00",
      "lastMessage": null,
      "seenThrough": 0,
      "muted": false,
      "favourite": false,
      "canSend": true
    }
  ]
}
```

| Field | Notes |
|---|---|
| `name` | The group's name, or the other person's name |
| `unread` | Messages from other people that this person has not read |
| `lastMessage` | `null` when there are no messages. Its `id` lets you compare it with a live message |
| `seenThrough` | The last message that everyone else in the conversation has read, or 0. See [Read ticks](#read-ticks) |
| `muted` | This person muted the conversation. Show no alert for it, but still count it as unread |
| `favourite` | This person keeps the conversation as a favourite. Show it above the others. The server does not sort by it |
| `canSend` | `false` when either classmate has blocked the other. Hide the message box |
| `groupId` | Only in `group` |
| `recipientId`, `blockedByMe` | Only in `peer`. A coach also gets `recipientId`, the learner, in `coach` |

## 6. Messages

### `GET threads/{threadId}/messages/`

Returns up to 50 messages, oldest first.

```json
{
  "messages": [
    {
      "id": 1,
      "body": "Hello everyone",
      "deleted": false,
      "images": [],
      "voice": null,
      "file": null,
      "sender": "Learner 1",
      "senderRole": "learner",
      "senderPhoto": null,
      "reactions": [],
      "reactionsVersion": 0,
      "isMine": true,
      "createdAt": "2026-12-29T09:02:17.619801+00:00",
      "clientId": "48b59afd-b086-47f4-a548-2e5dceedcb95",
      "replyTo": null
    },
    {
      "id": 2,
      "body": "Welcome to the group",
      "deleted": false,
      "images": [],
      "voice": null,
      "file": null,
      "sender": "Coach 900",
      "senderRole": "coach",
      "senderPhoto": null,
      "reactions": [],
      "reactionsVersion": 0,
      "isMine": false,
      "createdAt": "2026-12-29T09:02:18.319572+00:00",
      "clientId": null,
      "replyTo": {
        "id": 1,
        "body": "Hello everyone",
        "deleted": false,
        "imageCount": 0,
        "voice": null,
        "file": null,
        "sender": "Learner 1",
        "isMine": true
      }
    }
  ],
  "before": null
}
```

To load older messages, pass the `before` number you received:
`?before=12`. When `before` is `null`, there is nothing older.

### `POST threads/{threadId}/messages/`

```json
{"body": "Hello everyone", "clientId": "0b8f7f0e-6f0f-4c4e-9d53-0b0c5b6f2a11"}
```

```json
{
  "id": 1,
  "body": "Hello everyone",
  "deleted": false,
  "images": [],
  "voice": null,
  "file": null,
  "sender": "Learner 1",
  "senderRole": "learner",
  "senderPhoto": null,
  "reactions": [],
  "reactionsVersion": 0,
  "isMine": true,
  "createdAt": "2026-12-29T09:02:17.619801+00:00",
  "clientId": "48b59afd-b086-47f4-a548-2e5dceedcb95",
  "replyTo": null
}
```

- `body`: up to 4000 characters. Spaces at the start and end are removed. An empty message is refused.
- `clientId`: a new UUID for each message. **Save it with the pending message and reuse it on every retry.**
  The first save returns 201. A retry of a saved message returns 200 with the same message, so nothing is sent twice.
- `clientId` is returned on the person's own messages, here, in the message list and live. It is `null` on everyone else's.
- `replyTo`: optional. The `id` of the message this one answers. It must be in the same conversation, otherwise the answer is 400.
  Leave it out, or send `null`, for an ordinary message. Keep it the same on every retry.
- The limit is 30 messages a minute for each person.

In a response, `replyTo` is `null` or the start of the answered message (up to 200
characters), its sender and whether this person wrote it. Show it above the text.
You do not need to have the original message loaded.

If the network fails, show the message as not sent and retry with the same
`clientId`, text and `replyTo`. Reusing a `clientId` with a different text or `replyTo` returns 409.

### Sending pictures

Use the same `POST threads/{threadId}/messages/`, but as a form
(`multipart/form-data`) instead of JSON:

| Form field | Value |
|---|---|
| `images` | The file. Repeat the field for each picture, up to 5 |
| `clientId` | As above. A retry must send the same pictures |
| `body` | Optional when there are pictures |
| `replyTo` | Optional. Leave it out when it is not a reply |

- JPG, PNG or WebP, up to 10 MB each. Convert HEIC from an iPhone to JPG first.
- The server saves each picture again as a JPG of up to 2048 pixels. Resizing to
  that before sending makes sending faster and loses nothing.
- The location and other details stored in the photo are removed.
- 400 means a picture was refused; `error` says why and can be shown. 503 means that
  pictures cannot be saved at the moment; let the user retry.

In a message, `images` lists its pictures in order, and `body` may be empty:

```json
{
  "images": [
    {"id": "5b0c7a52-6f0e-4d0e-9a44-0c1f7a3a6f11", "width": 2048, "height": 1536}
  ]
}
```

`lastMessage` and `replyTo` have only `imageCount`. If `body` is empty, show
something like "Photo".

### `GET images/{imageId}/`

Returns the picture itself (`image/jpeg`), with the session cookie like every
other request. Add `?size=small` for a copy of up to 640 pixels: use it in the
conversation, and load the large one only when the user opens it.

A picture never changes, so keep it on the phone instead of loading it again.
Remove it when its message is deleted and when the user signs out. 403 means that
the message was deleted or the person is no longer in the conversation.

### Sending a voice message

Use the same `POST threads/{threadId}/messages/` as a form (`multipart/form-data`):

| Form field | Value |
|---|---|
| `voice` | The recording, one file |
| `clientId` | As above. A retry must send the same file |
| `replyTo` | Optional. Leave it out when it is not a reply |

- Up to 5 minutes and 10 MB. Stop recording at 5 minutes.
- Send AAC (`.m4a`) or Opus (`.webm`, `.ogg`). The server converts every recording
  to the same AAC `.m4a`, so each phone and browser can play it. WAV and MP3 are refused.
- A voice message has no text or pictures. Sending `body` or `images` with it returns 400.
- 400 means the recording was refused; `error` says why and can be shown. 503 means that it
  cannot be saved at the moment; let the user retry.

In messages, `lastMessage` and `replyTo`, `voice` is `null` or the length:

```json
{"voice": {"seconds": 12}}
```

`body` is then empty, so show something like "Voice message (0:12)".

### `GET messages/{messageId}/voice/`

Returns the recording (`audio/mp4`), with the session cookie like every other
request. Download the whole file and then play it: the server does not send
parts of a file, which the iPhone player needs when it streams from an address.
It never changes, so keep it on the phone, and remove it as for pictures.
403 means the same as for a picture.

### Sending a document

Only when `GET access/` answers `"files": true`. Otherwise hide the button: sending returns 503.
It is off on the real site until uploaded files are scanned for viruses.

Use the same `POST threads/{threadId}/messages/` as a form (`multipart/form-data`):

| Form field | Value |
|---|---|
| `file` | The document, one file, with its name |
| `clientId` | As above. A retry must send the same file |
| `body` | Optional text shown with it |
| `replyTo` | Optional. Leave it out when it is not a reply |

- PDF, Word (`.docx`), Excel (`.xlsx`) or PowerPoint (`.pptx`), up to 20 MB. Older formats
  (`.doc`, `.xls`, `.ppt`) and files with macros are refused.
- `images` or `voice` in the same message returns 400.
- 400 means the file was refused; `error` says why and can be shown. 503 means that it
  cannot be saved at the moment; let the user retry.

In messages, `lastMessage` and `replyTo`, `file` is `null` or the name and the size in bytes:

```json
{"file": {"name": "Training plan.pdf", "size": 482133}}
```

If `body` is empty, show the file name. Searching also finds documents by name.

### `GET messages/{messageId}/file/`

Returns the document as a download, with the session cookie like every other
request. Save it and let the phone open it in its own viewer, not inside the app.
Remove it as for pictures. 403 means the same as for a picture.

### `POST threads/{threadId}/search/`

```json
{"text": "deadline"}
```

Finds messages containing the text, 2 to 100 characters, in any letter case.
Returns up to 50, newest first, in the same form as `lastMessage`, with `before`.
For older results send the same text with `"before": <that number>`. Deleted
messages are not found. Wait until the user stops typing before searching.

To show a result that is not loaded yet, call
`GET threads/{threadId}/messages/?before={oldest loaded id}&through={result id}`.
It returns one longer page, up to 500 messages, reaching back to that message.
If it is still not there, repeat with the new `before`.

### `POST threads/{threadId}/mute/`

Send `{"muted": true}` or `{"muted": false}`. Returns the same. It is only for this
person, and applies on the website and in the app.

### `POST threads/{threadId}/favourite/`

Send `{"favourite": true}` or `{"favourite": false}`. Returns the same. Only for
this person, like muting.

### `POST messages/{messageId}/reaction/`

Send `{"emoji": "👍"}`. The choices are 👍 ❤️ 😂 😮 😢 🙏, and anything else gives 400.
Each person has one reaction to a message, so another replaces it. Send
`{"emoji": null}` to take it back. Returns all the reactions to the message:

```json
{
  "reactions": [
    {"emoji": "👍", "count": 2, "mine": true, "names": ["Learner 2"]},
    {"emoji": "❤️", "count": 1, "mine": false, "names": ["Coach 900"]}
  ],
  "reactionsVersion": 3
}
```

`names` leaves out the signed-in person, whose own reaction is `mine`. Messages
have the same two fields. Keep the reactions with the higher `reactionsVersion`.

It gives 409 for a deleted message, 403 where the person cannot send (taking one
back is still allowed), and 429 after 60 changes in a minute. A reaction does not
count as unread and does not change `lastMessage`.

### `DELETE messages/{messageId}/`

Deletes the person's own message for everyone. Allowed for one hour after
sending. Ask the user to confirm first, and say that the college keeps a copy.

Returns 200 with the message in its new form: `"deleted": true`, `"body": ""`, `"images": []`, `"voice": null`, `"file": null`, `"replyTo": null`.
Deleting it again returns the same.

A deleted message stays in its place in the list. Wherever `deleted` is `true`
(messages, `lastMessage` and `replyTo`), show "This message was deleted" instead
of the text, without ticks or a reply button. Other people can still report it:
staff see the original text, but the person reporting does not get it back.

### `POST threads/{threadId}/read/`

Call it when the user has seen the newest message in an open conversation.

```json
{"messageId": 2}
```

```json
{
  "readThrough": 2
}
```

Everything up to that message is marked as read. An older `messageId` never makes
messages unread again. Call it once for the newest message, not for each one.

### Read ticks

For the person's own messages, compare the message `id` with the conversation's `seenThrough`:

| Condition | Show |
|---|---|
| Not saved yet | A clock |
| `id` is greater than `seenThrough` | One tick: sent |
| `id` is `seenThrough` or lower | Two ticks: read |

In a group, "read" means that **everyone** now in the group has read it. A new
member who has not opened the group yet brings its ticks back to one until they
do. The API does not say who has read a message.

## 7. Report and block

### `POST messages/{messageId}/report/`

```json
{"reason": "inappropriate", "note": "Please check this"}
```

```json
{
  "id": 1,
  "createdAt": "2026-12-29T09:02:19.503809+00:00"
}
```

- `reason`: `bullying`, `inappropriate`, `spam`, `safety` or `other`.
- `note`: optional, up to 500 characters.
- The first report returns 201. Reporting the same message again returns 200 and keeps the first report.
- A person cannot report their own message (400). Hide the option when `isMine` is `true`.

### `POST blocks/`

```json
{"recipientId": "2"}
```

```json
{
  "id": "2",
  "blocked": true
}
```

Only learners can block, and only a classmate in the same group. Neither person
can then send in their private chat. Old messages stay visible. Group and coach
chats do not change. Blocking again returns 200.

If `blockedByMe` is `true`, offer Unblock. If `canSend` is `false` and
`blockedByMe` is `false`, say only that messages cannot be sent. Do not say that
the other person blocked them.

### `GET blocks/`

```json
{
  "blocks": [
    {
      "id": "2",
      "name": "Learner 2",
      "createdAt": "2026-12-29T09:02:19.765371+00:00"
    }
  ]
}
```

### `DELETE blocks/{learnerId}/`

Use the `id` from `blocks/`. It works even if one of them has changed group.

```json
{
  "id": "2",
  "blocked": false
}
```

## 8. Instant delivery

New messages arrive over a WebSocket on AWS AppSync Events. The live connection
only receives; sending always uses `POST`.

The API is the record. If a live message is missed, it is still in the API.

### Step 1: `GET realtime/`

```json
{
  "enabled": true,
  "url": "wss://example123.appsync-realtime-api.eu-west-2.amazonaws.com/event/realtime",
  "host": "example123.appsync-api.eu-west-2.amazonaws.com",
  "channel": "/messaging/<40 characters>",
  "token": "<token>",
  "expiresAt": 1798535836,
  "renewAfterSeconds": 600
}
```

If the answer is `{"enabled": false}`, do not connect. Chat still works; load
messages when a screen opens or the user pulls to refresh. **This is the answer
until AWS is set up**, so build this case first.

The channel belongs to this sign-in and the token lasts 15 minutes. Do not save
or log either one.

### Step 2: connect

Open `url` with two WebSocket subprotocols:

1. `aws-appsync-event-ws`
2. `header-` followed by this JSON in base64url, without `=` at the end:
   `{"host": "<host>", "Authorization": "<token>"}`

Then exchange these messages:

| Direction | Message |
|---|---|
| App sends | `{"type": "connection_init"}` |
| App receives | `{"type": "connection_ack", ...}` |
| App sends | `{"type": "subscribe", "id": "messages", "channel": "<channel>", "authorization": {"host": "<host>", "Authorization": "<token>"}}` |
| App receives | `{"type": "subscribe_success", "id": "messages"}` |
| App receives | `{"type": "ka"}` about once a minute. Ignore it |
| App receives | `{"type": "data", "id": "messages", "event": [...]}` for each new message, read tick or deletion |

A `type` ending in `error` means it failed. Close and reconnect as in step 4.

### Step 3: load, then listen

After **every** `subscribe_success`, including reconnects, load `threads/` and
the open conversation once. This picks up anything sent while disconnected.

`event` is a list of JSON **strings**, so decode each item again. One decoded item:

```json
{
  "type": "message",
  "threadId": "e8d3932f-659f-466a-a296-5948dc7b1146",
  "previousId": 1,
  "message": {
    "id": 2,
    "body": "Welcome to the group",
    "deleted": false,
    "images": [],
    "voice": null,
    "file": null,
    "sender": "Coach 900",
    "senderRole": "coach",
    "senderPhoto": null,
    "reactions": [],
    "reactionsVersion": 0,
    "isMine": false,
    "createdAt": "2026-12-29T09:02:18.319572+00:00",
    "clientId": null,
    "replyTo": {
      "id": 1,
      "body": "Hello everyone",
      "deleted": false,
      "imageCount": 0,
      "voice": null,
      "file": null,
      "sender": "Learner 1",
      "isMine": true
    }
  }
}
```

For each one:

1. If you already hold `message.id`, ignore it. The same message can arrive twice.
2. If you do not know `threadId`, reload `threads/`.
3. If `previousId` is not the last message you hold in that conversation, reload its messages.
4. Otherwise add it, keep messages sorted by `id`, and update `lastMessage` and `unread`.

**Your own messages arrive here too**, sometimes before the `POST` response. If
`clientId` matches a message still waiting on the screen, replace the waiting one.
Otherwise the user sees the message twice.

**Read ticks** arrive the same way, with a different `type`. They go only to the
people whose own messages have just been read:

```json
{
  "type": "read",
  "threadId": "e8d3932f-659f-466a-a296-5948dc7b1146",
  "seenThrough": 2
}
```

Keep the larger of this and the `seenThrough` you hold.

**Deleted messages** arrive for everyone in the conversation:

```json
{
  "type": "deleted",
  "threadId": "e8d3932f-659f-466a-a296-5948dc7b1146",
  "messageId": 2
}
```

Set `deleted` on that message, on `lastMessage` if it is the same one, and on any
`replyTo` that quotes it. Remove the text and pictures from the phone's storage too.

**Reactions** arrive for everyone in the conversation, after each change:

```json
{
  "type": "reaction",
  "threadId": "e8d3932f-659f-466a-a296-5948dc7b1146",
  "messageId": 2,
  "reactions": [{"emoji": "👍", "count": 1, "mine": false, "names": ["Learner 2"]}],
  "reactionsVersion": 1
}
```

Replace the reactions of that message, unless the `reactionsVersion` you hold is
the same or higher.

Ignore any `type` you do not know, because more may be added.

Nothing else arrives live. A block, a read on another phone or a change of
group does not. You see those the next time you load `threads/`.

### Step 4: keep it healthy

| When | Do |
|---|---|
| Every `renewAfterSeconds` (10 minutes) | Call `realtime/` again and keep the connection open. **Without this, messages stop arriving after about 20 minutes** |
| The renewal returns a different `channel` | Reconnect with the new details |
| The connection closes or fails | Call `realtime/` for a new token, then reconnect after about 1, 2, 4, 8... seconds, up to 30. Add some randomness |
| No message of any type for 5 minutes | Treat the connection as lost and reconnect |
| 401 or 403 from `realtime/` | Stop. Do not retry until the user signs in again |
| The app goes to the background | Close the connection |
| The app returns | Start again from step 1 |
| The user signs out | Close the connection |

Use one connection for the whole app, not one for each conversation.

### Flutter example

This shows steps 1 to 3 with the `web_socket_channel` package. It has not been
run: there is no Flutter setup on the machine where this was written. It does not
include renewal or reconnecting, which step 4 describes.

```dart
import 'dart:convert';
import 'package:web_socket_channel/io.dart';

/// [details] is the decoded response of GET realtime/, with enabled == true.
IOWebSocketChannel listen(
  Map<String, dynamic> details, {
  required void Function() onReady,
  required void Function(Map<String, dynamic>) onMessage,
  required void Function(Map<String, dynamic>) onRead,
  required void Function(Map<String, dynamic>) onDeleted,
  required void Function(Map<String, dynamic>) onReaction,
  required void Function() onLost,
}) {
  final authorization = {
    'host': details['host'],
    'Authorization': details['token'],
  };
  final header = base64Url
      .encode(utf8.encode(jsonEncode(authorization)))
      .replaceAll('=', '');

  final socket = IOWebSocketChannel.connect(
    Uri.parse(details['url'] as String),
    protocols: ['aws-appsync-event-ws', 'header-$header'],
  );

  socket.stream.listen((raw) {
    final frame = jsonDecode(raw as String) as Map<String, dynamic>;
    final type = frame['type'] as String;
    if (type == 'connection_ack') {
      socket.sink.add(jsonEncode({
        'type': 'subscribe',
        'id': 'messages',
        'channel': details['channel'],
        'authorization': authorization,
      }));
    } else if (type == 'subscribe_success') {
      onReady(); // load threads/ and the open conversation
    } else if (type == 'data') {
      for (final item in frame['event'] as List) {
        final event = jsonDecode(item as String) as Map<String, dynamic>;
        if (event['type'] == 'message') onMessage(event);
        if (event['type'] == 'read') onRead(event);
        if (event['type'] == 'deleted') onDeleted(event);
        if (event['type'] == 'reaction') onReaction(event);
      }
    } else if (type.endsWith('error')) {
      socket.sink.close(); // onDone runs next
    }
  }, onDone: onLost, onError: (_) {}); // onDone also runs after an error

  socket.sink.add(jsonEncode({'type': 'connection_init'}));
  return socket;
}
```

`onLost` also runs when the app closes the connection itself. Reconnect only if
the app still wants to be connected.

The website's version, with renewal and reconnecting, is
[messagingRealtime.ts](../../frontend/src/api/messagingRealtime.ts).

## 9. Errors

Errors look like this:

```json
{
  "error": "This conversation is not available."
}
```

Decide by the status code, not by the text, which may change.

| Status | Meaning | What the app should do |
|---|---|---|
| 400 | Invalid request: a wrong or unknown field, an empty message, or text that is too long | Fix the request. Do not retry |
| 401 | Not signed in, or the session ended | Go to sign-in |
| 403 | Not allowed, or no longer a member. A wrong ID also gives 403 | Reload `threads/`. If the conversation is gone, close it. If it is there with `canSend: false`, it is blocked |
| 403 on `session/` | This account cannot use chat, for example a learner who is not active | Hide chat |
| 409 on `POST threads/` | The learner's coach is not confirmed yet | Show that coach chat is not available yet |
| 409 on sending | This `clientId` was used for a different text, `replyTo` or pictures | Use a new `clientId` for a new message |
| 409 on `DELETE messages/` | More than an hour has passed | Say that it is too late to delete |
| 429 | More than 30 messages in a minute | Keep the message and let the user retry after a minute |
| 503 | Chat is switched off, or there is a temporary problem | Show "not available now" and a retry button |

A 403 on every `POST` and `DELETE` usually means `X-Requested-With` is missing.

A conversation can disappear while the app is open, for example when a learner
moves group or gets a new coach. Treat this as normal, not as an error screen.

## 10. Not available yet

- **Push notifications.** They are a later step and this file will be updated then.
  To set them up we need from you: the Android package name, the iOS bundle ID and the Firebase project.
- **Staging address and test accounts.** Passwords will be sent privately, not in this file.
- **Not planned for this version:** editing messages and typing indicators.
