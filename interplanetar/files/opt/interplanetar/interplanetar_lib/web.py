# The web interface and the HTTP API, on 127.0.0.1:15080 behind nginx (front.py), which serves
# them on port 5080. The pages (www/) only use the API, so what the page does can be done with
# curl, and each page shows how. nginx checks the passwords of IPFS_WEB_AUTHS and hands each
# request on with the token of $IPFS_PATH/lxe-interplanetar/settings/api_token; scripts inside
# the container send that token themselves (interplanetar api ...). A request without it is
# refused.

import hmac
import http.server
import json
import mimetypes
import os
import re
import secrets
import select
import socket
import socketserver
import threading
import urllib.parse

from . import front, kubo, settings as S, state

WWW = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'www')
PORT = front.WEB_INTERNAL_PORT
MAX_BODY = 1024 * 1024


class ApiError(Exception):
	def __init__(self, status, message):
		super().__init__(message)
		self.status = status


def token_path():
	"""Makes no directory: interplanetar api, which may run as root, only reads the token."""
	return os.path.join(state.ipfs_path(), 'lxe-interplanetar', 'settings', 'api_token')


def ensure_token():
	state.home('settings')
	p = token_path()
	if not os.path.exists(p):
		fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
		with os.fdopen(fd, 'w') as f:
			f.write(secrets.token_hex(32))
	with open(p) as f:
		return f.read().strip()


class Auth:
	"""Lets through what carries the API token: nginx, after it checked the password, and the
	scripts of the container."""

	def __init__(self, token):
		self.token = token.encode()

	def check(self, headers):
		return hmac.compare_digest(headers.get('X-Interplanetar-Token', '').encode('utf-8', 'replace'), self.token)


def setting_view(settings, s):
	value = settings.raw(s['key'])
	if s['key'] == 'IPFS_WEB_AUTHS':
		value = ','.join(e.split(':', 1)[0] + ':***' for e in S.entries(value))
	return {'key': s['key'], 'title': s['title'], 'help': s['help'], 'editable': s['editable'], 'restart': s['restart'],
		'separator': s['separator'], 'fields': s['fields'], 'example': s['example'], 'default': s['default'],
		'value': value, 'error': settings.errors.get(s['key'])}


