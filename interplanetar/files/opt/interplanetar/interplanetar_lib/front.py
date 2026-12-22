# The front: nginx on the public ports, the web interface (5080) and WebDAV (IPFS_DAV), in front
# of the Python servers, which listen only on 127.0.0.1. nginx checks the passwords
# (IPFS_WEB_AUTHS, bcrypt), cuts slow clients, limits request sizes and connections, and hands
# each request on with the API token, which the Python servers require. Its config is written
# into the runtime directory (/run/interplanetar, a tmpfs) at every start and change of IPFS_DAV,
# and nginx is started again when it exits.

import os
import signal
import socket
import subprocess
import threading
import time

from . import state

WEB_PORT = 5080
WEB_INTERNAL_PORT = 15080
DAV_INTERNAL_PORT = 15082
RESPAWN_PAUSE = 2
# requests to the API are small; files go through /api/mfs/write and WebDAV, without a limit
API_MAX_BODY = '1m'
CONNECTIONS_PER_CLIENT = 64


class FrontError(Exception):
	pass


def run_dir():
	return os.environ.get('INTERPLANETAR_RUN', '/run/interplanetar')


def config(run, token, users, dav_port=None):
	"""The nginx config. users: {user: bcrypt hash}, none: no password asked; dav_port: the public
	port of WebDAV, None: off."""
	auth = ''
	if users:
		auth = '\tauth_basic "interplanetar";\n\tauth_basic_user_file %s/htpasswd;\n' % run
	dav = ''
	if dav_port:
		dav = '''
	server {
		listen %d;
		client_max_body_size 0;
		location / {
			proxy_pass http://127.0.0.1:%d;
		}
	}
''' % (dav_port, DAV_INTERNAL_PORT)
	return '''# written by interplanetar at every start and at every change of IPFS_DAV: a change here is lost
worker_processes 1;
pid %(run)s/nginx.pid;
error_log stderr warn;

events {
	worker_connections 1024;
}

http {
	server_tokens off;
	default_type application/octet-stream;
	client_body_temp_path %(run)s/nginx/body;
	proxy_temp_path %(run)s/nginx/proxy;
	fastcgi_temp_path %(run)s/nginx/fastcgi;
	uwsgi_temp_path %(run)s/nginx/uwsgi;
	scgi_temp_path %(run)s/nginx/scgi;

	# only the requests that failed, refused logins among them, into the nginx log
	map $status $failed {
		~^[45] 1;
		default 0;
	}
	log_format failed '$remote_addr $remote_user "$request" $status $body_bytes_sent';
	access_log /dev/stderr failed if=$failed;

	# a client that is slow to send its request is cut off
	client_header_timeout 30s;
	client_body_timeout 60s;
	send_timeout 60s;
	keepalive_timeout 75s;
	client_header_buffer_size 4k;
	large_client_header_buffers 4 16k;
	limit_conn_zone $binary_remote_addr zone=per_client:1m;
	limit_conn per_client %(conns)d;
	limit_conn_status 429;

	# streamed both ways: an upload or a download of any size takes no space here
	proxy_http_version 1.1;
	proxy_buffering off;
	proxy_request_buffering off;
	proxy_connect_timeout 5s;
	# fetching a CID from the network can take long
	proxy_read_timeout 1h;
	proxy_send_timeout 1h;
	proxy_set_header Connection "";
	proxy_set_header Host $http_host;
	proxy_set_header Authorization "";
	proxy_set_header X-Interplanetar-Token "%(token)s";

%(auth)s
	server {
		listen %(web)d;
		client_max_body_size %(max_body)s;
		location / {
			proxy_pass http://127.0.0.1:%(web_internal)d;
		}
		location = /api/mfs/write {
			client_max_body_size 0;
			proxy_pass http://127.0.0.1:%(web_internal)d;
		}
		# the health check of the container, without a password: answers only whether the node is online
		location = /healthz {
			auth_basic off;
			proxy_pass http://127.0.0.1:%(web_internal)d/api/health;
		}
	}
%(dav)s}
''' % {'run': run, 'token': token, 'auth': auth, 'conns': CONNECTIONS_PER_CLIENT, 'web': WEB_PORT,
		'max_body': API_MAX_BODY, 'web_internal': WEB_INTERNAL_PORT, 'dav': dav}


