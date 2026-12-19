# Where interplanetar keeps its files: everything under $IPFS_PATH/lxe-interplanetar/, one
# directory per unit (kubo, web, ipns_follow, share, ...) with its log and its state files, so
# it lives and moves with the IPFS repository and can be read with cat.

import json
import os
import sys
import threading
import time

LOG_MAX_BYTES = 5 * 1024 * 1024


def ipfs_path():
	return os.environ.get('IPFS_PATH') or os.path.expanduser('~/.ipfs')


def home(*parts):
	path = os.path.join(ipfs_path(), 'lxe-interplanetar', *parts)
	os.makedirs(path, exist_ok=True)
	return path


def read_json(path, default):
	try:
		with open(path) as f:
			return json.load(f)
	except FileNotFoundError:
		return default


def write_json(path, data):
	tmp = path + '.tmp'
	with open(tmp, 'w') as f:
		json.dump(data, f, indent='\t', sort_keys=True)
		f.write('\n')
	os.replace(tmp, path)


def now_iso(t=None):
	return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(t if t is not None else time.time()))


class Log:
	"""The log of a unit: $IPFS_PATH/lxe-interplanetar/<unit>/log, errors also in error.log,
	both mirrored to stdout (docker logs). A log over 5 MiB is moved to log.1."""

	_lock = threading.Lock()

	def __init__(self, unit):
		self.unit = unit

	def _write(self, name, line):
		path = os.path.join(home(self.unit), name)
		if os.path.exists(path) and os.path.getsize(path) > LOG_MAX_BYTES:
			os.replace(path, path + '.1')
		with open(path, 'a') as f:
			f.write(line + '\n')

	def info(self, msg):
		line = '%s %s' % (now_iso(), msg)
		with self._lock:
			self._write('log', line)
			print('[%s] %s' % (self.unit, msg), flush=True)

	def error(self, msg):
		line = '%s ERROR %s' % (now_iso(), msg)
		with self._lock:
			self._write('log', line)
			self._write('error.log', line)
			print('[%s] ERROR %s' % (self.unit, msg), file=sys.stderr, flush=True)


def tail(unit, name='log', lines=200):
	path = os.path.join(home(unit), name)
	if not os.path.exists(path):
		return []
	with open(path, 'rb') as f:
		f.seek(0, os.SEEK_END)
		size = f.tell()
		f.seek(max(0, size - 256 * 1024))
		data = f.read().decode('utf-8', 'replace')
	return data.splitlines()[-lines:]


def units():
	base = home()
	return sorted(d for d in os.listdir(base) if os.path.isfile(os.path.join(base, d, 'log')))