class Handler(http.server.BaseHTTPRequestHandler):
	app = None
	auth = None
	protocol_version = 'HTTP/1.1'
	server_version = 'interplanetar'
	# a connection that sends nothing for this long is closed (StreamRequestHandler sets it on the socket)
	timeout = 300

	def log_message(self, fmt, *args):
		pass

	# --- answers ----------------------------------------------------------------------------

	def send_json(self, data, status=200):
		body = json.dumps(data, indent=1).encode()
		self.send_response(status)
		self.send_header('Content-Type', 'application/json')
		self.send_header('Content-Length', str(len(body)))
		self.send_header('Cache-Control', 'no-store')
		self.end_headers()
		self.wfile.write(body)

	def send_file(self, path):
		with open(path, 'rb') as f:
			body = f.read()
		self.send_response(200)
		self.send_header('Content-Type', mimetypes.guess_type(path)[0] or 'application/octet-stream')
		self.send_header('Content-Length', str(len(body)))
		self.send_header('Cache-Control', 'no-cache')
		self.end_headers()
		self.wfile.write(body)

	def body(self):
		length = int(self.headers.get('Content-Length') or 0)
		if length > MAX_BODY:
			raise ApiError(413, 'The request has %d bytes, at most %d are taken here' % (length, MAX_BODY))
		return self.rfile.read(length).decode('utf-8') if length else ''

	def value_body(self):
		"""A value sent as JSON {"value": ...} or as the plain body."""
		raw = self.body()
		if 'json' in (self.headers.get('Content-Type') or ''):
			try:
				return str(json.loads(raw)['value'])
			except (ValueError, KeyError, TypeError):
				raise ApiError(400, 'The JSON body has no "value": send {"value": "..."} or the value as plain text')
		return raw

	# --- dispatch ---------------------------------------------------------------------------

	def do_GET(self):
		self.dispatch('GET')

	def do_POST(self):
		self.dispatch('POST')

	def do_PUT(self):
		self.dispatch('PUT')

	def do_DELETE(self):
		self.dispatch('DELETE')

	def dispatch(self, method):
		try:
			self.answer(method)
		except (BrokenPipeError, ConnectionResetError):
			self.close_connection = True  # the client is gone (a cancelled action)

	def answer(self, method):
		url = urllib.parse.urlsplit(self.path)
		self.query = {k: v[-1] for k, v in urllib.parse.parse_qs(url.query, keep_blank_values=True).items()}
		if not self.auth.check(self.headers):
			self.close_connection = True
			return self.send_json({'error': 'Only through port %d (nginx), or with the token of %s (interplanetar api)' % (front.WEB_PORT, token_path())}, 403)
		try:
			if not url.path.startswith('/api/'):
				return self.static(url.path)
			for m, pattern, fn in ROUTES:
				match = re.fullmatch(pattern, url.path)
				if match and m == method:
					result = fn(self, *[urllib.parse.unquote(g) for g in match.groups()])
					if result is not None:
						self.send_json(result)
					return
			raise ApiError(404, 'No %s %s in the API: GET /api/ lists what there is' % (method, url.path))
		except ApiError as e:
			self.send_json({'error': str(e)}, e.status)
		except S.SettingError as e:
			self.send_json({'error': str(e)}, 400)
		except kubo.KuboError as e:
			self.send_json({'error': str(e)}, 502)
		except ValueError as e:
			self.send_json({'error': str(e)}, 400)
		except (BrokenPipeError, ConnectionResetError):
			raise
		except Exception as e:
			state.Log('web').error('%s %s failed: %r' % (method, url.path, e))
			self.send_json({'error': '%s %s failed: %r, see the web log' % (method, url.path, e)}, 500)

	def static(self, path):
		name = 'index.html' if path in ('/', '') else path.lstrip('/')
		full = os.path.realpath(os.path.join(WWW, name))
		if not full.startswith(os.path.realpath(WWW) + os.sep) or not os.path.isfile(full):
			full = os.path.join(WWW, 'index.html')
		self.send_file(full)

	def q(self, name):
		if name not in self.query or self.query[name] == '':
			raise ApiError(400, 'The parameter %s is missing' % name)
		return self.query[name]

	def gone(self):
		"""Whether the client closed the connection while it waits for its answer."""
		try:
			return bool(select.select([self.connection], [], [], 0)[0]) and not self.connection.recv(1, socket.MSG_PEEK)
		except OSError:
			return True

	def call_while_connected(self, cmd, *args, **opts):
		"""kubo.call, broken off when the client goes away (Cancel in the web interface)."""
		cancel = kubo.Cancel()
		out = {}

		def work():
			try:
				out['answer'] = kubo.call(cmd, *args, cancel=cancel, **opts)
			except Exception as e:
				out['error'] = e
		worker = threading.Thread(target=work, daemon=True)
		worker.start()
		cancelled = False
		while worker.is_alive():
			worker.join(0.5)
			if worker.is_alive() and self.gone():
				cancelled = True
				cancel.cancel()
		if cancelled:
			raise ConnectionResetError('The client cancelled the request')
		if 'error' in out:
			raise out['error']
		return out['answer']

	def online(self):
		if not self.app.node.online:
			raise ApiError(503, 'The IPFS node is not running at the moment: see the kubo log (GET /api/logs/kubo)')


# --- the routes -----------------------------------------------------------------------------

def api_index(h):
	return {'routes': ['%s %s' % (m, p.replace('\\', '')) for m, p, _ in ROUTES]}


def api_status(h):
	app = h.app
	st = app.node.status()
	st['version'] = app.version
	st['auth'] = bool(app.settings.get('IPFS_WEB_AUTHS'))
	wanted = app.features.wanted_status()
	st['wanted'] = {'pending': wanted['pending'], 'satisfied': wanted['satisfied']}
	st['setting_errors'] = dict(app.settings.errors)
	if app.node.online:
		try:
			ident = kubo.call('id', timeout=10)
			st['addresses'] = ident.get('Addresses') or []
			st['agent'] = ident.get('AgentVersion')
			st['peers'] = len((kubo.call('swarm/peers', timeout=10) or {}).get('Peers') or [])
			st['repo'] = kubo.call('repo/stat', size_only=True, timeout=10)
		except kubo.KuboError as e:
			st['error'] = str(e)
	return st


