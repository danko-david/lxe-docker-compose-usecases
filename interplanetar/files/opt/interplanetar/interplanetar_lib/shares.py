# Sharing directories of the container without copying them into the repository: every file is
# added with --nocopy (Kubo's filestore keeps where the bytes are, not the bytes) and copied by
# reference into the MFS directory of the share, so MFS mirrors the directory. A full sync at
# every start of the node and every hour; in between inotifywait reports what changed.
#
# The index of a share ($IPFS_PATH/lxe-interplanetar/share/<id>.json) remembers the size, the
# modification time and the CID of each file, so a full sync adds only what changed.

import os
import subprocess
import threading
import time

from . import kubo, state
from .features import entry_id

RESYNC_INTERVAL = 3600
SETTLE = 2


def filestore_root():
	return os.path.dirname(os.path.abspath(state.ipfs_path().rstrip('/')))


def walk(source):
	"""Files and directories under source: ({rel: (size, mtime_ns)}, {rel dirs}). Symbolic links
	are not followed, so a share does not reach out of its directory."""
	files, dirs = {}, set()
	for root, dirnames, filenames in os.walk(source):
		rel_root = os.path.relpath(root, source)
		rel_root = '' if rel_root == '.' else rel_root
		for d in dirnames:
			if not os.path.islink(os.path.join(root, d)):
				dirs.add(os.path.join(rel_root, d))
		for f in filenames:
			p = os.path.join(root, f)
			if os.path.islink(p) or not os.path.isfile(p):
				continue
			st = os.stat(p)
			files[os.path.join(rel_root, f)] = (st.st_size, st.st_mtime_ns)
	return files, dirs


def plan(disk_files, disk_dirs, index, mfs_files, mfs_dirs):
	"""What a full sync does: (files to add, files to remove, dirs to remove, dirs to create)."""
	add = []
	for rel, (size, mtime) in sorted(disk_files.items()):
		known = index.get(rel)
		if known and known[0] == size and known[1] == mtime and mfs_files.get(rel) == known[2]:
			continue
		add.append(rel)
	remove = sorted(rel for rel in mfs_files if rel not in disk_files)
	remove_dirs = sorted((d for d in mfs_dirs if d not in disk_dirs), key=lambda d: -d.count('/'))
	create_dirs = sorted(d for d in disk_dirs if d not in mfs_dirs)
	return add, remove, remove_dirs, create_dirs


def mfs_tree(path):
	files, dirs = {}, set()
	if not kubo.exists(path):
		return files, dirs

	def visit(rel):
		for e in kubo.ls(path + ('/' + rel if rel else '')):
			r = os.path.join(rel, e['Name']) if rel else e['Name']
			if e['Type'] == 1:
				dirs.add(r)
				visit(r)
			else:
				files[r] = e['Hash']
	visit('')
	return files, dirs


