# Helper protocol, version 1

The Quickshell frontend (`quickshell/launcher/shell.qml`) starts one long-lived Python helper (`python3 -u -m backend.helper`) and talks to it over the helper's standard input and output. This file is the contract between the two. The backend tests and the QML tests both validate their messages against it, so change this file first and both sides after.

## Transport

- One JSON object per line, UTF-8, `\n` terminated, in both directions. No message spans lines.
- The helper writes protocol messages only to the file descriptor it received as standard output. Diagnostics go to standard error.
- Programs the helper starts never inherit the protocol descriptors. At start the helper moves the protocol stream to a close-on-exec descriptor and points descriptor 1 at `/dev/null`, so a library that starts a program without asking (GLib does, for desktop entries) cannot hand it the pipe. Started programs get `/dev/null` as standard input, output and error.
- Unknown fields are ignored. An unknown `op` is answered with an `error` event and otherwise has no effect.
- A request line longer than 1 MiB, newline included, is answered with one `error` event and otherwise has no effect. A last line without its newline, left when the input ends, is dropped.
- Text shown to the user is plain text. Neither side interprets markup in it.

## Ownership

| Concern | Owner |
| --- | --- |
| Current mode, the stack of earlier `(mode, text, placeholder, back)` entries, text field, selection, scrolling, debounce | QML |
| What a query returns, what activating a row does, histories, caches, background refreshes, starting programs | Helper |

QML never reads or writes the launcher's files and never starts a program for an action. The helper never decides what is selected. QML sends the text field's content as it is, without trimming: leading and trailing spaces change results.

## Modes

`main`, `files`, `web`, `conversions`, `calculator`, `clipboard`, `repos`, `quick-actions`, `convert:<category>` and `quick:<category>`. Category keys come from the engine's catalogs.

## Requests (QML to helper)

### `open`

```json
{"op": "open", "session": 12}
```

The launcher window is about to be shown. `session` is a number that grows with every opening. The helper cancels work of older sessions, forgets rows of older sessions, starts the freshness checks (file index older than five minutes or built for other roots, rates older than one hour or incomplete, changed desktop entries) in the background, and allows one repository scan for this session. State that belongs to one opening (a repository scan error, the offline label of the rates) starts fresh, and caches another process may have rewritten (`refresh-data`) are read again when their file changed. It answers with `rows` for `main` with empty text, generation `0`.

### `query`

```json
{"op": "query", "session": 12, "gen": 7, "mode": "files", "text": "rep"}
```

`gen` starts at `1` and grows with every query of a session; it is never reused, also not after a helper restart. A new query cancels the running one of the same session: the helper ends its `fzf` or `qalc` process and sends nothing for it. Entering `repos` for the first time in a session starts the repository scan.

QML takes the next `gen` the moment the text or the mode changes, before its debounce timer runs. Rows of the earlier `gen` cannot be activated from then on, even though the query for the new one has not been sent yet.

When QML sends a query:

- After a typed edit it waits 100 ms for more keys, except in the main menu, where it sends at once.
- After a change of mode, after going back and after a `text` effect it sends at once: nobody is typing then.
- A paste with line breaks is one edit; each run of line breaks arrives as one space.

### `activate`

```json
{"op": "activate", "session": 12, "gen": 7, "row": 3, "key": "enter"}
```

`key` is `enter` (Enter or a click) or `tab`. `row` is the index into the rows of generation `gen`. The helper answers with exactly one `effect` event. The effect is `none`, and nothing else happens, unless all of these hold: the session is open; `gen` is the newest generation the helper has received for it (`0` after `open`); the helper has sent the rows of that generation; `row` is in range and not a `message` row. An activation is never replayed.

What a row does:

| Row kind | Enter | Tab |
| --- | --- | --- |
| `submenu`, `source` | `mode` | `mode` |
| `refresh` | `text` with the row's completion; a forced rate download starts in the background | same as Enter |
| `complete` | `text` with the row's completion | same as Enter |
| `copy`, `clipboard` | copies, then `close` | `text` with the completion if the row has one, else `none` |
| `app`, `path`, `web`, `repo`, `action` | starts or opens, then `close` | `text` with the completion if the row has one, else `none` |
| `message` | `none` | `none` |

