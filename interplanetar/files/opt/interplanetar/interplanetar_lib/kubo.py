# The Kubo RPC API (http://127.0.0.1:5001/api/v0/...), the only way interplanetar talks to the
# node once it runs. The address is read from $IPFS_PATH/api, which the daemon writes.

import http.client
import json
import os
import re
import socket
import urllib.parse
import uuid

from . import state


class KuboError(Exception):
	pass


def api_address():
	path = os.path.join(state.ipfs_path(), 'api')
	host, port = '127.0.0.1', 5001
	if os.path.exists(path):
		with open(path) as f:
			m = re.match(r'^/ip[46]/([^/]+)/tcp/(\d+)', f.read().strip())
		if m:
			host, port = m.group(1), int(m.group(2))
	if host in ('0.0.0.0', '::'):
		host = '127.0.0.1'
	return host, port


def _query(args, opts):
	q = [('arg', a) for a in args]
	for k, v in opts.items():
		if v is None:
			continue
		if isinstance(v, bool):
			v = 'true' if v else 'false'
		q.append((k, str(v)))
	return urllib.parse.urlencode(q)


class Cancel:
	"""Given to request() as cancel=, cancel() from another thread breaks the request off: Kubo
	stops working on it and the caller gets a KuboError."""

	def __init__(self):
		self.conn = None

	def cancel(self):
		sock = self.conn and self.conn.sock
		if sock:
			try:
				sock.shutdown(socket.SHUT_RDWR)
			except OSError:
				pass


def _end_broken_body(conn):
	"""The body of a request broke off: tells Kubo that nothing more comes and waits until it is
	done with what it got, so the caller can clean up after it."""
	try:
		conn.sock.settimeout(30)
		conn.sock.shutdown(socket.SHUT_WR)
		while conn.sock.recv(65536):
			pass
	except (OSError, AttributeError):
		pass
	conn.close()


def request(cmd, *args, timeout=60, http_body=None, http_headers=None, cancel=None, **opts):
	"""Sends the command and returns the open response (for streaming); raises KuboError."""
	host, port = api_address()
	conn = http.client.HTTPConnection(host, port, timeout=timeout)
	if cancel:
		cancel.conn = conn
	url = '/api/v0/%s?%s' % (cmd, _query(args, {k.replace('_', '-'): v for k, v in opts.items()}))
	try:
		conn.request('POST', url, body=http_body, headers=http_headers or {})
		resp = conn.getresponse()
	except OSError as e:
		conn.close()
		raise KuboError('No answer from the Kubo API at http://%s:%d (%s %s): %s' % (host, port, cmd, ' '.join(args), e))
	except KuboError:
		_end_broken_body(conn)
		raise
	if resp.status != 200:
		data = resp.read().decode('utf-8', 'replace')
		conn.close()
		try:
			message = json.loads(data).get('Message', data)
		except ValueError:
			message = data.strip()
		raise KuboError('ipfs %s %s: %s' % (cmd.replace('/', ' '), ' '.join(args), message))
	return resp


def call(cmd, *args, timeout=60, http_body=None, http_headers=None, **opts):
	"""The answer as JSON (the last object of a stream of them), None when it is empty."""
	resp = request(cmd, *args, timeout=timeout, http_body=http_body, http_headers=http_headers, **opts)
	try:
		data = resp.read().decode('utf-8', 'replace').strip()
	except OSError as e:
		raise KuboError('ipfs %s %s: the answer broke off: %s' % (cmd.replace('/', ' '), ' '.join(args), e))
	if not data:
		return None
	try:
		return json.loads(data.splitlines()[-1])
	except ValueError:
		return data


def call_lines(cmd, *args, timeout=60, **opts):
	resp = request(cmd, *args, timeout=timeout, **opts)
	out = []
	for line in resp.read().decode('utf-8', 'replace').splitlines():
		if line.strip():
			out.append(json.loads(line))
	return out


