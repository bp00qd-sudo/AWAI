"""Serve one AWAI resource. No directory listing, uploads or discovery."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import ssl
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

MIB = 1 << 20
SEED = hashlib.sha256(b'AWAI-P6-v1').digest()
TEST_DIGEST = 'e4e994ed9ecbe5c437b8fa413c8c43da14a4495f5a231856cf6b37a4c32f660b'


def generate(path, count=50_000_000):
    path = Path(path)
    if path.exists():
        if path.stat().st_size == count and digest(path) == TEST_DIGEST:
            return path
        raise FileExistsError('Refusing to overwrite an unrelated file: ' + str(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    block = SEED * (MIB // len(SEED))
    with path.open('xb') as f:
        for i in range(0, count, MIB):
            f.write(block[:count-i])
    return path


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def manifests(path):
    path = Path(path)
    size = path.stat().st_size
    if not 0 < size <= 4096 * MIB:
        raise ValueError('File size must be 1 byte to 4 GiB')
    if path.name == 'awai-test.bin' and size != 50_000_000:
        raise ValueError('The reference file must have 50,000,000 bytes')
    results = {}
    whole = hashlib.sha256()
    sizes = [32*MIB, 64*MIB]
    hashes = {n: hashlib.sha256() for n in sizes}
    parts = {n: [] for n in sizes}
    with path.open('rb') as f:
        while block := f.read(MIB):
            whole.update(block)
            for n in sizes:
                hashes[n].update(block)
                if f.tell() % n == 0 or f.tell() == size:
                    parts[n].append(hashes[n].hexdigest())
                    hashes[n] = hashlib.sha256()
    if path.name == 'awai-test.bin' and whole.hexdigest() != TEST_DIGEST:
        raise ValueError('Unexpected reference digest')
    for n in sizes:
        results[n] = dict(name=path.name, size=size, sha256=whole.hexdigest(),
                          chunk_size=n, chunks=parts[n])
    results[0] = dict(name=path.name, size=size, sha256=whole.hexdigest(),
                      chunk_size=size, chunks=[whole.hexdigest()])
    return results


def make_server(path, address):
    path = Path(path).resolve(strict=True)
    original = path.stat()
    index = manifests(path)
    size = original.st_size
    etag = '"' + index[32*MIB]['sha256'] + '"'

    class Resource(BaseHTTPRequestHandler):
        def do_HEAD(self):
            self.do_GET(body=False)

        def do_GET(self, body=True):
            url = urlsplit(self.path)
            if url.path == '/manifest.json':
                width = parse_qs(url.query).get('chunk_size', ['33554432'])[0]
                if width not in ('0', '33554432', '67108864'):
                    return self.send_error(400)
                packet = json.dumps(index[int(width)], separators=(',', ':')).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(packet)))
                self.send_header('Cache-Control', 'no-store')
                self.end_headers()
                if body:
                    self.wfile.write(packet)
                return
            if url.path != '/file':
                return self.send_error(404)
            try:
                now = path.stat()
            except OSError:
                return self.send_error(410)
            if now.st_mtime_ns != original.st_mtime_ns or now.st_size != size:
                return self.send_error(409, 'Restart the server after changing the resource')
            first, last = 0, size - 1
            byte_range = self.headers.get('Range') if self.headers.get('If-Range', etag) == etag else None
            if byte_range:
                match = re.fullmatch(r'bytes=(\d{0,20})-(\d{0,20})', byte_range)
                if match and any(match.groups()):
                    a, b = match.groups()
                    if a:
                        first = int(a)
                        last = min(last, int(b)) if b else last
                    else:
                        first = max(0, size - int(b))
                else:
                    first = size
                if first > last:
                    self.send_response(416)
                    self.send_header('Content-Range', f'bytes */{size}')
                    self.send_header('Content-Length', '0')
                    self.end_headers()
                    return
            self.send_response(206 if byte_range else 200)
            if byte_range:
                self.send_header('Content-Range', f'bytes {first}-{last}/{size}')
            self.send_header('ETag', etag)
            self.send_header('Content-Type', 'application/octet-stream')
            self.send_header('Accept-Ranges', 'bytes')
            self.send_header('Content-Length', str(last - first + 1))
            self.end_headers()
            if body:
                try:
                    with path.open('rb') as f:
                        f.seek(first)
                        left = last - first + 1
                        while left:
                            data = f.read(min(left, 256*1024))
                            if not data:
                                break
                            self.wfile.write(data)
                            left -= len(data)
                except (ConnectionError, TimeoutError):
                    return

    httpd = ThreadingHTTPServer(address, Resource)
    httpd.catalog = index
    return httpd


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument('--file', type=Path)
    group.add_argument('--test', action='store_true')
    ap.add_argument('--bind', default='127.0.0.1', help='LAN IPv4 of this computer')
    ap.add_argument('--port', type=int, default=8080)
    ap.add_argument('--cert')
    ap.add_argument('--key')
    args = ap.parse_args()
    path = generate('build/lan/awai-test.bin') if args.test else args.file
    with make_server(path, (args.bind, args.port)) as httpd:
        if args.cert or args.key:
            if not (args.cert and args.key):
                ap.error('HTTPS needs both --cert and --key')
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(args.cert, args.key)
            httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)
        print(f"{'https' if args.cert else 'http'}://{args.bind}:{httpd.server_port}", flush=True)
        print(json.dumps(httpd.catalog[32*MIB], ensure_ascii=False), flush=True)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