A failing action (a path or repository that no longer exists, a clipboard entry that expired or changed, a program that cannot be started) gives `error` and the window stays open.

A clipboard row is copied only while the history still holds, under the row's number, the text the row was built from. The helper keeps a digest of that text with the row, keyed with a secret that exists only in its process; neither leaves the helper. An entry whose text is another one by now gives the error "This clipboard entry has changed; search again", a missing one "This clipboard entry has expired; search again".

When the path of a file row no longer exists, the helper sends `changed` for `files` after the error, so the row leaves the list on screen. From then on, until the helper ends, file queries leave out matches that no longer exist: the index is behind the disk, and an index younger than five minutes is not rebuilt at an opening.

### `close`

```json
{"op": "close", "session": 12}
```

The window was hidden. The helper cancels the session's queries and its repository scan, and drops data it held only for the session, including clipboard previews.

A quick action of this session whose `close` effect was written starts now. The helper waits at most 2 s for the request; an `open` of a newer session counts like it, because the interface hides the window of the old session first. If neither arrives in time, the helper does not run the action and says so in a desktop notification: the window may still be on screen, and the user chose the action for a screen without it.

The rule covers the window of the opening in which the action was chosen. A launcher that the user opens again while the child still waits its 0.2 s, or later while a picker runs, is on screen with the command; the helper does not hold a started action back for it.

### `trace`

```json
{"op": "trace", "point": "painted", "session": 12, "gen": 3}
```

A timing point of the interface. QML sends it only when `LAUNCHER_TRACE` is set in its environment; otherwise it sends none. The helper answers nothing and changes nothing: it appends one line to the trace file, stamped with its own clock on receipt, so the points of both sides share one clock. The stamp therefore includes the way through the pipe.

| `point` | Sent when |
| --- | --- |
| `shown` | The window was asked to appear (`show()`), before the `open` request of that session. `gen` is 0. |
| `visible` | The first frame after `shown` was handed to the compositor. `gen` is the newest generation at that moment. |
| `rows` | The rows of `gen` were put into the list. |
| `painted` | The first frame after the `rows` point of `gen` was handed to the compositor. |
| `hidden` | The window was hidden, before the `close` request. `gen` is the newest generation. |

A point while no helper runs is lost. Any other `point` is refused like an unknown `op`.

What a reader of the trace file has to know:

- Every request is stamped when its line is read, a point as well. The helper writes its own lines for a request later, so the order of the lines can differ from the order of `ts`. Sort by `ts`.
- The main menu's rows of an opening can come from QML's own copy. Then no `rows` and no `painted` point follows for them; the `visible` point is the first frame that shows them.
- `painted` names the first frame after the `rows` point of its `gen`. If newer rows replaced them before that frame, the frame shows the newer rows.

## Events (helper to QML)

### `ready`

```json
{"event": "ready", "protocol": 1}
```

Sent once after start, before anything else.

### `rows`

```json
{"event": "rows", "session": 12, "gen": 7, "rows": [
  {"kind": "path", "title": "File: report.pdf", "detail": "/home/u/Documents/report.pdf"},
  {"kind": "message", "title": "Building file suggestions…", "detail": "The background file index will appear shortly"}
]}
```

The complete result of one query, in display order. An empty result is sent as one `message` row, never as an empty list. QML selects the first row that is not a `message` row, which need not be the first row, and nothing if there is none.

In `files`, a text that is exactly a path of the index lists that path first, ahead of the fuzzy matches, so Tab and then Enter open the completed path. Only such a text reads the index a second time.

The row "Building file suggestions…" is sent only while a build of the file index is pending or running. If the index is missing or was built for other search roots and no build runs, a file query starts one: at most one per opening on top of the opening's own check, and none after a build that failed during it. After that the row is "File suggestions unavailable", with "Reopen to try again" and the reason in its detail, until the index is usable again or the launcher is reopened.

