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
- Toggle rapidly: press the key combination several times in a row, also at the very first start; one instance and at most one window remain, and the next search works.
- Move the open launcher to a named monitor: type a query, run `open <monitor>` for the other output, press Enter; the window moves with its text and the selected row runs.
- Carry an amount into a conversion: type `10` in the conversions, open Weight, select kilograms, choose grams; the amount is kept and the result is `10000 g`.
- Search files without an index: open the launcher while the file index is missing, enter the file search, type a name; the suggestions arrive by themselves and Enter opens the match.
- Press Enter too early: change a file query and press Enter before the new rows arrive; nothing runs, and Enter on the new row opens only that one.
- Handle a file that was deleted after it was listed: press Enter on it and read the error, then search for another path, or close and reopen; the launcher stays open, the deleted path leaves the list at once and is not offered again.
- Convert with cached rates and no network: ask for a missing rate, read the notice, change the target to a cached currency, press Enter; the result is labelled as offline cache and copied.
- Recover from a failed rate download: press Enter or Tab on the fetch row without a network; the notice says so, nothing is copied and the menu stays usable.
- Paste a long or multi-line text: paste it into the search field of any menu, then replace it; line breaks become spaces and the corrected search runs.
- Undo an edit: change the text, press Ctrl+Z and then redo; the edit is undone and comes back, and after a reopening there is nothing to undo.
- Use a small screen: open the launcher on an output smaller than the window, go through a long list, press Escape; the window fits and the selected row stays readable.
- Keep searching files when the index disappears: while the launcher is open, the file index is removed; type a file name and wait; the index is built again and the match appears without a reopening.
- Open a folder from a completed path: search a folder whose name has spaces, press Tab, then Enter; the field holds the whole path and the folder opens in the file manager.
- Recover from a repository that moved: press Enter on a repository that was renamed after it was listed, read the error, reopen and search the new name; nothing opens first, then the renamed repository does.
- Recover from an expired clipboard entry: press Enter on an entry that was removed from the history meanwhile, read the error, search a newer entry; nothing is copied first, then the newer entry is.
- Use rates that another program replaced: convert, close, let the rate cache be replaced, reopen and convert again; the result and its date come from the new rates.
- Type while the search restarts: the helper stops, close and reopen, type at once; the rows for the new text appear when the search is back.
- Recover after the search stopped three times: reopen after "Search is unavailable", search an application, press Enter; the search runs again and the application starts.
- Search files when no index can be built: name a folder that does not exist in the search roots, open the launcher and type a file name; the list says that file suggestions are unavailable and why, and works again after the roots are corrected and the launcher is reopened.
- Open one of two folders whose names differ only in spaces: select it, press Tab, then Enter; the folder that was selected opens.
- Copy a clipboard entry that the tracker replaced meanwhile: select an entry, the tracker stores another text under its number, press Enter; the shown text is copied or the launcher says that the entry changed, and nothing else is copied.
- Convert between two cached currencies while a third is missing: without a network and with a cache that lacks one currency, convert between two others; the result is labelled as offline cache and copied.
- Open a file that came back: press Enter on a deleted file and read the error, restore the file, change the search; the file is listed again, the error is gone and Enter opens it.
- Search again after a monitor disappeared: the output of the open launcher is removed; open the launcher on a remaining output and search; the window is usable there.
- Search a large rebuilt index: after the index was built again over several thousand files, narrow a broad query to a deep path with non-ASCII letters, press Enter; that file opens.
- Follow a query while the index is built: type a broad query during the build, read "Building file suggestions…", narrow it; the rows of the newest text appear by themselves.
- Leave during a build or scan and come back: close the launcher while the file index or the repository list is built, reopen it and search; nothing old runs and the result of the new search opens.
- Type while the search is slow: the helper does not answer, change the text and press Enter, wait; the old rows do nothing and the row of the new text runs once the search answers.

## Workflows tested

| Workflow | Evaluation |
| --- | --- |
| Start an application | PASS |
| Close without doing anything | PASS |
| Browse the list | PASS |
| Find a file | PASS |
| Reopen a recent file | PASS |
| Complete a path | PASS |
| Search the web | PASS |
| Calculate | PASS |
| Convert a currency | PASS |
| Convert a unit | PASS |
| List every target | PASS |
| Copy an older clipboard entry | PASS |
| Open a repository | PASS |
| Run a quick action | PASS |
| Search all quick actions | PASS |
| Go back | PASS |
| Use the last menu again | PASS |
| Correct a typing mistake | PASS |
| Correct an invalid expression | PASS |
| Recover from a stopped search | PASS |
| Toggle rapidly | PASS |
| Move the open launcher to a named monitor | PASS |
| Carry an amount into a conversion | PASS |
| Search files without an index | PASS |
| Press Enter too early | PASS |
| Handle a file that was deleted after it was listed | FIXED |
| Convert with cached rates and no network | PASS |
| Recover from a failed rate download | PASS |
| Paste a long or multi-line text | PASS |
| Undo an edit | PASS |
| Use a small screen | PASS |
| Keep searching files when the index disappears | FIXED |
| Open a folder from a completed path | PASS |
| Recover from a repository that moved | PASS |
| Recover from an expired clipboard entry | PASS |
| Use rates that another program replaced | PASS |
| Type while the search restarts | PASS |
| Recover after the search stopped three times | PASS |
| Search files when no index can be built | PASS |
| Open one of two folders whose names differ only in spaces | FIXED |
| Copy a clipboard entry that the tracker replaced meanwhile | FIXED |
| Convert between two cached currencies while a third is missing | FIXED |
| Open a file that came back | FIXED |
| Search again after a monitor disappeared | PASS |
| Search a large rebuilt index | PASS |
| Follow a query while the index is built | PASS |
| Leave during a build or scan and come back | PASS |
| Type while the search is slow | PASS |

## Potential workflows

- Fetch a missing rate with a network and see the result appear in place.
- Close the launcher while a rate download runs, reopen it and convert again.
- Double-click a row of a submenu; the second click must not activate the row that replaces it.
- Read the full text of a cut-off row in its tooltip, also on a small screen.
- Open the launcher on the monitor under the pointer with the key combination.
- Use the launcher while an input method is active.
