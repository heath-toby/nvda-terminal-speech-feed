# Terminal Speech Feed: stops NVDA freezing on large terminal output.
# Copyright (C) 2026 Tobias
# This file is covered by the GNU General Public License, version 2.
# See the file COPYING.txt for more details.

"""Patches NVDA's LiveText behaviour (used by every terminal) in two ways.

1. New lines are no longer handed to speech all at once.
   NVDA used to call speech once per new line, on the main thread, for the whole burst.
   Each call costs a few milliseconds, so `dir /s` (thousands of lines) froze NVDA for 6-20 seconds,
   and every key press waited behind it.
   Here, lines are held by the terminal object and fed to speech two at a time;
   each line carries a callback that feeds the next when speech reaches its end.
   Every line is still spoken. Cancelling speech (e.g. pressing control) drops the rest of the burst;
   the text is still in the terminal for review.

2. While output keeps arriving, the terminal is read at most ten times a second.
   Each read fetches the whole scrollback cross-process.

This mirrors a change to source/NVDAObjects/behaviors.py intended for NVDA itself,
so it can be tested on an installed NVDA without building from source.
"""

import time
from collections import deque

import config
import globalPluginHandler
import queueHandler
import speech
from logHandler import log
from NVDAObjects.behaviors import LiveText, Terminal
from speech.commands import CallbackCommand
from speech.extensions import pre_speechCanceled

#: How many lines are handed to speech ahead of the line being spoken.
SPEECH_LINES_AHEAD = 2
#: If speech hasn't reported finishing a fed line for this long, stop waiting on it.
SPEECH_FEED_STALL_TIMEOUT = 10.0
#: Minimum seconds between terminal reads while changes keep arriving.
TERMINAL_MIN_FETCH_INTERVAL = 0.1

_originals: dict[str, object] = {}


def _state(self: LiveText) -> None:
	"""Create the feed state lazily: objects may predate the add-on loading."""
	if not hasattr(self, "_tsfPending"):
		self._tsfPending = deque()
		self._tsfInFlight = 0
		self._tsfLastFeed = 0.0


def _reportNewLines(self: LiveText, lines: list[str]) -> None:
	if type(self)._reportNewText is not _originals["_reportNewText"]:
		# A subclass reports lines its own way; keep the old behaviour for it.
		for line in lines:
			self._reportNewText(line)
		return
	if speech.getState().speechMode != speech.SpeechMode.talk:
		# Callbacks are never reached when speech is off, beeping or on demand.
		for line in lines:
			speech.speakText(line)
		return
	_state(self)
	if not self._keepMonitoring:
		# This object's monitor has been stopped (focus moved, possibly to a new object for the same terminal),
		# but its thread delivered one last batch. Speaking it would run two feeds side by side.
		_debug(self, f"dropped {len(lines)} lines from a stopped monitor")
		return
	added = 0
	for line in lines:
		# Terminals pad lines to the window width; don't process the padding.
		line = line.rstrip()
		if line:
			self._tsfPending.append(line)
			added += 1
	if _debugEnabled():
		_debug(self, f"report: +{added} lines, pending {len(self._tsfPending)}, in flight {self._tsfInFlight}")
	if self._tsfInFlight and time.monotonic() - self._tsfLastFeed > SPEECH_FEED_STALL_TIMEOUT:
		log.debugWarning("Terminal Speech Feed: speech did not report finishing fed lines; resuming")
		self._tsfInFlight = 0
	_feedSpeech(self)


def _debugEnabled() -> bool:
	return log.isEnabledFor(log.DEBUG)


def _debug(self: LiveText, msg: str) -> None:
	log.debug(f"Terminal Speech Feed [{id(self):x}]: {msg}")


def _feedSpeech(self: LiveText) -> None:
	while self._tsfPending and self._tsfInFlight < SPEECH_LINES_AHEAD:
		line = self._tsfPending.popleft()
		self._tsfInFlight += 1
		self._tsfLastFeed = time.monotonic()
		if _debugEnabled():
			_debug(self, f"feed (in flight {self._tsfInFlight}, pending {len(self._tsfPending)}): {line[:40]!r}")
		speech.speak([line, CallbackCommand(lambda obj=self: _onLineDone(obj), name="terminalSpeechFeed")])