| Field | Meaning |
| --- | --- |
| `kind` | `submenu`, `source`, `refresh`, `complete`, `copy`, `clipboard`, `app`, `path`, `web`, `repo`, `action` or `message`. Only `message` rows cannot be selected. |
| `title` | First line. |
| `detail` | Optional second line. |
| `icon` | Optional, `app` rows only: an icon theme name or an absolute file path. |
| `tone` | Optional, `message` rows only: `info` (default), `warning` or `error`. |

Rows carry no values, commands or clipboard bodies. The helper keeps them and resolves a row by `(session, gen, row)`.

QML shows rows only when `session` and `gen` match its newest query. What stays on screen in the meantime:

- Within one mode the earlier rows stay until the new ones arrive. They cannot be activated in between.
- At a change of mode the list is emptied at once, so rows of one mode never stand under the placeholder of another.
- At an opening the main menu's rows of the last opening are shown from QML's own copy until the helper's answer arrives. They cannot be activated before it.

When rows replace others because of a `changed` event, the selection follows its row: the same occurrence of the same `kind`, `title` and `detail` stays selected at its new place. If that row is gone, the first row that can be selected is selected.

### `effect`

The answer to `activate`.

```json
{"event": "effect", "session": 12, "gen": 7, "effect": "mode",
 "mode": "convert:currency", "text": "1 CHF to ",
 "placeholder": "Currency: select a source, or type an amount and unit…",
 "back": "← Conversions"}
```

| `effect` | QML does |
| --- | --- |
| `mode` | Pushes the current `(mode, text, placeholder, back)` and enters `mode` with `text`, `placeholder` and the `back` label. The helper has already recorded the use of the menu. |
| `text` | Replaces the text field with `text`, cursor at the end, and queries again, also when `text` equals what the field already holds. |
| `close` | Hides the window. The action has been started or handed to its adapter. A quick action is the exception: the helper writes this event first and starts nothing until the interface has told it that the window is hidden (see the `close` request). Then it starts a detached child that waits 0.2 s before it runs the command, so the window is gone when a screenshot or picker starts. |
| `error` | Stays open and shows `message` in the status line as an error, until the user changes the text or the mode. A refresh of the rows does not end it. |
| `none` | Nothing. |

QML applies an effect only if `session` is the open session and `gen` is the generation of the activation it waits for. Going back ends that wait: Enter works in the earlier mode as soon as its rows are there, and a late `mode`, `text`, `error` or `none` of the activation that was left is ignored. Its late `close` still hides the window, because the action has started and may need the screen; a `close` for any other generation is ignored.

After a `mode` effect, after going back, and after a `text` effect that a click caused, QML ignores clicks for 400 ms, so the second click of a double-click cannot hit a row that took the place of the clicked one. Keys are not held back.

Going back is done by QML alone: it pops the stack, restores the earlier mode with its text, placeholder and Back label, and queries it. The helper is not told, so going back never counts as a use. The placeholder of `main` and the two default hints of the status line are fixed texts in QML.

### `status`

```json
{"event": "status", "text": "Offline · using cached rates; connect and press Enter/Tab to retry missing rates", "tone": "warning"}
```

Replaces the status line until the next mode change; unlike the message of an `error` effect it stays while the user types. `tone` is `info`, `warning` or `error`. An empty `text` restores the default hint of the mode.

### `changed`

```json
{"event": "changed", "modes": ["files"]}
```

Background data changed. QML repeats its current query if its mode is listed, or if `modes` contains `*`. Prefix entries end in `:` (`convert:` covers every conversion category). The rows on screen stay visible until the new ones arrive; they cannot be activated in between.

| Data | `modes` |
| --- | --- |
| File index built, or a build ended that a file query was told to wait for, also if it failed | `["files"]` |
| Rates downloaded, or the download failed | `["conversions", "convert:", "calculator"]` |
| Repository scan ended | `["repos"]` |
| Desktop entries changed | `["main"]` |
| The path of an activated file row no longer exists | `["files"]` |

