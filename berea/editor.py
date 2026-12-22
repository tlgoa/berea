import time
from typing import List, Tuple


class TextEditor:
    """Minimalist soft-wrapping multi-line prose editor."""

    def __init__(self, text: str = "") -> None:
        self.lines: List[str] = [""]
        self.row: int = 0
        self.col: int = 0
        self.scroll_y: int = 0
        self.dirty: bool = False
        self._undo_stack: List[Tuple[List[str], int, int]] = []
        self._redo_stack: List[Tuple[List[str], int, int]] = []
        self._max_undo: int = 100
        self._last_op_kind: str = ""
        self._last_op_ts: float = 0.0
        self._in_batch: bool = False
        self.set_text(text, reset_cursor=True)

    def set_text(self, text: str, reset_cursor: bool = True) -> None:
        normalized = text.replace("\r\n", "\n").replace("\r", "\n")
        self.lines = normalized.split("\n") if normalized else [""]
        if reset_cursor:
            self.row = len(self.lines) - 1
            self.col = len(self.lines[self.row])
            self.scroll_y = 0
        else:
            self.row = min(self.row, len(self.lines) - 1)
            self.col = min(self.col, len(self.lines[self.row]))
        self._undo_stack.clear()
        self._redo_stack.clear()
        self._last_op_kind = ""
        self._last_op_ts = 0.0
        self.dirty = False

    def _snapshot(self, kind: str = "edit", coalesce: bool = False) -> None:
        if self._in_batch:
            return
        now = time.monotonic()
        if (
            coalesce
            and self._undo_stack
            and self._last_op_kind == kind
            and (now - self._last_op_ts) < 1.2
        ):
            self._last_op_ts = now
            self._redo_stack.clear()
            return
        self._undo_stack.append((list(self.lines), self.row, self.col))
        if len(self._undo_stack) > self._max_undo:
            del self._undo_stack[0]
        self._redo_stack.clear()
        self._last_op_kind = kind
        self._last_op_ts = now

    def undo(self) -> bool:
        if not self._undo_stack:
            return False
        self._redo_stack.append((list(self.lines), self.row, self.col))
        lines, row, col = self._undo_stack.pop()
        self.lines = lines
        self.row = min(row, len(self.lines) - 1)
        self.col = min(col, len(self.lines[self.row]))
        self._last_op_kind = ""
        self.dirty = True
        return True

    def redo(self) -> bool:
        if not self._redo_stack:
            return False
        self._undo_stack.append((list(self.lines), self.row, self.col))
        lines, row, col = self._redo_stack.pop()
        self.lines = lines
        self.row = min(row, len(self.lines) - 1)
        self.col = min(col, len(self.lines[self.row]))
        self._last_op_kind = ""
        self.dirty = True
        return True

    def get_text(self) -> str:
        return "\n".join(self.lines)

    def wrap_line(self, text: str, wrap_width: int) -> List[Tuple[int, int]]:
        w = max(8, wrap_width)
        if not text:
            return [(0, 0)]
        slices: List[Tuple[int, int]] = []
        n = len(text)
        start = 0
        while start < n:
            if n - start <= w:
                slices.append((start, n))
                break
            break_pos = -1
            limit = start + w
            for idx in range(limit - 1, start, -1):
                if text[idx] == " ":
                    break_pos = idx
                    break
            if break_pos != -1:
                end = break_pos + 1
                slices.append((start, end))
                start = end
            else:
                slices.append((start, limit))
                start = limit
        return slices

    def wrap_document(self, wrap_width: int) -> List[Tuple[int, int, int]]:
        vis: List[Tuple[int, int, int]] = []
        for r, line in enumerate(self.lines):
            for s, e in self.wrap_line(line, wrap_width):
                vis.append((r, s, e))
        return vis

    def cursor_visual_pos(self, vis: List[Tuple[int, int, int]]) -> Tuple[int, int]:
        total = len(vis)
        for i, (r, s, e) in enumerate(vis):
            if r != self.row:
                continue
            is_last_slice = i + 1 == total or vis[i + 1][0] != r
            if s <= self.col and (self.col < e or is_last_slice):
                return i, self.col - s
        return max(0, total - 1), 0

    def ensure_visible(self, vis_row: int, view_height: int) -> None:
        if view_height <= 0:
            return
        if vis_row < self.scroll_y:
            self.scroll_y = vis_row
        elif vis_row >= self.scroll_y + view_height:
            self.scroll_y = vis_row - view_height + 1

    def insert_char(self, ch: str) -> None:
        self._snapshot(kind="insert", coalesce=(len(ch) == 1 and ch != " "))
        line = self.lines[self.row]
        self.lines[self.row] = line[: self.col] + ch + line[self.col :]
        self.col += len(ch)
        self.dirty = True

    def insert_text_block(self, block: str) -> None:
        if not block:
            return
        self._snapshot(kind="block", coalesce=False)
        self._in_batch = True
        try:
            parts = block.replace("\r\n", "\n").split("\n")
            for idx, part in enumerate(parts):
                if idx > 0:
                    self.newline()
                if part:
                    self.insert_char(part)
        finally:
            self._in_batch = False

    def newline(self) -> None:
        self._snapshot(kind="newline", coalesce=False)
        line = self.lines[self.row]
        self.lines[self.row] = line[: self.col]
        self.lines.insert(self.row + 1, line[self.col :])
        self.row += 1
        self.col = 0
        self.dirty = True

    def backspace(self) -> None:
        if self.col > 0:
            self._snapshot(kind="bs", coalesce=True)
            line = self.lines[self.row]
            self.lines[self.row] = line[: self.col - 1] + line[self.col :]
            self.col -= 1
            self.dirty = True
        elif self.row > 0:
            self._snapshot(kind="bs_join", coalesce=False)
            prev = self.lines[self.row - 1]
            curr = self.lines.pop(self.row)
            self.row -= 1
            self.col = len(prev)
            self.lines[self.row] = prev + curr
            self.dirty = True

    def delete(self) -> None:
        line = self.lines[self.row]
        if self.col < len(line):
            self._snapshot(kind="del", coalesce=True)
            self.lines[self.row] = line[: self.col] + line[self.col + 1 :]
            self.dirty = True
        elif self.row + 1 < len(self.lines):
            self._snapshot(kind="del_join", coalesce=False)
            nxt = self.lines.pop(self.row + 1)
            self.lines[self.row] = line + nxt
            self.dirty = True

    def delete_word_back(self) -> None:
        if self.col == 0:
            self.backspace()
            return
        self._snapshot(kind="delword", coalesce=False)
        line = self.lines[self.row]
        i = self.col
        while i > 0 and line[i - 1].isspace():
            i -= 1
        while i > 0 and not line[i - 1].isspace():
            i -= 1
        self.lines[self.row] = line[:i] + line[self.col :]
        self.col = i
        self.dirty = True

    def kill_to_start(self) -> None:
        if self.col > 0:
            self._snapshot(kind="kill_s", coalesce=False)
            self.lines[self.row] = self.lines[self.row][self.col :]
            self.col = 0
            self.dirty = True

    def kill_to_end(self) -> None:
        line = self.lines[self.row]
        if self.col < len(line):
            self._snapshot(kind="kill_e", coalesce=False)
            self.lines[self.row] = line[: self.col]
            self.dirty = True

    def move_left(self) -> None:
        if self.col > 0:
            self.col -= 1
        elif self.row > 0:
            self.row -= 1
            self.col = len(self.lines[self.row])

    def move_right(self) -> None:
        if self.col < len(self.lines[self.row]):
            self.col += 1
        elif self.row + 1 < len(self.lines):
            self.row += 1
            self.col = 0

    def word_left(self) -> None:
        if self.col == 0:
            self.move_left()
            return
        line = self.lines[self.row]
        i = self.col
        while i > 0 and line[i - 1].isspace():
            i -= 1
        while i > 0 and not line[i - 1].isspace():
            i -= 1
        self.col = i

    def word_right(self) -> None:
        line = self.lines[self.row]
        n = len(line)
        if self.col >= n:
            self.move_right()
            return
        i = self.col
        while i < n and not line[i].isspace():
            i += 1
        while i < n and line[i].isspace():
            i += 1
        self.col = i

    def move_up(self, wrap_width: int) -> None:
        vis = self.wrap_document(wrap_width)
        vis_row, vis_col = self.cursor_visual_pos(vis)
        if vis_row == 0:
            self.col = 0
            return
        target_r, s, e = vis[vis_row - 1]
        is_last_slice = vis[vis_row][0] != target_r
        max_col = e if is_last_slice else max(s, e - 1)
        self.row = target_r
        self.col = min(max_col, s + vis_col)

    def move_down(self, wrap_width: int) -> None:
        vis = self.wrap_document(wrap_width)
        vis_row, vis_col = self.cursor_visual_pos(vis)
        if vis_row + 1 >= len(vis):
            self.col = len(self.lines[self.row])
            return
        target_r, s, e = vis[vis_row + 1]
        is_last_slice = (vis_row + 2 == len(vis)) or (vis[vis_row + 2][0] != target_r)
        max_col = e if is_last_slice else max(s, e - 1)
        self.row = target_r
        self.col = min(max_col, s + vis_col)

    def home(self, wrap_width: int) -> None:
        vis = self.wrap_document(wrap_width)
        vis_row, _ = self.cursor_visual_pos(vis)
        _, s, _ = vis[vis_row]
        self.col = 0 if self.col == s else s

    def end(self, wrap_width: int) -> None:
        vis = self.wrap_document(wrap_width)
        vis_row, _ = self.cursor_visual_pos(vis)
        r, _, e = vis[vis_row]
        is_last_slice = (vis_row + 1 == len(vis)) or (vis[vis_row + 1][0] != r)
        target = e if is_last_slice else max(0, e - 1)
        self.col = len(self.lines[r]) if self.col == target else target

    def page_up(self, wrap_width: int, page_size: int) -> None:
        for _ in range(max(1, page_size - 2)):
            self.move_up(wrap_width)

    def page_down(self, wrap_width: int, page_size: int) -> None:
        for _ in range(max(1, page_size - 2)):
            self.move_down(wrap_width)

    def current_word_prefix(self) -> Tuple[int, str]:
        line = self.lines[self.row]
        if self.col < len(line) and line[self.col].isalpha():
            return self.col, ""
        start = self.col
        while start > 0 and line[start - 1].isascii() and line[start - 1].isalpha():
            start -= 1
        if start > 0 and line[start - 1].isalpha():
            return self.col, ""
        return start, line[start : self.col]

    def word_under_cursor(self) -> str:
        line = self.lines[self.row]
        n = len(line)
        if n == 0:
            return ""
        idx = min(self.col, n - 1)
        if not line[idx].isalpha() and self.col > 0 and line[self.col - 1].isalpha():
            idx = self.col - 1
        if not line[idx].isalpha():
            return ""
        start = idx
        while start > 0 and line[start - 1].isalpha():
            start -= 1
        end = idx
        while end < n and line[end].isalpha():
            end += 1
        return line[start:end]

    def replace_range(self, start_col: int, end_col: int, text: str) -> None:
        self._snapshot(kind="replace", coalesce=False)
        line = self.lines[self.row]
        self.lines[self.row] = line[:start_col] + text + line[end_col:]
        self.col = start_col + len(text)
        self.dirty = True
