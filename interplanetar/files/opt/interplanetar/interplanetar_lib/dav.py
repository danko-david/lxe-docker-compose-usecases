# WebDAV (IPFS_DAV): /ipfs/<CID>/... and /ipns/<name>/... read-only, /mfs/... the node's MFS,
# writable with IPFS_DAV=true,rw. Class 1 WebDAV, and with rw a LOCK that locks nothing (Finder
# and Windows mount read-only without one). Listens on 127.0.0.1:15082; nginx (front.py) serves
# it on the port of IPFS_DAV (5082 by default), checks the passwords of IPFS_WEB_AUTHS and hands
# requests on with the API token, which is required here. The node is reached only through
# KuboStore, which the tests replace.

import email.utils
import io
import http.server
import mimetypes
import re
import socketserver
import tempfile
import threading
import time
import urllib.parse
import uuid
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

from . import front, kubo, state

CHUNK = 256 * 1024
MAX_XML_BODY = 1024 * 1024
NOT_FOUND_RE = re.compile(r'does not exist|no link named|not found|could not resolve|no such', re.I)


class DavError(Exception):
	def __init__(self, status, message):
		super().__init__(message)
		self.status = status


class NotFound(DavError):
	def __init__(self, message):
		super().__init__(404, message)


class Loc:
	"""Where a WebDAV path points. kind: root, ipfs_root, ipns_root (the listings made up here),
	ipfs, ipns (path /ipfs/... or /ipns/...), mfs (path is the MFS path)."""

	def __init__(self, kind, path, href):
		self.kind = kind
		self.path = path
		self.href = href

	@property
	def virtual(self):
		return self.kind in ('root', 'ipfs_root', 'ipns_root')


class KuboStore:
	"""What the WebDAV server needs from the node, through the Kubo API. An IPNS name is resolved
	once a minute at most, so a listing and the reads after it see the same version."""

	RESOLVE_CACHE = 60

	def __init__(self):
		self.resolved = {}
		self.lock = threading.Lock()

	@staticmethod
	def error(e):
		return NotFound(str(e)) if NOT_FOUND_RE.search(str(e)) else DavError(502, str(e))

	def call(self, *args, **opts):
		try:
			return kubo.call(*args, **opts)
		except kubo.KuboError as e:
			raise self.error(e)

	def target(self, loc):
		"""The path Kubo takes: the MFS path, /ipfs/..., or /ipns/... resolved into /ipfs/...."""
		if loc.kind != 'ipns':
			return loc.path
		name, _, rest = loc.path[len('/ipns/'):].partition('/')
		now = time.time()
		with self.lock:
			hit = self.resolved.get(name)
		if not hit or hit[1] < now:
			hit = (self.call('name/resolve', '/ipns/' + name, recursive=True, timeout=120)['Path'], now + self.RESOLVE_CACHE)
			with self.lock:
				self.resolved[name] = hit
		return hit[0] + ('/' + rest if rest else '')

	def stat(self, loc):
		st = self.call('files/stat', self.target(loc), timeout=120)
		return {'dir': st['Type'] == 'directory', 'size': st.get('Size') or 0, 'cid': st['Hash']}

	def list(self, loc):
		if loc.kind == 'mfs':
			try:
				links = kubo.ls(loc.path)
			except kubo.KuboError as e:
				raise self.error(e)
		else:
			answer = self.call('ls', self.target(loc), resolve_type=True, size=True, timeout=600)
			links = ((answer or {}).get('Objects') or [{}])[0].get('Links') or []
		return [{'name': link['Name'], 'dir': link['Type'] == 1, 'size': link.get('Size') or 0, 'cid': link['Hash']} for link in links]

	def read(self, loc, offset, length):
		"""The bytes from offset, length of them, as an iterator of chunks."""
		try:
			if loc.kind == 'mfs':
				resp = kubo.request('files/read', loc.path, offset=offset, count=length, timeout=3600)
			else:
				resp = kubo.request('cat', self.target(loc), offset=offset, length=length, timeout=3600)
		except kubo.KuboError as e:
			raise self.error(e)

		def chunks():
			try:
				while True:
					chunk = resp.read(CHUNK)
					if not chunk:
						return
					yield chunk
			finally:
				resp.close()
		return chunks()

	def keys(self):
		return [k['Id'] for k in self.call('key/list')['Keys']]

	def write(self, loc, fileobj, size):
		try:
			kubo.write_file(loc.path, fileobj, size)
		except kubo.KuboError as e:
			raise self.error(e)

	def mkdir(self, loc):
		self.call('files/mkdir', loc.path)

	def rm(self, loc):
		self.call('files/rm', loc.path, recursive=True, force=True)

	def mv(self, src, dst):
		self.call('files/mv', src.path, dst.path)

	def cp(self, src, dst):
		self.call('files/cp', self.target(src), dst.path, timeout=3600)