def _onLineDone(self: LiveText) -> None:
	if self._tsfInFlight:
		self._tsfInFlight -= 1
	if _debugEnabled():
		_debug(self, f"line done (in flight {self._tsfInFlight}, pending {len(self._tsfPending)})")
	_feedSpeech(self)


def _clear(self: LiveText, reason: str = "") -> None:
	_state(self)
	if self._tsfPending or self._tsfInFlight:
		_debug(
			self,
			f"clear ({reason}): dropping {len(self._tsfPending)} pending, {self._tsfInFlight} in flight",
		)
		if reason == "speech cancelled":
			log.debug("Terminal Speech Feed: speech cancelled from", stack_info=True)
	self._tsfPending.clear()
	self._tsfInFlight = 0


def _startMonitoring(self: LiveText) -> None:
	if self._monitorThread:
		return
	_state(self)
	# Keep a strong reference to the handler: extension points only hold weak ones.
	self._tsfCancelHandler = lambda obj=self: _clear(obj, "speech cancelled")
	pre_speechCanceled.register(self._tsfCancelHandler)
	_debug(self, "monitoring started")
	_originals["startMonitoring"](self)


def _stopMonitoring(self: LiveText) -> None:
	_originals["stopMonitoring"](self)
	handler = getattr(self, "_tsfCancelHandler", None)
	if handler:
		pre_speechCanceled.unregister(handler)
		self._tsfCancelHandler = None
	_debug(self, "monitoring stopped")
	_clear(self, "monitoring stopped")


def _monitor(self: LiveText) -> None:
	"""NVDA 2026.3's LiveText._monitor, with reads spaced out while changes keep coming."""
	minInterval = TERMINAL_MIN_FETCH_INTERVAL if isinstance(self, Terminal) else 0
	try:
		oldText = self._getText()
	except Exception:
		log.exception("Error getting initial text")
		oldText = ""
	lastFetchTime = 0.0
	while self._keepMonitoring:
		self._event.wait()
		if not self._keepMonitoring:
			break
		sinceLastFetch = time.monotonic() - lastFetchTime
		if sinceLastFetch < minInterval:
			# Changes are arriving back to back: let more of them collect into one read.
			time.sleep(minInterval - sinceLastFetch)
			if not self._keepMonitoring:
				break
		if self.STABILIZE_DELAY > 0:
			time.sleep(self.STABILIZE_DELAY)
			if not self._keepMonitoring:
				break
		self._event.clear()
		try:
			lastFetchTime = time.monotonic()
			newText = self._getText()
			if config.conf["presentation"]["reportDynamicContentChanges"]:
				outLines = self._calculateNewText(newText, oldText)
				if len(outLines) == 1 and len(outLines[0].strip()) == 1:
					# Probably just a typed character.
					del outLines[0]
				if outLines:
					queueHandler.queueFunction(
						queueHandler.eventQueue,
						self._reportNewLines,
						outLines,
						_immediate=True,
					)
			oldText = newText
		except Exception:
			log.exception("Error getting or calculating new text")


_PATCHES = {
	"_reportNewLines": _reportNewLines,
	"startMonitoring": _startMonitoring,
	"stopMonitoring": _stopMonitoring,
	"_monitor": _monitor,
}


class GlobalPlugin(globalPluginHandler.GlobalPlugin):
	def __init__(self):
		super().__init__()
		_originals["_reportNewText"] = LiveText._reportNewText
		for name, func in _PATCHES.items():
			_originals[name] = getattr(LiveText, name)
			setattr(LiveText, name, func)
		log.info("Terminal Speech Feed: LiveText patched (lines fed to speech gradually, reads spaced out)")

	def terminate(self):
		for name in _PATCHES:
			if name in _originals:
				setattr(LiveText, name, _originals[name])
		log.info("Terminal Speech Feed: LiveText restored")
		super().terminate()