class Share:
	def __init__(self, entry, log):
		self.entry = entry
		self.log = log
		self.source = entry['source']
		self.path = entry['path']
		self.index_path = os.path.join(state.home('share'), entry_id(self.source, self.path) + '.json')
		self.index = state.read_json(self.index_path, {})
		self.status = {'entry': entry['entry'], 'source': self.source, 'path': self.path, 'watching': False,
			'synced_at': None, 'error': None}
		self.proc = None
		self.stopped = False
		self.pending = {}
		self.lock = threading.Lock()

	def check(self):
		root = filestore_root()
		if not os.path.isdir(self.source):
			return '%s is not a directory in the container: mount it there (volumes: - /host/dir:%s:ro)' % (self.source, self.source)
		if os.path.commonpath([root, os.path.abspath(self.source)]) != root:
			return '%s is outside %s, the only place Kubo\'s filestore takes files from (the parent of IPFS_PATH=%s): mount the directory under it, or set IPFS_PATH one level under /' % (self.source, root, state.ipfs_path())
		return None

	def full_sync(self):
		disk_files, disk_dirs = walk(self.source)
		kubo.call('files/mkdir', self.path, parents=True)
		mfs_files, mfs_dirs = mfs_tree(self.path)
		add, remove, remove_dirs, create_dirs = plan(disk_files, disk_dirs, self.index, mfs_files, mfs_dirs)
		for rel in remove:
			self.remove(rel)
		for rel in remove_dirs:
			if kubo.exists(self.path + '/' + rel):
				kubo.call('files/rm', self.path + '/' + rel, recursive=True, force=True)
		for rel in create_dirs:
			kubo.call('files/mkdir', self.path + '/' + rel, parents=True)
		for rel in add:
			if self.stopped:
				return
			self.add(rel)
		for rel in list(self.index):
			if rel not in disk_files:
				del self.index[rel]
		self.save()
		self.status['synced_at'] = state.now_iso()
		self.log.info('%s: %d files, %d added, %d removed' % (self.entry['entry'], len(disk_files), len(add), len(remove)))

	def add(self, rel):
		p = os.path.join(self.source, rel)
		try:
			st = os.stat(p)
			cid = kubo.add_nocopy(p)
		except FileNotFoundError:
			return
		kubo.copy('/ipfs/' + cid, self.path + '/' + rel)
		self.index[rel] = [st.st_size, st.st_mtime_ns, cid]

	def remove(self, rel):
		target = self.path + '/' + rel
		if kubo.exists(target):
			kubo.call('files/rm', target, recursive=True, force=True)
		gone = [r for r in self.index if r == rel or r.startswith(rel + '/')]
		cids = {self.index[r][2] for r in gone}
		for r in gone:
			del self.index[r]
		# a file with the same content may have its blocks in the filestore from the removed one:
		# adding it again makes them refer to it
		for r in [r for r, v in self.index.items() if v[2] in cids]:
			self.add(r)

	def save(self):
		state.write_json(self.index_path, self.index)

	def changed(self, path):
		"""One path that inotify reported, settled for SETTLE seconds."""
		rel = os.path.relpath(path, self.source)
		if rel.startswith('..') or rel == '.':
			return
		if os.path.isfile(path) and not os.path.islink(path):
			self.add(rel)
			self.log.info('%s: added %s' % (self.entry['entry'], rel))
		elif os.path.isdir(path) and not os.path.islink(path):
			files, _ = walk(path)
			kubo.call('files/mkdir', self.path + '/' + rel, parents=True)
			for f in files:
				self.add(os.path.join(rel, f))
			self.log.info('%s: added the directory %s (%d files)' % (self.entry['entry'], rel, len(files)))
		else:
			self.remove(rel)
			self.log.info('%s: removed %s' % (self.entry['entry'], rel))
		self.save()

	def run(self):
		error = self.check()
		if error:
			self.status['error'] = error
			self.log.error(error)
			return
		try:
			self.proc = subprocess.Popen(['inotifywait', '-m', '-r', '-q', '--format', '%e %w%f',
				'-e', 'close_write,moved_to,moved_from,delete,create,delete_self,move_self', self.source],
				stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors='replace')
			threading.Thread(target=self.read_events, daemon=True).start()
			threading.Thread(target=self.read_errors, daemon=True).start()
		except OSError as e:
			self.log.error('%s: inotifywait can not be started (%s): changes are seen only by the hourly full sync. Install inotify-tools' % (self.entry['entry'], e))
		last_full = 0
		while not self.stopped:
			try:
				if time.time() - last_full > RESYNC_INTERVAL:
					self.full_sync()
					last_full = time.time()
					with self.lock:
						self.pending.clear()
				self.status['error'] = None
				with self.lock:
					ready = [p for p, t in self.pending.items() if time.time() - t >= SETTLE]
					for p in ready:
						del self.pending[p]
				# what is gone first: a file moved within the share is removed from its old place
				# before it is added at the new one
				for p in sorted(ready, key=lambda p: (os.path.lexists(p), p)):
					try:
						self.changed(p)
					except (kubo.KuboError, OSError) as e:
						self.log.error('%s: %s: %s' % (self.entry['entry'], p, e))
			except (kubo.KuboError, OSError) as e:
				self.status['error'] = str(e)
				self.log.error('%s: %s' % (self.entry['entry'], e))
				time.sleep(10)
			time.sleep(1)

	def read_events(self):
		self.status['watching'] = True
		for line in self.proc.stdout:
			events, _, path = line.rstrip('\n').partition(' ')
			events = events.split(',')
			if 'DELETE_SELF' in events or 'MOVE_SELF' in events:
				if path.rstrip('/') == self.source:
					self.log.error('%s: the shared directory itself was removed or moved: its files stay in MFS until it is back (the full sync after a restart of the node)' % self.entry['entry'])
				continue
			if 'CREATE' in events and 'ISDIR' not in events:
				continue
			with self.lock:
				self.pending[path] = time.time()
		self.status['watching'] = False

	def read_errors(self):
		for line in self.proc.stderr:
			line = line.strip()
			if 'max_user_watches' in line or 'upper limit' in line:
				line += ' (raise fs.inotify.max_user_watches on the host: sysctl fs.inotify.max_user_watches=1048576)'
			self.status['error'] = 'inotifywait: ' + line
			self.log.error('%s: inotifywait: %s' % (self.entry['entry'], line))

	def stop(self):
		self.stopped = True
		if self.proc and self.proc.poll() is None:
			self.proc.terminate()

	def stats(self):
		return dict(self.status, files=len(self.index), bytes=sum(v[0] for v in self.index.values()))


class Shares:
	def __init__(self, settings, node):
		self.settings = settings
		self.node = node
		self.log = state.Log('share')
		self.shares = {}
		self.lock = threading.Lock()
		node.on_online.append(self.restart)

	def restart(self):
		"""Stops every share and starts those of the settings: after a start of the node and a
		change of the setting."""
		with self.lock:
			for s in self.shares.values():
				s.stop()
			self.shares = {}
			if not self.node.online:
				return
			for e in self.settings.get('IPFS_SHARE'):
				s = Share(e, self.log)
				self.shares[e['entry']] = s
				threading.Thread(target=s.run, daemon=True).start()

	def status(self):
		with self.lock:
			return [s.stats() for s in self.shares.values()]