def parent(loc):
	head, _, _ = loc.href.rpartition('/')
	return Loc('mfs', loc.path.rpartition('/')[0] or '/', head or '/')


def href_of(href, is_dir):
	quoted = urllib.parse.quote(href)
	return quoted + '/' if is_dir and quoted != '/' else quoted


def http_date(t):
	return email.utils.formatdate(t, usegmt=True)


def multistatus(items, modified):
	"""items: [(href, {'dir', 'size', 'cid'})]; every property for each, whatever was asked."""
	out = ['<?xml version="1.0" encoding="utf-8"?>\n<D:multistatus xmlns:D="DAV:">']
	created = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(modified))
	for href, item in items:
		props = ['<D:displayname>%s</D:displayname>' % escape(href.rstrip('/').rpartition('/')[2])]
		if item['dir']:
			props.append('<D:resourcetype><D:collection/></D:resourcetype>')
		else:
			props.append('<D:resourcetype/>')
			props.append('<D:getcontentlength>%d</D:getcontentlength>' % item.get('size', 0))
			props.append('<D:getcontenttype>%s</D:getcontenttype>' % escape(mimetypes.guess_type(href)[0] or 'application/octet-stream'))
		if item.get('cid'):
			props.append('<D:getetag>"%s"</D:getetag>' % item['cid'])
		props.append('<D:getlastmodified>%s</D:getlastmodified>' % http_date(modified))
		props.append('<D:creationdate>%s</D:creationdate>' % created)
		out.append('<D:response><D:href>%s</D:href><D:propstat><D:prop>%s</D:prop><D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response>'
			% (escape(href_of(href, item['dir'])), ''.join(props)))
	out.append('</D:multistatus>\n')
	return '\n'.join(out).encode()


def parse_range(header, size):
	"""(start, length) of a single "bytes=" range, None for the whole file (no range, several,
	or one that does not parse); raises DavError 416 for one outside the file."""
	m = re.fullmatch(r'\s*bytes\s*=\s*(\d*)\s*-\s*(\d*)\s*', header or '')
	if not m or not size or (not m.group(1) and not m.group(2)):
		return None
	if m.group(1):
		start = int(m.group(1))
		end = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
	else:
		start = max(0, size - int(m.group(2)))
		end = size - 1
	if start >= size or end < start:
		raise DavError(416, 'The range %s is outside the %d bytes of the file' % (header, size))
	return start, end - start + 1