### `error`

```json
{"event": "error", "message": "Unknown request: frobnicate"}
```

A request could not be understood. Shown in the status line.

## Failure behavior

- If the helper exits, QML shows "Search stopped. Restarting…" and starts it again after three seconds. Rows from the dead helper stay visible but cannot be activated.
- After a restart QML sends `open` again for the session only if the window is still visible, then its current query with a new `gen`. A window that is opened while no helper runs sends its `open` when the new helper is ready, and a query only if something was typed by then. If the window was closed in the meantime the helper is still restarted, so the next opening is warm, and no `open` is sent for the closed session. At no time do two helpers run.
- After three exits in a row without a `rows` event in between, QML stops restarting and shows "Search is unavailable. Reopen the launcher to retry." The next opening of the window tries again.
- The helper survives a failing query: it sends a `message` row with tone `error` naming what failed.
- When the input ends, the helper finishes what runs and exits within two seconds. An activation that has not ended by then is dropped: its action does not run, and the helper names it on standard error as far as that can be written without waiting. QML shows nothing for it, because the window is already gone. The promise of exactly one `effect` per activation does not hold for a dropped one: usually none follows; a `close` that was already on its way when the limit ended can still arrive without its quick action.
- A quick action runs only after its `close` event was written. If QML no longer reads, the action does not run.
- A quick action that fails after `close` cannot use the status line. The helper raises a desktop notification through its action adapter instead.
- `LAUNCHER_TRACE` has to name a regular file. The helper writes to it while it handles a request, so a pipe that nobody reads would hold up the helper, its start and its exit included.

## Test adapters

Environment variables read by the helper and the command-line tool. They exist for tests, previews and benchmarks.

| Variable | Effect |
| --- | --- |
| `LAUNCHER_ACTIONS=record:<file>` | Every action (start a program, copy, open, web search, quick action, notification) is appended to `<file>` as one JSON line describing the intent and is **not** executed. Each line carries `ts`, monotonic nanoseconds, comparable with the trace. Clipboard copies record length and SHA-256, never the text. |
| `LAUNCHER_TRACE=<file>` | Timestamps (monotonic nanoseconds) of received requests and sent events are appended to `<file>` as JSON lines. The points of the interface arrive as `trace` requests and are written as `{"ts": …, "side": "qml", "point": …, "session": …, "gen": …}`. A trace line holds only `ts`, the side, the `op`, `event` or `point` name, `session`, `gen`, `mode` and a row count: never query text, titles or details. Only fields this document defines for the message are copied, and a mode the launcher does not know is written as `other`. |
| `LAUNCHER_OFFLINE=1` | Rate downloads fail immediately as if the network were unreachable. Wins over the two variables below. |
| `LAUNCHER_RATE_URLS=<url> [<url>…]` | Replaces the JSON rate sources, in order. `file:` URLs are allowed. |
| `LAUNCHER_ECB_URL=<url>` | Replaces the fallback source. |
| `LAUNCHER_REPO_ROOT=<directory>` | The repository scan starts here instead of `/`. |

One adapter belongs to the interface. With `LAUNCHER_TRACE` set, the IPC function `snapshot` of the target `launcher` answers one JSON object with what the window shows: `session`, `gen`, `mode`, `text` (the MD5 hash of the typed text, never the text), `rows` (their number), `selected`, `waiting`, `status` (the text of the status line) and `focused` (whether keys reach the window). Without the variable it answers an empty string. The live tests wait on it before they send a key.

All data locations follow `HOME`, `XDG_CONFIG_HOME`, `XDG_CACHE_HOME`, `XDG_STATE_HOME`, `XDG_DATA_HOME` and `XDG_DATA_DIRS`, so a test isolates the helper by pointing these at a temporary directory.

## Privacy

Clipboard previews exist in the helper only between `open` and `close`. QML empties its row model and the text field when the window hides, and keeps across openings only the rows of `main` with empty text, which it paints before the helper answers. No clipboard text reaches standard error, a trace, a recorded intent or a state file.
