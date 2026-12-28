# Mise for Home Assistant

Your Mise tasks and lists in Home Assistant.

- See your lists as **to-do lists**, and add, edit and complete tasks from Home Assistant.
- Add a task in **plain language**: _"Call Jan tomorrow #private ~15m"_.
- Use your tasks in **automations**, for example when one is completed.

You need a Mise account. You create one in the Mise app with only your email address.

## Installation

1. Add this repository to [HACS](https://hacs.xyz) as a custom repository of type
   _Integration_, then download **Mise**.
2. Restart Home Assistant.
3. In the Mise app, go to **Settings → Account → API Tokens** and create a token.
   Leave _Read only_ off, or Home Assistant can't add or complete tasks.
4. In Home Assistant, go to **Settings → Devices & services → Add integration**, pick
   **Mise** and paste the token.

Replace the token with **Reconfigure**. When you revoke it in the app, Home Assistant
asks for a new one.

## End-to-end encryption

When your account is encrypted, Home Assistant also asks for your **recovery code**. You
find it in the Mise app under **Settings → Account → Show Recovery Code**. Home Assistant
then opens and seals your tasks itself, and the Mise server still can't read them.

- Home Assistant stores the key made from this code, not the code itself. The key is in
  its configuration and its backups, so protect those.
- `mise.add_task` uses your text as the title: dates, tags and lists in it are not
  recognised.
- When you turn encryption on or off later, Home Assistant asks for the code or for your
  confirmation. Your entities stay.

## Entities

| Entity                | What it shows                                                          |
| --------------------- | ---------------------------------------------------------------------- |
| `todo` Inbox          | Tasks without a list                                                   |
| `todo` Today          | The tasks for today. You can only complete or reopen them here         |
| `todo` for every list | The tasks in that list. A list shared with you as viewer is read-only  |
| `sensor` Today        | The number of tasks for today, with their titles in `tasks`            |
| `sensor` Overdue      | The number of tasks with a past date or deadline, with their titles in `tasks` |

New lists appear by themselves, and deleted or archived ones disappear.

## Actions

- **`mise.add_task`** adds a task from plain language, in English or Dutch. With
  end-to-end encryption the text becomes the title as it is.
- **`mise.complete_task`** completes the task with this `task_id`.

Both return the task when you ask for a response.

```yaml
action: mise.add_task
data:
  text: "Take out the trash tomorrow #home"
```

| In the text      | Meaning       |
| ---------------- | ------------- |
| `tomorrow`       | To-do date    |
| `!friday`        | Deadline      |
| `#home`          | Tag           |
| `/Family`        | List          |
| `@Jan`           | Person        |
| `~15m`           | Time estimate |
| `every 2 weeks`  | Repeat        |

## Event

`mise_task_completed` fires when a task is completed, in Home Assistant or in a Mise app.
It has `task_id`, `title`, `list_id` and `source` (`home_assistant` or `mise`).

```yaml
triggers:
  - trigger: event
    event_type: mise_task_completed
actions:
  - action: light.turn_on
    target:
      entity_id: light.desk
    data:
      flash: short
```

## How it works

The integration asks `mise-api.blalabs.net` for your lists and tasks every 30 seconds,
with the token you created. Home Assistant shows the tasks of that one account to
everyone who can use your Home Assistant.

The diagnostics contain only counts: no token, key, titles or list names.

Questions or problems? [Open an issue](https://github.com/blalabs/ha-mise/issues).