class Handler(http.server.BaseHTTPRequestHandler):
	protocol_version = 'HTTP/1.1'
	server_version = 'interplanetar-dav'
	# a connection that sends nothing for this long is closed (StreamRequestHandler sets it on the socket)
	timeout = 300

	def log_message(self, fmt, *args):
		pass

	# --- answers ----------------------------------------------------------------------------

	def send(self, status, body=b'', ctype='text/plain; charset=utf-8', headers=None):
		self.send_response(status)
		for k, v in (headers or {}).items():
			self.send_header(k, v)
		if status not in (204, 304):
			self.send_header('Content-Type', ctype)
			self.send_header('Content-Length', str(len(body)))
		if self.close_connection:
			self.send_header('Connection', 'close')
		self.end_headers()
		if self.command != 'HEAD' and status not in (204, 304):
			self.wfile.write(body)

	def send_text(self, status, text, headers=None):
		self.send(status, (text + '\n').encode(), headers=headers)

	def body_xml(self):
		length = int(self.headers.get('Content-Length') or 0)
		if length > MAX_XML_BODY:
			raise DavError(413, 'The request has %d bytes, at most %d are taken here' % (length, MAX_XML_BODY))
		return self.rfile.read(length) if length else b''

	# --- dispatch ---------------------------------------------------------------------------

	def dispatch(self):
		dav = self.server.dav
		cfg = self.server.cfg
		self.body_read = False
		if not dav.auth.check(self.headers):
			self.close_connection = True
			return self.send_text(403, 'Only through the WebDAV port of IPFS_DAV (nginx)')
		self.headers_sent = False
		try:
			loc = dav.locate(self.path, cfg)
			if self.command != 'OPTIONS' and not dav.node.online:
				raise DavError(503, 'The IPFS node is not running at the moment: see the kubo log (GET /api/logs/kubo on port 5080)')
			getattr(self, 'dav_' + self.command.lower())(loc, cfg)
		except DavError as e:
			self.fail(e.status, str(e))
		except (BrokenPipeError, ConnectionResetError):
			self.close_connection = True
		except Exception as e:
			dav.log.error('%s %s failed: %r' % (self.command, self.path, e))
			self.fail(500, '%s %s failed: %r, see the dav log' % (self.command, self.path, e))

	def fail(self, status, message):
		"""An error answer; the connection is closed after it, as the body may be unread."""
		self.close_connection = True
		if self.headers_sent:
			return
		headers = {'Content-Range': 'bytes */%d' % self.size} if status == 416 else None
		self.send_text(status, message, headers)

	def send_response(self, code, message=None):
		self.headers_sent = True
		super().send_response(code, message)

	def info(self, loc):
		if loc.virtual:
			return {'dir': True}
		return self.server.dav.store.stat(loc)

	def exists(self, loc):
		try:
			return self.info(loc)
		except NotFound:
			return None

	def children(self, loc, cfg):
		if loc.kind == 'root':
			return [{'name': n, 'dir': True} for n in ('ipfs', 'ipns', 'mfs') if n != 'mfs' or cfg['mfs']]
		if loc.kind == 'ipfs_root':
			return []
		if loc.kind == 'ipns_root':
			return [{'name': k, 'dir': True} for k in self.server.dav.store.keys()]
		return self.server.dav.store.list(loc)

	def writable(self, loc, cfg):
		if loc.kind in ('ipfs', 'ipns', 'ipfs_root', 'ipns_root'):
			raise DavError(403, '%s is content addressed and does not change: copy it into /mfs to change it' % loc.href)
		if loc.kind == 'root':
			raise DavError(403, 'The WebDAV root holds only /ipfs, /ipns and /mfs')
		if not cfg['write']:
			raise DavError(403, 'The WebDAV interface is read-only: IPFS_DAV=true,rw makes /mfs writable')

	def parent_dir(self, loc):
		p = parent(loc)
		info = self.exists(p)
		if not info or not info['dir']:
			raise DavError(409, 'The directory %s does not exist: make it first (MKCOL)' % p.href)

	# --- the methods ------------------------------------------------------------------------

	def dav_options(self, loc, cfg):
		self.send(200, headers={'DAV': '1, 2' if cfg['write'] else '1', 'MS-Author-Via': 'DAV',
			'Allow': ', '.join(m for m in METHODS if cfg['write'] or m not in WRITE_METHODS)})

	def dav_propfind(self, loc, cfg):
		self.body_xml()
		depth = self.headers.get('Depth', '1').strip().lower()
		if depth not in ('0', '1'):
			raise DavError(403, 'Depth: %s is not served: ask with Depth: 0 or 1' % depth)
		me = self.info(loc)
		items = [(loc.href, me)]
		if depth == '1' and me['dir']:
			base = '' if loc.href == '/' else loc.href
			items += [(base + '/' + c['name'], c) for c in self.children(loc, cfg)]
		self.send(207, multistatus(items, self.server.dav.started), 'application/xml; charset=utf-8')

	def dav_head(self, loc, cfg):
		self.dav_get(loc, cfg)

	def dav_get(self, loc, cfg):
		info = self.info(loc)
		if info['dir']:
			names = [c['name'] + ('/' if c['dir'] else '') for c in self.children(loc, cfg)]
			return self.send(200, ''.join(n + '\n' for n in names).encode())
		size = info['size']
		etag = '"%s"' % info['cid']
		headers = {'ETag': etag, 'Last-Modified': http_date(self.server.dav.started), 'Accept-Ranges': 'bytes'}
		if self.headers.get('If-None-Match') == etag:
			return self.send(304, headers=headers)
		self.size = size
		part = parse_range(self.headers.get('Range'), size)
		start, length = part or (0, size)
		if part:
			headers['Content-Range'] = 'bytes %d-%d/%d' % (start, start + length - 1, size)
		self.send_response(206 if part else 200)
		for k, v in headers.items():
			self.send_header(k, v)
		self.send_header('Content-Type', mimetypes.guess_type(loc.href)[0] or 'application/octet-stream')
		self.send_header('Content-Length', str(length))
		self.end_headers()
		if self.command == 'HEAD' or not length:
			return
		sent = 0
		for chunk in self.server.dav.store.read(loc, start, length):
			chunk = chunk[:length - sent]
			self.wfile.write(chunk)
			sent += len(chunk)
			if sent >= length:
				break
		if sent < length:
			self.close_connection = True
			self.server.dav.log.error('%s ended after %d of %d bytes' % (loc.href, sent, length))

	def request_body(self):
		"""(file object, size) of a PUT: Content-Length, or chunked spooled into a temporary file."""
		if 'chunked' in (self.headers.get('Transfer-Encoding') or '').lower():
			spool = tempfile.TemporaryFile(dir=state.home('dav', 'tmp'))
			while True:
				line = self.rfile.readline(1024)
				try:
					n = int(line.split(b';')[0].strip(), 16)
				except ValueError:
					raise DavError(400, 'The chunked body is broken: a chunk size line is "%s"' % line[:40].decode('latin-1').strip())
				if n == 0:
					while self.rfile.readline(1024).strip():
						pass
					break
				while n:
					data = self.rfile.read(min(n, CHUNK))
					if not data:
						raise DavError(400, 'The chunked body ended early')
					spool.write(data)
					n -= len(data)
				self.rfile.readline(16)
			size = spool.tell()
			spool.seek(0)
			return spool, size
		return self.rfile, int(self.headers.get('Content-Length') or 0)

	def dav_put(self, loc, cfg):
		self.writable(loc, cfg)
		if loc.path == '/':
			raise DavError(405, '/mfs is a directory')
		self.parent_dir(loc)
		before = self.exists(loc)
		if before and before['dir']:
			raise DavError(405, '%s is a directory' % loc.href)
		fileobj, size = self.request_body()
		try:
			self.server.dav.store.write(loc, fileobj, size)
		finally:
			if fileobj is not self.rfile:
				fileobj.close()
		self.send(204 if before else 201)

	def dav_mkcol(self, loc, cfg):
		self.writable(loc, cfg)
		if int(self.headers.get('Content-Length') or 0) or self.headers.get('Transfer-Encoding'):
			raise DavError(415, 'MKCOL takes no body')
		if self.exists(loc):
			raise DavError(405, '%s is there already' % loc.href)
		self.parent_dir(loc)
		self.server.dav.store.mkdir(loc)
		self.send(201)

	def dav_delete(self, loc, cfg):
		self.writable(loc, cfg)
		if loc.path == '/':
			raise DavError(403, 'The MFS root can not be removed')
		if not self.exists(loc):
			raise NotFound('%s is not there' % loc.href)
		self.server.dav.store.rm(loc)
		self.send(204)

	def dav_copy(self, loc, cfg, move=False):
		raw = self.headers.get('Destination')
		if not raw:
			raise DavError(400, '%s needs a Destination header' % self.command)
		dest = self.server.dav.locate(urllib.parse.urlsplit(raw).path, cfg)
		self.writable(dest, cfg)
		if move:
			self.writable(loc, cfg)
			if loc.path == '/':
				raise DavError(403, 'The MFS root can not be moved')
		if loc.virtual:
			raise DavError(403, '%s can not be copied' % loc.href)
		if dest.path == '/':
			raise DavError(403, 'The MFS root can not be replaced')
		if dest.href == loc.href or (loc.kind == 'mfs' and dest.path.startswith(loc.path.rstrip('/') + '/')):
			raise DavError(403, '%s can not go to %s, into itself' % (loc.href, dest.href))
		if not self.exists(loc):
			raise NotFound('%s is not there' % loc.href)
		self.parent_dir(dest)
		there = self.exists(dest)
		if there and (self.headers.get('Overwrite') or 'T').strip().upper() == 'F':
			raise DavError(412, '%s is there already and Overwrite is F' % dest.href)
		store = self.server.dav.store
		if there:
			store.rm(dest)
		(store.mv if move else store.cp)(loc, dest)
		self.send(204 if there else 201)

	def dav_move(self, loc, cfg):
		self.dav_copy(loc, cfg, move=True)

	def dav_proppatch(self, loc, cfg):
		"""Properties are not kept: each one sent is answered as set, which is what Windows needs
		after it writes a file."""
		self.writable(loc, cfg)
		body = self.body_xml()
		if not self.exists(loc):
			raise NotFound('%s is not there' % loc.href)
		try:
			root = ET.fromstring(body) if body else None
		except ET.ParseError as e:
			raise DavError(400, 'The PROPPATCH body is not XML: %s' % e)
		names = [child.tag for prop in (root.iter('{DAV:}prop') if root is not None else []) for child in prop]
		props = []
		for i, tag in enumerate(names):
			ns, _, local = tag[1:].partition('}') if tag.startswith('{') else ('', '', tag)
			props.append('<p%d:%s xmlns:p%d="%s"/>' % (i, local, i, escape(ns, {'"': '&quot;'})))
		xml = ('<?xml version="1.0" encoding="utf-8"?>\n<D:multistatus xmlns:D="DAV:"><D:response><D:href>%s</D:href>'
			'<D:propstat><D:prop>%s</D:prop><D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response></D:multistatus>\n'
			% (escape(href_of(loc.href, False)), ''.join(props)))
		self.send(207, xml.encode(), 'application/xml; charset=utf-8')

	def dav_lock(self, loc, cfg):
		"""A lock that locks nothing: the token is made up and every request is let through."""
		self.writable(loc, cfg)
		self.body_xml()
		status = 200
		if not self.exists(loc):
			self.parent_dir(loc)
			self.server.dav.store.write(loc, io.BytesIO(), 0)
			status = 201
		token = self.headers.get('If', '').strip('()<> ') or 'opaquelocktoken:' + str(uuid.uuid4())
		timeout = self.headers.get('Timeout') or 'Second-3600'
		xml = ('<?xml version="1.0" encoding="utf-8"?>\n<D:prop xmlns:D="DAV:"><D:lockdiscovery><D:activelock>'
			'<D:locktype><D:write/></D:locktype><D:lockscope><D:exclusive/></D:lockscope><D:depth>infinity</D:depth>'
			'<D:timeout>%s</D:timeout><D:locktoken><D:href>%s</D:href></D:locktoken><D:lockroot><D:href>%s</D:href></D:lockroot>'
			'</D:activelock></D:lockdiscovery></D:prop>\n' % (escape(timeout), escape(token), escape(href_of(loc.href, False))))
		self.send(status, xml.encode(), 'application/xml; charset=utf-8', {'Lock-Token': '<%s>' % token})

	def dav_unlock(self, loc, cfg):
		self.writable(loc, cfg)
		self.send(204)


