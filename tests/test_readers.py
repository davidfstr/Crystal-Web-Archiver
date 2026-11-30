"""
Unit tests for crystal.util.readers module.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from crystal.util.bulkheads import capture_crashes_to_stderr
from crystal.util.pipes import create_selectable_pipe, Pipe, WritablePipeEnd
from crystal.util.readers import InterruptableReader, ReadableStream
from crystal.util.xos import is_windows
from crystal.util.xthreading import bg_call_later
import pytest
from typing import TypeVar


_R = TypeVar('_R')

# Long enough to be reliable on slow CI runners
_TIMEOUT = 5.0


class TestInterruptableReader:
    """Tests for the InterruptableReader class."""
    
    def test_given_multiple_lines_arrive_together_when_readline_then_returns_each_line_without_waiting_for_more_data(self) -> None:
        # NOTE: Regression test for a hang in the parallel test runner,
        #       where a worker wrote "OK\n" and then "test>\n" in quick succession
        #       but the reader returned "test>\n" only after more data arrived
        with _source_pipe() as (source, source_writer), _interrupt_pipe() as interrupt_pipe:
            reader = InterruptableReader(source, interrupt_pipe.readable_end)
            
            # Write lines together, then write nothing more (but don't close)
            source_writer.write(b'OK\ntest>\n')
            
            assert 'OK\n' == _call_with_timeout(reader.readline)
            assert 'test>\n' == _call_with_timeout(reader.readline)
    
    def test_given_lines_arrive_in_fragments_when_readline_then_returns_complete_lines(self) -> None:
        with _source_pipe() as (source, source_writer), _interrupt_pipe() as interrupt_pipe:
            reader = InterruptableReader(source, interrupt_pipe.readable_end)
            
            source_writer.write(b'hel')
            source_writer.write(b'lo\nwor')
            assert 'hello\n' == _call_with_timeout(reader.readline)
            
            source_writer.write(b'ld\n')
            assert 'world\n' == _call_with_timeout(reader.readline)
    
    def test_given_multibyte_character_split_across_writes_when_readline_then_decodes_character(self) -> None:
        with _source_pipe() as (source, source_writer), _interrupt_pipe() as interrupt_pipe:
            reader = InterruptableReader(source, interrupt_pipe.readable_end)
            
            data = '✓ OK\n'.encode('utf-8')
            source_writer.write(data[:1])
            source_writer.write(data[1:])
            assert '✓ OK\n' == _call_with_timeout(reader.readline)
    
    def test_given_crlf_line_endings_when_readline_then_returns_lf_line_endings(self) -> None:
        with _source_pipe() as (source, source_writer), _interrupt_pipe() as interrupt_pipe:
            reader = InterruptableReader(source, interrupt_pipe.readable_end)
            
            source_writer.write(b'hello\r\nworld\r\n')
            assert 'hello\n' == _call_with_timeout(reader.readline)
            assert 'world\n' == _call_with_timeout(reader.readline)
    
    def test_given_source_closed_when_readline_then_returns_final_partial_line_and_then_empty_string(self) -> None:
        with _source_pipe() as (source, source_writer), _interrupt_pipe() as interrupt_pipe:
            reader = InterruptableReader(source, interrupt_pipe.readable_end)
            
            source_writer.write(b'line\npartial')
            source_writer.close()
            assert 'line\n' == _call_with_timeout(reader.readline)
            assert 'partial' == _call_with_timeout(reader.readline)
            assert '' == _call_with_timeout(reader.readline)
            assert '' == _call_with_timeout(reader.readline)
    
    def test_when_interrupt_pipe_written_while_waiting_then_readline_raises_interrupted_error_until_interrupt_cleared(self) -> None:
        with _source_pipe() as (source, source_writer), _interrupt_pipe() as interrupt_pipe:
            reader = InterruptableReader(source, interrupt_pipe.readable_end)
            
            interrupt_pipe.writable_end.write(b'\x00')
            with pytest.raises(InterruptedError):
                _call_with_timeout(reader.readline)
            with pytest.raises(InterruptedError):
                _call_with_timeout(reader.readline)
            
            reader.clear_interrupt()
            source_writer.write(b'after\n')
            assert 'after\n' == _call_with_timeout(reader.readline)


# === Utility ===

@contextmanager
def _source_pipe() -> Iterator[tuple[ReadableStream, WritablePipeEnd]]:
    """
    Creates a selectable pipe whose readable end is (on Unix) a buffered
    text stream, like the stdout of a subprocess.Popen(..., text=True).
    """
    pipe = create_selectable_pipe()
    source: ReadableStream
    if is_windows():
        # On Windows the pipe is a socket, which can't be opened as a file
        source = _SocketSource(pipe)
    else:
        source = open(pipe.readable_end.fileno(), 'r', encoding='utf-8', closefd=False)
    try:
        yield (source, pipe.writable_end)
    finally:
        source.close()
        pipe.readable_end.close()
        try:
            pipe.writable_end.close()
        except OSError:
            pass  # already closed


class _SocketSource:  # implements ReadableStream
    encoding = 'utf-8'
    
    def __init__(self, pipe: Pipe) -> None:
        self._pipe = pipe
    
    def readline(self) -> str:
        raise NotImplementedError()
    
    def fileno(self) -> int:
        return self._pipe.readable_end.fileno()
    
    def close(self) -> None:
        pass


@contextmanager
def _interrupt_pipe() -> Iterator[Pipe]:
    pipe = create_selectable_pipe()
    try:
        yield pipe
    finally:
        pipe.readable_end.close()
        pipe.writable_end.close()


def _call_with_timeout(func: Callable[[], _R]) -> _R:
    """
    Calls func on a background thread, failing if it does not return in time.
    
    NOTE: If func times out then its thread is leaked, as a daemon thread.
    """
    result: list[_R] = []
    exception: list[BaseException] = []
    @capture_crashes_to_stderr
    def run() -> None:
        try:
            result.append(func())
        except BaseException as e:
            exception.append(e)
    thread = bg_call_later(run, name='test_readers._call_with_timeout', daemon=True)
    thread.join(_TIMEOUT)
    if thread.is_alive():
        raise AssertionError(f'Timed out after {_TIMEOUT}s waiting for {func!r}')
    if exception:
        raise exception[0]
    return result[0]
