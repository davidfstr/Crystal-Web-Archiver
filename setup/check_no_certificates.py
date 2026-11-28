"""
Fails if a built binary distribution of Crystal contains any certificates,
such as a CA certificate bundle that a dependency vendors.

Crystal verifies HTTPS certificates using the OS certificate store
and should never distribute certificates of its own.
See crystal.download.get_ssl_context() and crystal.util.xbotocore.

Usage:
    python check_no_certificates.py <dirpath>

Looks for:
* files with a certificate-related extension, such as .pem or .crt;
* files containing a PEM-encoded certificate, whatever their extension.

Also looks inside zip archives, including zip archives appended to executables
(as py2exe does) and zip archives nested inside other zip archives.

Exits with status 0 if no certificates were found, or 1 otherwise.
"""

from collections.abc import Iterator
import io
import os
import re
import sys
import zipfile


# File extensions that typically hold certificates, certificate bundles, or keystores
_CERTIFICATE_EXTENSIONS = frozenset([
    '.pem', '.crt', '.cer', '.der',
    '.p7b', '.p7c',
    '.p12', '.pfx',
    '.jks', '.keystore',
])

# A PEM-encoded certificate: a BEGIN line, base64 content, and an END line.
# 
# Requires base64 content so that source code which merely mentions
# a PEM header, like Python's ssl.PEM_HEADER, doesn't match.
_PEM_CERTIFICATE_RE = re.compile(
    rb'-----BEGIN ((?:TRUSTED |X509 )?CERTIFICATE|PKCS7)-----'
    rb'[\r\n]+[A-Za-z0-9+/=\r\n]{64,}'
    rb'-----END \1-----'
)

_MAX_ZIP_NESTING = 3


# ------------------------------------------------------------------------------
# Main

def main(args: list[str]) -> int:
    if len(args) != 1:
        print((__doc__ or '').strip(), file=sys.stderr)
        return 2
    (dirpath,) = args
    if not os.path.isdir(dirpath):
        print(f'ERROR: Not a directory: {dirpath}', file=sys.stderr)
        return 2
    
    findings = list(_find_certificates_in_dir(dirpath))
    if len(findings) == 0:
        print(f'No certificates found in {dirpath}')
        return 0
    
    print(
        f'ERROR: Found {len(findings)} certificate file(s) in {dirpath}. '
        f'Crystal should not distribute certificates. '
        f'Remove them from the build:',
        file=sys.stderr)
    for (location, reason) in findings:
        print(f'  {location}  ({reason})', file=sys.stderr)
    return 1


def _find_certificates_in_dir(dirpath: str) -> Iterator[tuple[str, str]]:
    for (parent_dirpath, dirnames, filenames) in os.walk(dirpath):
        dirnames.sort()
        for filename in sorted(filenames):
            filepath = os.path.join(parent_dirpath, filename)
            if os.path.islink(filepath) or not os.path.isfile(filepath):
                continue
            with open(filepath, 'rb') as f:
                content = f.read()
            yield from _find_certificates_in_file(
                os.path.relpath(filepath, dirpath), filename, content, zip_nesting=0)


def _find_certificates_in_file(
        location: str,
        filename: str,
        content: bytes,
        *, zip_nesting: int,
        ) -> Iterator[tuple[str, str]]:
    extension = os.path.splitext(filename)[1].lower()
    if extension in _CERTIFICATE_EXTENSIONS:
        yield (location, f'has certificate extension {extension}')
    elif _PEM_CERTIFICATE_RE.search(content) is not None:
        yield (location, 'contains a PEM-encoded certificate')
    
    if zip_nesting < _MAX_ZIP_NESTING:
        yield from _find_certificates_in_zip(location, content, zip_nesting=zip_nesting + 1)


def _find_certificates_in_zip(
        location: str,
        content: bytes,
        *, zip_nesting: int,
        ) -> Iterator[tuple[str, str]]:
    # NOTE: zipfile also recognizes a zip archive appended to other content,
    #       such as the library archive that py2exe appends to an .exe
    content_io = io.BytesIO(content)
    if not zipfile.is_zipfile(content_io):
        return
    try:
        with zipfile.ZipFile(content_io) as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                yield from _find_certificates_in_file(
                    f'{location}!/{info.filename}',
                    os.path.basename(info.filename),
                    zf.read(info),
                    zip_nesting=zip_nesting)
    except (zipfile.BadZipFile, NotImplementedError):
        # Not really a zip archive, or uses an unsupported compression method
        return


# ------------------------------------------------------------------------------

if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