METHODS = ['OPTIONS', 'PROPFIND', 'GET', 'HEAD', 'PUT', 'MKCOL', 'DELETE', 'COPY', 'MOVE', 'PROPPATCH', 'LOCK', 'UNLOCK']
WRITE_METHODS = ('PUT', 'MKCOL', 'DELETE', 'COPY', 'MOVE', 'PROPPATCH', 'LOCK', 'UNLOCK')
for _method in METHODS:
	setattr(Handler, 'do_' + _method, Handler.dispatch)


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
	daemon_threads = True
	allow_reuse_address = True


class Dav:
	"""Starts, stops and restarts the WebDAV server as IPFS_DAV says."""

	def __init__(self, settings, node, auth, store=None, host='127.0.0.1', port=front.DAV_INTERNAL_PORT):
		self.settings = settings
		self.node = node
		self.store = store or KuboStore()
		self.auth = auth
		self.host = host
		self.internal_port = port
		self.log = state.Log('dav')
		self.lock = threading.Lock()
		self.server = None
		self.cfg = None
		self.error = None
		self.started = time.time()

	def locate(self, raw, cfg):
		path = urllib.parse.unquote(urllib.parse.urlsplit(raw).path)
		parts = [p for p in path.split('/') if p]
		if any(p in ('.', '..') for p in parts):
			raise DavError(400, 'The path %s has . or .. in it' % path)
		href = '/' + '/'.join(parts)
		if not parts:
			return Loc('root', None, '/')
		top, rest = parts[0], parts[1:]
		if top in ('ipfs', 'ipns'):
			return Loc(top + '_root', None, href) if not rest else Loc(top, href, href)
		if top == 'mfs' and cfg['mfs']:
			return Loc('mfs', '/' + '/'.join(rest), href)
		raise NotFound('There is no %s here: the WebDAV root has /ipfs, /ipns%s' % (href, ' and /mfs' if cfg['mfs'] else ' (/mfs is off: IPFS_DAV has nomfs)'))

	def apply(self, *_):
		cfg = self.settings.get('IPFS_DAV')
		with self.lock:
			if cfg == self.cfg and (self.server or not cfg):
				return
			if self.server:
				self.server.shutdown()
				self.server.server_close()
				self.server = None
				self.log.info('WebDAV stopped')
			self.cfg = cfg
			self.error = None
			if not cfg:
				return
			try:
				server = Server((self.host, self.internal_port), Handler)
			except OSError as e:
				self.error = 'Can not listen on %s:%d for WebDAV inside the container: %s. Is another interplanetar running in this container?' % (self.host, self.internal_port, e)
				self.log.error(self.error)
				return
			server.dav = self
			server.cfg = cfg
			self.server = server
			threading.Thread(target=server.serve_forever, args=(0.2,), daemon=True).start()
			self.log.info('WebDAV for port %d: /ipfs, /ipns read-only, %s' % (cfg['port'], self.mfs_mode(cfg)))

	def port(self):
		"""The port the Python server listens on, inside the container."""
		return self.server.server_address[1] if self.server else None

	@staticmethod
	def mfs_mode(cfg):
		if not cfg['mfs']:
			return '/mfs off'
		return '/mfs read-write' if cfg['write'] else '/mfs read-only'

	def status(self):
		cfg = self.cfg
		return {'enabled': bool(cfg), 'listening': bool(self.server), 'port': cfg['port'] if cfg else None,
			'mfs': (self.mfs_mode(cfg) if cfg else None), 'error': self.error}
