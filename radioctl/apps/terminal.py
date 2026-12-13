"""Terminal presentation for the receive and scan dashboards."""

import os
import shutil


HISTORY = 16


def clock(seconds):
    minutes, seconds = divmod(int(max(0, seconds)), 60)
    return f"{minutes:02d}:{seconds:02d}"


def duration(milliseconds):
    if milliseconds < 1000:
        return f"{milliseconds} ms"
    whole, fraction = divmod(milliseconds, 1000)
    minutes, seconds = divmod(whole, 60)
    hours, minutes = divmod(minutes, 60)
    parts = []
    if hours:
        parts.append(f"{hours} h")
    if minutes:
        parts.append(f"{minutes} min")
    if seconds or fraction or not parts:
        amount = f"{seconds}.{fraction:03d}".rstrip("0").rstrip(".")
        parts.append(f"{amount} s")
    return " ".join(parts)


def is_terminal(stream):
    return stream.isatty() and os.environ.get("TERM") not in (None, "", "dumb")


class TerminalDashboard:
    def __init__(self, stream):
        self.stream = stream
        self.terminal = is_terminal(stream)
        self.color = self.terminal and "NO_COLOR" not in os.environ
        try:
            "▁▂▃▄▅▆▇█░·".encode(stream.encoding or "utf-8")
            self.levels, self.blank, self.filled, self.empty = "▁▂▃▄▅▆▇█", "·", "█", "░"
        except UnicodeEncodeError:
            self.levels, self.blank, self.filled, self.empty = ".:-=+*#@", ".", "#", "-"

    def __enter__(self):
        if self.terminal:
            self.stream.write("\x1b[?1049h\x1b[?25l")
        try:
            self.refresh()
        except BaseException:
            self.restore_terminal()
            raise
        return self

    def restore_terminal(self):
        if self.terminal:
            self.stream.write("\x1b[?25h\x1b[?1049l")
            self.stream.flush()

    def __exit__(self, kind, error, trace):
        self.restore_terminal()
        self.refresh(final=True)

    def size(self):
        try:
            size = os.get_terminal_size(self.stream.fileno())
            if size.columns and size.lines:
                return size
        except (OSError, AttributeError):
            pass
        return shutil.get_terminal_size(fallback=(96, 24))

    def sparkline(self, rates, scale):
        return "".join(self.levels[round(rate / scale * 7)] if rate else self.blank for rate in rates)

    def progress(self, elapsed, duration):
        fill = round(24 * min(1, max(0, elapsed / duration)))
        return self.filled * fill + self.empty * (24 - fill)

    def refresh(self, final=False):
        width = max(1, self.size().columns - 1)
        rows = self.screen(width, final)
        # Device names, profiles, and paths can contain terminal control characters.
        rows = ["".join(char if char.isprintable() else " " for char in row)[:width] for row in rows]
        if self.stream.encoding:
            rows = [row.encode(self.stream.encoding, "replace").decode(self.stream.encoding) for row in rows]
        if self.terminal and not final:
            self.stream.write("\x1b[H\x1b[2J")
            if self.color:
                rows[0] = f"\x1b[1;36m{rows[0]}\x1b[0m"
        self.stream.write("\n".join(rows) + "\n\n")
        self.stream.flush()