def api_settings(h):
	return [setting_view(h.app.settings, s) for s in S.SETTINGS]


def api_setting(h, key):
	if key not in S.BY_KEY:
		raise ApiError(404, 'There is no setting %s: GET /api/settings lists them' % key)
	return setting_view(h.app.settings, S.BY_KEY[key])


def api_setting_put(h, key):
	h.app.settings.set(key, h.value_body())
	return dict(api_setting(h, key), need_restart=h.app.node.status()['need_restart'])


def api_setting_entry(h, key, op):
	if key not in S.BY_KEY:
		raise ApiError(404, 'There is no setting %s: GET /api/settings lists them' % key)
	entry = h.value_body().strip()
	if not entry:
		raise ApiError(400, 'Send the entry as the body')
	fn = S.add_entry if op == 'add' else S.remove_entry
	value, changed = fn(key, h.app.settings.raw(key), entry)
	if changed:
		h.app.settings.set(key, value)
	return dict(api_setting(h, key), changed=changed, need_restart=h.app.node.status()['need_restart'])


def api_restart(h):
	if not h.app.node.restart():
		raise ApiError(409, 'The daemon is not running, so it can not be restarted: it starts again by itself, see GET /api/logs/kubo')
	return {'restarting': True}


def api_follow(h):
	return h.app.features.follow_status()


def api_share(h):
	return h.app.shares.status()


def api_wanted(h):
	return h.app.features.wanted_status()


def api_publish(h):
	return h.app.features.publish_status()


def api_peers(h):
	return h.app.features.peering_status()


def api_p2p(h):
	h.online()
	return (kubo.call('p2p/ls', headers=True) or {}).get('Listeners') or []


def api_tc(h):
	return h.app.tc.status


def api_dav(h):
	st = h.app.dav.status()
	if st['enabled']:
		st['port'] = h.app.settings.get('IPFS_DAV')['port']
		st['listening'] = st['listening'] and h.app.front.dav_port == st['port']
		st['error'] = h.app.front.dav_error or st['error']
	return st


def api_health(h):
	online = h.app.node.online
	h.send_json({'online': online}, 200 if online else 503)


def api_gc(h):
	return state.read_json(os.path.join(state.home('gc'), 'last.json'), {})


def api_gc_run(h):
	h.online()
	threading.Thread(target=h.app.features.guard, args=('gc', h.app.features.gc_once), daemon=True).start()
	return {'started': True}


def api_cron(h):
	return [{'script': j['script'], 'spec': j['spec']} for j in h.app.settings.get('IPFS_SCRIPT_CRON')]


def mfs(h, name='path'):
	return S.mfs_path(h.q(name), 'The path')


def api_mfs_ls(h):
	h.online()
	path = mfs(h)
	return {'path': path, 'entries': [{'name': e['Name'], 'type': 'dir' if e['Type'] == 1 else 'file', 'size': e['Size'], 'cid': e['Hash']}
		for e in kubo.ls(path)]}


def api_mfs_stat(h):
	h.online()
	return kubo.call('files/stat', mfs(h))


def api_mfs_read(h):
	h.online()
	path = mfs(h)
	resp = kubo.request('files/read', path, timeout=3600)
	h.send_response(200)
	h.send_header('Content-Type', mimetypes.guess_type(path)[0] or 'application/octet-stream')
	if h.query.get('download'):
		h.send_header('Content-Disposition', "attachment; filename*=UTF-8''" + urllib.parse.quote(path.rsplit('/', 1)[-1]))
	h.send_header('Transfer-Encoding', 'chunked')
	h.end_headers()
	while True:
		chunk = resp.read(256 * 1024)
		if not chunk:
			break
		h.wfile.write(b'%x\r\n%s\r\n' % (len(chunk), chunk))
	h.wfile.write(b'0\r\n\r\n')


def api_mfs_write(h):
	h.online()
	path = mfs(h)
	length = h.headers.get('Content-Length')
	if length is None:
		raise ApiError(411, 'Send the file with a Content-Length (curl --data-binary @file does)')
	kubo.write_file(path, h.rfile, int(length))
	return kubo.call('files/stat', path)


