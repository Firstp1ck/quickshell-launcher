# GUI workflows of the launcher

## Workflows found

- Start an application: open the launcher, type a part of its name, press Enter; the application starts and the window closes.
- Start an application with the pointer: open the launcher, scroll to the application, click it; the application starts and the window closes.
- Close without doing anything: open the launcher, press Escape, or the key combination again; the window closes and the next opening is empty.
- Browse the list: open the launcher, press Down past the last row and Up past the first; the selection wraps, skips message rows and stays visible.
- Find a file: choose "Find files and directories", type a part of the name, press Enter; the file opens with its default program and the window closes.
- Reopen a recent file: open the file menu with an empty search, choose one of the recent paths, press Enter; the path opens and moves to the top of the recent paths.
- Complete a path: in the file menu, select a result and press Tab; the search field takes the row's completion.
- Search the web: choose "Search the web", type words, press Enter; the browser opens a DuckDuckGo search for them.
- Calculate: choose "Calculate", type an expression such as `6*10`, press Enter; the result is in the clipboard and the window closes.
- Convert a currency: choose "Convert currencies and units", choose the currencies, type `10 CHF to EUR`, press Enter; the result with its currency is in the clipboard.
- Convert a unit: choose the conversions, choose a category such as weight, select a source unit, type an amount, choose a target; the result with its unit is in the clipboard.
- List every target: in the conversions, type `10 CHF` or `10 kg` without a target; every target is listed and Enter copies the selected one.
- Fetch a missing rate: type a conversion whose rate is missing, select the fetch row, press Enter or Tab; the rates load in the background and the result appears in place.
- Copy an older clipboard entry: choose "Clipboard history", type a part of the text, press Enter; the full stored text is in the clipboard.
- Open a repository: choose "Repositories", type a part of its name, press Enter; a terminal with the editor opens in that repository.
- Run a quick action: choose "Quick actions", choose a category, choose an action, press Enter; the window closes first and the action runs after it.
- Search all quick actions: choose "Quick actions", type a part of an action's name, press Enter; the action runs without opening its category.
- Go back: enter a menu, type something, enter a submenu, press Escape twice; each step restores the earlier menu with its text, and Escape in the main menu closes.
- Use the last menu again: use a menu, close the launcher, open it again; that menu is first in the list.
- Open on another monitor: move the pointer to another monitor, press the key combination; the launcher opens there, and `open` moves an open window.
- Correct a typing mistake: type a wrong name, see "no results" or a message, delete and type the right one, press Enter; only the result of the corrected text runs.
- Correct an invalid expression: type an incomplete calculation or a wrong currency code, read the message or the suggestion, correct it, press Enter; nothing is copied before the correction.
- Recover from a stopped search: the helper stops while the window is open; the status line says so, the search restarts by itself and the typed text gives results again.

## Workflows tested

None yet.

## Potential workflows

- Type a query and press Enter at once, before the rows of that text arrive; nothing of the earlier text may run.
- Toggle the launcher several times quickly; one window and one instance remain.
- Open a file that was deleted after it was listed; an error is shown and the launcher stays open.
- Search files while the index is still being built; the list updates by itself when the index is ready.
- Convert a currency without a network; cached rates are used and labelled as offline.
- Change the text, then undo with Ctrl+Z within one opening and across two openings.
- Paste a long or multi-line text into the search field in each menu.
- Open the launcher on a screen smaller than the window and read long rows and their tooltips.
- Close the launcher while a background job runs, reopen it and continue the same task.
- Open the launcher, leave it for a while, and return to it after the helper was restarted in the background.
- Use the launcher while an input method is active.
