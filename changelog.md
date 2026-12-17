# Changelog

## 1.0.0

First release.

* New terminal output is fed to speech a couple of lines at a time, so a long listing or build log no longer freezes NVDA.
* Every line is still read. Any key that interrupts speech skips the rest of that burst; the text stays in the terminal for review.
* Padding spaces at the ends of terminal lines are not sent to speech.
* While output keeps arriving, the terminal is read at most ten times a second.