def api_mfs_mkdir(h):
	h.online()
	kubo.call('files/mkdir', mfs(h), parents=True)
	return {'ok': True}


def api_mfs_mv(h):
	h.online()
	kubo.call('files/mv', mfs(h, 'from'), mfs(h, 'to'))
	return {'ok': True}


def api_mfs_cp(h):
	h.online()
	src = h.q('from')
	if re.match(r'^(/ipfs/|/ipns/)', src):
		pass
	elif S.CID_RE.match(src):
		src = '/ipfs/' + src
	else:
		src = S.mfs_path(src, 'The source')
	to = mfs(h, 'to')
	if src.startswith(('/ipfs/', '/ipns/')):
		# waits for the content to be found, until the client cancels; only then what is at the
		# destination is replaced
		h.call_while_connected('files/stat', src)
	kubo.copy(src, to)
	return {'ok': True}


def api_mfs_rm(h):
	h.online()
	path = mfs(h)
	if path == '/':
		raise ApiError(400, 'The MFS root can not be removed')
	kubo.call('files/rm', path, recursive=True, force=True)
	return {'ok': True}


def api_chat(h):
	return h.app.chat.peers()


def api_chat_peer(h, peer):
	return h.app.chat.messages(peer)


def api_chat_send(h, peer):
	h.online()
	h.app.chat.send(peer, h.value_body())
	return h.app.chat.messages(peer.replace('/p2p/', ''))[-1:]


def api_logs(h):
	return state.units()


def api_log(h, unit):
	if unit not in state.units():
		raise ApiError(404, 'There is no log %s: GET /api/logs lists them' % unit)
	return state.tail(unit, 'error.log' if h.query.get('errors') else 'log', int(h.query.get('lines') or 200))


KEY = r'(IPFS_[A-Z0-9_]+)'
ROUTES = [
	('GET', r'/api/?', api_index),
	('GET', r'/api/status', api_status),
	('GET', r'/api/health', api_health),
	('GET', r'/api/settings', api_settings),
	('GET', r'/api/settings/' + KEY, api_setting),
	('PUT', r'/api/settings/' + KEY, api_setting_put),
	('POST', r'/api/settings/' + KEY + r'/(add|remove)', api_setting_entry),
	('POST', r'/api/node/restart', api_restart),
	('GET', r'/api/ipns_follow', api_follow),
	('GET', r'/api/share', api_share),
	('GET', r'/api/wanted', api_wanted),
	('GET', r'/api/ipns_publish', api_publish),
	('GET', r'/api/peers', api_peers),
	('GET', r'/api/p2p', api_p2p),
	('GET', r'/api/tc', api_tc),
	('GET', r'/api/dav', api_dav),
	('GET', r'/api/gc', api_gc),
	('POST', r'/api/gc', api_gc_run),
	('GET', r'/api/cron', api_cron),
	('GET', r'/api/mfs/ls', api_mfs_ls),
	('GET', r'/api/mfs/stat', api_mfs_stat),
	('GET', r'/api/mfs/read', api_mfs_read),
	('POST', r'/api/mfs/write', api_mfs_write),
	('POST', r'/api/mfs/mkdir', api_mfs_mkdir),
	('POST', r'/api/mfs/mv', api_mfs_mv),
	('POST', r'/api/mfs/cp', api_mfs_cp),
	('POST', r'/api/mfs/rm', api_mfs_rm),
	('GET', r'/api/chat', api_chat),
	('GET', r'/api/chat/([1-9A-HJ-NP-Za-km-z]+)', api_chat_peer),
	('POST', r'/api/chat/([1-9A-HJ-NP-Za-km-z]+)', api_chat_send),
	('GET', r'/api/logs', api_logs),
	('GET', r'/api/logs/([a-z_]+)', api_log),
]


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
	daemon_threads = True
	allow_reuse_address = True


def serve(app, port=PORT):
	Handler.app = app
	Handler.auth = Auth(ensure_token())
	if not app.settings.get('IPFS_WEB_AUTHS'):
		state.Log('web').info('IPFS_WEB_AUTHS is empty: the web interface and the API on port %d ask for no password' % front.WEB_PORT)
	Server(('127.0.0.1', port), Handler).serve_forever()
