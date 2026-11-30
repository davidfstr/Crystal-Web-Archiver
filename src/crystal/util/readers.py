from crystal.util.pipes import ReadablePipeEnd
from crystal.util.xos import is_windows
import os
import selectors
import socket
from typing import Protocol


class ReadableStream(Protocol):
    """Protocol for a readable text stream with fileno() support."""
    def readline(self) -> str: ...
    def fileno(self) -> int: ...
    def close(self) -> None: ...


class InterruptableReader:  # implements ReadableStream
    """
    A wrapper around a text stream which enforces that every I/O operation 
    is performed in an interruptable manner.
    
    This reader monitors an interrupt pipe and raises InterruptedError when
    the interrupt signal is received.
    
    This reader reads directly from the file descriptor of the source stream
    and buffers data itself, bypassing any buffer of the source stream.
    Therefore no other reader should read from the source stream
    while this reader is in use.
    """
    _READ_SIZE = 65536
    
    def __init__(self,
            source: ReadableStream,
            interrupt_read_pipe: 'ReadablePipeEnd',
            ) -> None:
        self.source = source
        self.interrupt_read_pipe = interrupt_read_pipe
        self._interrupted = False
        self._encoding = getattr(source, 'encoding', None) or 'utf-8'
        self._errors = getattr(source, 'errors', None) or 'strict'
        self._buffer = bytearray()
        self._eof = False
    
    def clear_interrupt(self) -> None:
        self._interrupted = False
    
    # === ReadableStream ===
    
    def readline(self) -> str:
        """
        Reads a line from the underlying text stream.
        
        Returns '' at EOF.
        
        Raises:
        * InterruptedError -- if the read was interrupted.
        """
        while True:
            if self._interrupted:
                raise InterruptedError()
            
            # Return a complete line if one is already buffered.
            # 
            # NOTE: Must check the buffer before waiting on the file descriptor,
            #       because select() does not know about buffered data.
            #       If lines were buffered in a stream rather than read from the
            #       file descriptor directly then a buffered line would not be
            #       returned until more data arrived, which may be never.
            newline_index = self._buffer.find(b'\n')
            if newline_index != -1:
                line_bytes = bytes(self._buffer[:newline_index + 1])
                del self._buffer[:newline_index + 1]
                return self._decode(line_bytes)
            if self._eof:
                # Return the final partial line, if any, or '' if none
                line_bytes = bytes(self._buffer)
                self._buffer.clear()
                return self._decode(line_bytes)
            
            # Wait for either the source or interrupt pipe to become readable
            with selectors.DefaultSelector() as fileobjs:
                fileobjs.register(self.source.fileno(), selectors.EVENT_READ)
                fileobjs.register(self.interrupt_read_pipe.fileno(), selectors.EVENT_READ)
                events = fileobjs.select(timeout=None)
                
                for (key, _) in events:
                    if key.fd == self.interrupt_read_pipe.fileno():
                        self.interrupt_read_pipe.read(1)
                        self._interrupted = True
                        raise InterruptedError()
            
            # Read whatever data is available, without blocking
            chunk = _read_available(self.source.fileno(), self._READ_SIZE)
            if len(chunk) == 0:
                self._eof = True
            else:
                self._buffer += chunk
    
    def fileno(self) -> int:
        """Return the file descriptor of the underlying source stream."""
        return self.source.fileno()
    
    def close(self) -> None:
        self.source.close()
    
    # === Utility ===
    
    def _decode(self, line_bytes: bytes) -> str:
        # Translate newlines like a text stream in universal newlines mode does
        return (
            line_bytes.decode(self._encoding, self._errors)
            .replace('\r\n', '\n')
        )


def _read_available(fd: int, size: int) -> bytes:
    """
    Reads up to size bytes from a file descriptor that select() reported as readable.
    """
    if is_windows():
        # On Windows, select() only supports sockets,
        # so a file descriptor that select() reported as readable is a socket
        sock = socket.socket(fileno=fd)
        try:
            return sock.recv(size)
        finally:
            sock.detach()  # don't close fd
    else:
        return os.read(fd, size)


class TeeReader:  # implements ReadableStream
    """
    A wrapper around a text stream that copies everything read to a log file.
    Similar to the Unix 'tee' command.
    """
    def __init__(self,
            source: ReadableStream,
            log_file_path: str,
            ) -> None:
        log_file = open(log_file_path, 'w', encoding='utf-8')
        
        self.source = source
        self.log_file = log_file
    
    # === ReadableStream ===
    
    def readline(self) -> str:
        """
        Reads a line from the underlying text stream and copies it to the log file.
        """
        line = self.source.readline()
        
        if line:
            self.log_file.write(line)
            self.log_file.flush()
        
        return line
    
    def fileno(self) -> int:
        """Return the file descriptor of the underlying source stream."""
        return self.source.fileno()
    
    def close(self) -> None:
        self.source.close()
        try:
            # NOTE: May raise `OSError: [Errno 9] Bad file descriptor` if
            #       log_file has never been read from.
            self.log_file.close()
        except Exception:
            pass