def port_free(port):
	with socket.socket() as s:
		s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
		try:
			s.bind(('0.0.0.0', port))
			return True
		except OSError:
			return False


def write_private(path, text):
	tmp = path + '.tmp'
	fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
	with os.fdopen(fd, 'w') as f:
		f.write(text)
	os.replace(tmp, path)


class Front:
	def __init__(self, settings, token):
		self.settings = settings
		self.token = token
		self.log = state.Log('nginx')
		self.lock = threading.Lock()
		self.proc = None
		self.stopping = False
		self.dav_port = None
		self.dav_error = None

	def conf_path(self):
		return os.path.join(run_dir(), 'nginx.conf')

	def write(self, path):
		"""Writes the config into path; returns the WebDAV port in it."""
		run = run_dir()
		try:
			os.makedirs(os.path.join(run, 'nginx'), mode=0o700, exist_ok=True)
		except OSError as e:
			raise FrontError('Can not make the runtime directory %s: %s. Start the container as root (it hands itself to IPFS_UID), '
				'or mount a tmpfs your user can write on /run' % (run, e))
		users = self.settings.get('IPFS_WEB_AUTHS')
		if users:
			write_private(os.path.join(run, 'htpasswd'), ''.join('%s:%s\n' % u for u in users.items()))
		dav = self.settings.get('IPFS_DAV')
		dav_port = dav['port'] if dav else None
		self.dav_error = None
		if dav_port and dav_port != self.dav_port and not port_free(dav_port):
			self.dav_error = 'Port %d is in use in the container, WebDAV can not listen on it: choose another, IPFS_DAV=true,port=<port>' % dav_port
			self.log.error(self.dav_error)
			dav_port = None
		write_private(path, config(run, self.token, users, dav_port))
		return dav_port

	def run(self):
		"""Runs nginx, and again when it exits, until stop()."""
		while not self.stopping:
			with self.lock:
				try:
					dav_port = self.write(self.conf_path())
				except FrontError as e:
					self.log.error(str(e))
					dav_port = None
				else:
					self.proc = subprocess.Popen(['nginx', '-e', 'stderr', '-c', self.conf_path(), '-g', 'daemon off;'],
						stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace')
					self.dav_port = dav_port
					self.log.info('nginx on port %d%s' % (WEB_PORT, ', WebDAV on %d' % dav_port if dav_port else ''))
			proc = self.proc
			if proc:
				for line in proc.stdout:
					self.log.info(line.rstrip())
				code = proc.wait()
				if self.stopping:
					break
				self.log.error('nginx exited with %d, see the lines above: starting it again in %ds' % (code, RESPAWN_PAUSE))
			time.sleep(RESPAWN_PAUSE)

	def reload(self):
		"""Writes the config anew and has nginx take it: after a change of IPFS_DAV."""
		with self.lock:
			if not self.proc or self.proc.poll() is not None:
				return
			new = self.conf_path() + '.new'
			try:
				dav_port = self.write(new)
			except FrontError as e:
				self.log.error(str(e))
				return
			test = subprocess.run(['nginx', '-t', '-q', '-e', 'stderr', '-c', new], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace')
			if test.returncode != 0:
				self.log.error('The new nginx config is refused, the old one stays: %s' % test.stdout.strip())
				os.remove(new)
				return
			os.replace(new, self.conf_path())
			self.proc.send_signal(signal.SIGHUP)
			self.dav_port = dav_port
		if dav_port:
			for _ in range(30):
				try:
					socket.create_connection(('127.0.0.1', dav_port), timeout=1).close()
					break
				except OSError:
					time.sleep(0.1)
			else:
				self.dav_error = 'nginx did not open port %d for WebDAV: see the nginx log' % dav_port
				self.log.error(self.dav_error)

	def stop(self, timeout=10):
		self.stopping = True
		proc = self.proc
		if proc and proc.poll() is None:
			proc.send_signal(signal.SIGQUIT)
			try:
				proc.wait(timeout)
			except subprocess.TimeoutExpired:
				self.log.error('nginx did not stop in %ds: killing it' % timeout)
				proc.kill()
				proc.wait()