class MultipartFile:
	"""One file as a multipart/form-data body read from a file object, with Abspath for
	--nocopy. Iterable, so http.client streams it; len() is the Content-Length."""

	def __init__(self, fileobj, size, name='file', abspath=None):
		self.boundary = uuid.uuid4().hex
		head = '--%s\r\nContent-Disposition: form-data; name="file"; filename="%s"\r\n' % (
			self.boundary, urllib.parse.quote(name, safe=''))
		if abspath:
			head += 'Abspath: %s\r\n' % abspath
		head += 'Content-Type: application/octet-stream\r\n\r\n'
		self.head = head.encode()
		self.tail = ('\r\n--%s--\r\n' % self.boundary).encode()
		self.fileobj = fileobj
		self.size = size

	def headers(self):
		return {'Content-Type': 'multipart/form-data; boundary=' + self.boundary, 'Content-Length': str(len(self))}

	def __len__(self):
		return len(self.head) + self.size + len(self.tail)

	def __iter__(self):
		yield self.head
		left = self.size
		while left > 0:
			try:
				chunk = self.fileobj.read(min(left, 256 * 1024))
			except OSError as e:
				raise KuboError('Reading the file broke off, %d bytes were missing: %s' % (left, e))
			if not chunk:
				raise KuboError('The file ended %d bytes early while sending it to Kubo' % left)
			left -= len(chunk)
			yield chunk
		yield self.tail


def _add_nocopy_once(path):
	size = os.path.getsize(path)
	with open(path, 'rb') as f:
		body = MultipartFile(f, size, os.path.basename(path), abspath=path)
		answer = call('add', timeout=3600, http_body=body, http_headers=body.headers(), nocopy=True,
			cid_version=1, quieter=True, pin=False)
	return answer['Hash']


def stale_filestore_blocks(cid):
	"""The blocks of the file that the filestore takes from a file that is gone or changed
	(a verify status of 10-19). Kubo keeps the first path a block was added from, so a file
	moved, or added again with a content another file had, refers to the old place."""
	blocks = [cid] + [r['Ref'] for r in call_lines('refs', cid, recursive=True, unique=True, timeout=600) if r.get('Ref')]
	stale = []
	for i in range(0, len(blocks), 500):
		for r in call_lines('filestore/verify', *blocks[i:i + 500], timeout=600):
			if 10 <= r.get('Status', 0) < 20:
				stale.append(r['Key']['/'])
	return stale


def add_nocopy(path):
	"""Adds a file of the container without copying it into the repository; returns its CID.
	Blocks that the filestore still takes from another, gone or changed, file are removed and
	the file is added again, so they are read from this one."""
	cid = _add_nocopy_once(path)
	stale = stale_filestore_blocks(cid)
	if stale:
		call_lines('block/rm', *stale, force=True)
		cid = _add_nocopy_once(path)
	return cid


def write_file(mfs_path, fileobj, size):
	"""Writes the file under a temporary name beside mfs_path and moves it there once all of it
	has arrived: an upload that is cancelled or breaks off leaves the old file as it was."""
	parent, name = mfs_path.rsplit('/', 1)
	parent = parent or '/'
	call('files/mkdir', parent, parents=True)
	if any(e['Name'] == name and e['Type'] == 1 for e in ls(parent)):
		raise KuboError('%s is a directory, a file can not replace it: choose another name' % mfs_path)
	tmp = '%s/.%s.upload' % (parent.rstrip('/'), uuid.uuid4().hex)
	body = MultipartFile(fileobj, size)
	try:
		call('files/write', tmp, timeout=3600, http_body=body, http_headers=body.headers(), create=True, truncate=True)
		call('files/mv', tmp, mfs_path)
	except KuboError:
		try:
			call('files/rm', tmp, force=True)
		except KuboError:
			pass  # never made, or Kubo is gone: the first error says why
		raise


def exists(mfs_path):
	"""Whether the MFS path is there. Looks into the parent directory: a stat would read the file,
	which fails for a file shared without a copy whose source is gone."""
	if mfs_path.rstrip('/') == '':
		return True
	parent, name = mfs_path.rstrip('/').rsplit('/', 1)
	try:
		return any(e['Name'] == name for e in ls(parent or '/'))
	except KuboError as e:
		if 'does not exist' in str(e) or 'not a directory' in str(e):
			return False
		raise


def copy(src, dst):
	"""Copies src (an MFS path or /ipfs/...) to the MFS path dst, replacing what is there."""
	parent = dst.rsplit('/', 1)[0] or '/'
	call('files/mkdir', parent, parents=True)
	if exists(dst):
		call('files/rm', dst, recursive=True, force=True)
	call('files/cp', src, dst)


def ls(mfs_path):
	"""The entries of an MFS directory: Name, Hash, Size, Type (1 directory, 2 file). Lists the
	directory's CID, which does not read the files (files ls --long would, and fails for a file
	shared without a copy whose source is gone)."""
	st = call('files/stat', mfs_path)
	if st['Type'] != 'directory':
		raise KuboError('%s is a %s, not a directory' % (mfs_path, st['Type']))
	answer = call('ls', st['Hash'], resolve_type=True, size=True, timeout=600)
	return ((answer or {}).get('Objects') or [{}])[0].get('Links') or []
