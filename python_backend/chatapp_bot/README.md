# ChatApp Bot Library

A small Python library for writing server bots with triggers such as
`listen.keyword("hello")` and actions such as `say("example")`.

## Quick start

```python
from chatapp_bot import listen, say, reply

@listen.keyword("hello")
def on_hello(ctx):
    reply("Hello " + ctx.author_name + "!")
```

When someone posts a message containing the whole word `hello`, the bot runs
`on_hello` and posts a reply to that message.

One-line bots are also supported:

```python
from chatapp_bot import listen

listen.keyword("hello", response="Hello!")
listen.command("ping", response="pong")
```

## Triggers

```python
listen.keyword("hello")                 # whole word/phrase, case-insensitive
listen.keyword("hello", exact=True)     # the whole message must be "hello"
listen.contains("weather")              # text appears anywhere
listen.startswith("echo ")              # message starts with this
listen.endswith("?")                    # message ends with this
listen.equals("hi")                     # whole message equals this
listen.regex(r"^roll (\d+)$")           # regex; capture groups -> ctx.args
listen.command("ping")                  # !ping
listen.command("roll", prefix="/")      # /roll
listen.any()                            # every message (use sparingly)
listen.event("message")                 # message event
```

A handler receives one argument, `ctx`. It can call an action helper or simply
return a string:

```python
@listen.keyword("hi")
def hi(ctx):
    return "Hello!"
```

## Actions

```python
say("text")                         # post in the channel that triggered the bot
say("text", channel="general")      # post in a channel by name or id
reply("text")                       # reply to the triggering message
send("general", "text")             # same as say(..., channel="general")
mention(ctx.author, "welcome")      # @username welcome
react("👍")                         # react to the triggering message
log("debug message")                # stderr only; useful while testing
```

`ctx` also has the same helpers:

```python
ctx.say("text")
ctx.reply("text")
ctx.send("general", "text")
ctx.mention(ctx.author, "text")
ctx.react("👍")
```

If a bot has a **default channel** configured, actions without a channel use
that channel. Otherwise they use the channel where the message was posted.

## Context

```python
ctx.content            # message text
ctx.author_name        # display name
ctx.author_username    # username
ctx.channel_name       # channel name
ctx.server_name        # server name
ctx.bot_name           # bot name
ctx.args               # command arguments or regex capture groups
ctx.command            # matched command name
ctx.message            # raw message dict
ctx.author             # author dict
ctx.channel            # channel dict
ctx.server             # server dict
ctx.bot                # bot dict
ctx.now                # current UTC datetime
ctx.words              # content.split()
```

Example command:

```python
@listen.command("say")
def say_command(ctx):
    if not ctx.args:
        reply("Usage: !say <text>")
        return
    say(" ".join(ctx.args))
```

Example regex:

```python
from chatapp_bot import listen, say, random_int

@listen.regex(r"^roll (\d+)$")
def roll(ctx):
    sides = int(ctx.args[0])
    say("You rolled " + str(random_int(1, sides)))
```

## Helpers

```python
from chatapp_bot import now, random_int, random_choice, filters

now()                        # current UTC datetime
random_int(1, 6)             # random integer, inclusive
random_choice(["a", "b"])    # random item
filters.safe("hello")        # True/False
filters.sanitize("text")     # clean and mask blocked words
filters.has_link("text")     # True/False
filters.contains_blocked("text")
```

## Allowed imports

Bots run in a restricted subprocess. These imports are allowed:

- `chatapp_bot`
- `chatapp_bot.filters`
- `math`
- `time`
- `datetime`
- `itertools`

Everything else, file/network access, private names, and dunder attributes are
blocked. Use the helpers above instead of `random`, `re`, `json`, `os`, etc.
Regex is available through `listen.regex(...)`.

## How it works

1. A message is created through the REST or WebSocket chat path.
2. The server finds enabled bots for that server.
3. Each matching bot script runs in its own short-lived Python subprocess.
4. The script registers handlers with `listen` and collects actions with
   `say`/`reply`/`send`/`mention`/`react`.
5. The parent server checks the trusted safety module, stores the outgoing
   message with the bot's name, and broadcasts it like a normal chat message.
6. Bot messages never trigger other bots, so loops are impossible.

Limits:

- 3-second script timeout per message
- 12 actions per run
- 2,000 characters per bot message
- 30 runs per minute per bot/channel, with at least 0.6 seconds between runs
- Only text channels and threads are supported

The safety filter is a normal trusted module at
`python_backend/modules/safety_filter.py`. Edit its word lists and switches to
match your community. It runs before output is stored or broadcast.

## Managing bots

### From the admin panel

1. Open the **Admin panel**.
2. Click the **Bots** tab.
3. Click **Manage bots** next to the server you want.
4. Click **+ New bot**.
5. Enter a name, description, color, and optional default channel.
6. Paste the Python source into the editor.
7. Click **Validate code**, then **Create bot**.
8. Post the trigger message in that server, for example `hello`.

The same screen also opens from **Admin panel → Servers → Bots**.

The **Bots** tab and button appear for global superadmins, and for admin-panel
users on servers they own. A global admin who does not own the server cannot
manage its bots.

The same screen lets you edit, enable/disable, or delete bots. Delete is a soft
delete, so old bot messages keep the bot name in history.

### API

Bots are owner-only and stored per server. The API is:

```text
GET    /api/v1/servers/{server_id}/bots
POST   /api/v1/servers/{server_id}/bots
PATCH  /api/v1/servers/{server_id}/bots/{bot_id}
DELETE /api/v1/servers/{server_id}/bots/{bot_id}
POST   /api/v1/servers/{server_id}/bots/validate
```

Create body:

```json
{
  "name": "Helper",
  "description": "Greets people",
  "source": "from chatapp_bot import listen, reply\n\n@listen.keyword(\"hello\")\ndef hello(ctx):\n    reply(\"Hello!\")\n",
  "enabled": true,
  "color": "#00e0ff",
  "default_channel_id": ""
}
```

Only the server owner (or a global superadmin) can list, create, edit, validate,
or delete bots. `DELETE` is a soft delete so old bot messages keep the bot name.

## Developer docs password

The FastAPI API explorer (`/docs`, `/redoc`, `/openapi.json`) is disabled
(returns 404) unless an operator configures a strong, unique password.

Set `CHATAPP_DOCS_USER` and a 16+ character `CHATAPP_DOCS_PASSWORD` through the
private `python_backend/.env` file (see `.env.example`) or OS environment
variables. Never place real credentials in `run.bat`, source files, logs, or
documentation. Legacy/default or placeholder values are rejected and keep the
docs endpoints disabled.
