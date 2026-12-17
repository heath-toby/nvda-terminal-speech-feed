# Terminal Speech Feed

Stops NVDA freezing when a terminal prints a lot of output at once.

## What it changes

When a terminal prints new text, NVDA works out which lines are new and speaks them.
NVDA normally hands every new line to speech in one go, on the same thread that handles your keyboard.
Each line takes a few milliseconds to prepare, so a burst of thousands of lines,
such as `dir /s` or a long build log, can freeze NVDA for many seconds.

With this add-on:

* New lines are given to speech two at a time. The next one goes in as each line finishes,
  so NVDA stays responsive however much output arrives.
* Every line is still read. Nothing is skipped because a burst is large.
* Any key that interrupts speech skips the rest of that burst: control, for example,
  or moving the review cursor. Nothing is announced; NVDA simply goes quiet and then
  reads whatever output arrives next. The skipped text is still in the terminal, so you can review it.
* Spaces that terminals pad lines with are not sent to speech.
* While output keeps arriving, NVDA reads the terminal at most ten times a second instead of continuously.

## Turning it off

Disable the add-on in the Add-on Store and restart NVDA. NVDA's original behaviour is restored.

## Notes

This mirrors a change proposed for NVDA itself, so it can be tested without building NVDA from source.
It applies to Windows Terminal in its default (diffing) mode, the classic console, and other terminals NVDA reads the same way.
