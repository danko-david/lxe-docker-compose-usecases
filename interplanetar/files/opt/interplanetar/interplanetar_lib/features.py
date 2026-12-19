# The features that run on a schedule while the node is online: following IPNS names, wanted
# CIDs, publishing MFS paths on IPNS, forced peering, garbage collection, and the cron scripts
# (these run also while the node is down). A tick every second looks at the current settings,
# so a change through the API takes effect at the next tick. Each job runs in a thread of its
# own and only one copy of a job at a time; what a job found is kept in a JSON file of its unit.

import hashlib
import os
import re
import subprocess
import threading
import time

from . import kubo, node, state

SLOT_RE = re.compile(r'^\d{4}-\d\d-\d\d_\d\d:\d\d:\d\d_(\S+)$')
FETCH_TIMEOUT = 3600
WANTED_TIMEOUT = 300
WANTED_PAUSE = 30
PEERING_INTERVAL = 60


class Ticker:
	def __init__(self):
		self.running = set()
		self.next = {}
		self.lock = threading.Lock()

	def due(self, key, interval, fn, first_delay=0):
		now = time.time()
		with self.lock:
			if key in self.running:
				return False
			if key not in self.next:
				self.next[key] = now + first_delay
			if now < self.next[key]:
				return False
			self.next[key] = now + interval
			self.running.add(key)
		threading.Thread(target=self._run, args=(key, fn), daemon=True).start()
		return True

	def _run(self, key, fn):
		try:
			fn()
		finally:
			with self.lock:
				self.running.discard(key)

	def reset(self):
		with self.lock:
			self.next = {k: 0 for k in self.next}


def entry_id(*parts):
	return hashlib.sha1('\0'.join(parts).encode()).hexdigest()[:12]


def keep_slots(slots, keep_count=None, keep_size=None):
	"""slots: [(name, size)] oldest first. Returns the names to delete: beyond the newest
	keep_count, or the oldest once the sizes of the newer ones add up to more than keep_size;
	the newest is always kept."""
	newest_first = list(reversed(slots))
	keep = newest_first[:1]
	total = newest_first[0][1] if newest_first else 0
	for name, size in newest_first[1:]:
		if keep_count is not None and len(keep) >= keep_count:
			break
		if keep_size is not None and total + size > keep_size:
			break
		keep.append((name, size))
		total += size
	kept = {n for n, _ in keep}
	return [n for n, _ in slots if n not in kept]


class Features:
	def __init__(self, settings, node):
		self.settings = settings
		self.node = node
		self.ticker = Ticker()
		self.logs = {u: state.Log(u) for u in ('ipns_follow', 'wanted', 'ipns_publish', 'peering', 'gc', 'cron', 'p2p')}
		self.last_minute = None
		node.on_online.append(self.ticker.reset)

	# --- the tick ---------------------------------------------------------------------------

	def loop(self):
		while not self.node.stopping:
			try:
				self.tick()
			except Exception as e:
				self.logs['cron'].error('A tick failed: %s' % e)
			time.sleep(1)

	def tick(self):
		self.tick_cron()
		if not self.node.online:
			return
		for e in self.settings.get('IPFS_IPNS_FOLLOW'):
			self.ticker.due(('follow', e['entry']), e['interval'], lambda e=e: self.guard('ipns_follow', self.follow_once, e))
		for e in self.settings.get('IPFS_WANTED_CIDS'):
			self.ticker.due(('wanted', e['entry']), WANTED_PAUSE, lambda e=e: self.guard('wanted', self.wanted_once, e))
		for e in self.settings.get('IPFS_IPNS_PUBLISH'):
			self.ticker.due(('publish', e['entry']), e['interval'], lambda e=e: self.guard('ipns_publish', self.publish_once, e))
		self.ticker.due(('peering',), PEERING_INTERVAL, lambda: self.guard('peering', self.peering_once))
		gc = self.settings.get('IPFS_GC_INTERVAL')
		if gc:
			self.ticker.due(('gc', gc), gc, lambda: self.guard('gc', self.gc_once), first_delay=gc)

	def guard(self, unit, fn, *args):
		try:
			fn(*args)
		except (kubo.KuboError, OSError, KeyError, ValueError, TypeError) as e:
			if self.node.online:
				self.logs[unit].error(str(e))

	# --- IPNS follow ------------------------------------------------------------------------

	def follow_state_path(self, e):
		return os.path.join(state.home('ipns_follow'), entry_id(e['name'], e['path']) + '.json')

	def follow_once(self, e):
		log = self.logs['ipns_follow']
		path = self.follow_state_path(e)
		st = state.read_json(path, {'name': e['name'], 'path': e['path'], 'sizes': {}})
		st['checked_at'] = state.now_iso()
		try:
			resolved = kubo.call('name/resolve', e['name'], recursive=True, nocache=True, timeout=120)['Path']
		except kubo.KuboError as err:
			st['error'] = str(err)
			state.write_json(path, st)
			raise
		cid = kubo.call('dag/resolve', resolved)['Cid']['/']
		st['resolved'] = resolved
		latest = e['path'] + '/latest'
		if st.get('cid') == cid and kubo.exists(latest):
			st.pop('error', None)
			state.write_json(path, st)
			return
		log.info('%s is %s now: fetching it' % (e['name'], resolved))
		size = kubo.call('dag/stat', resolved, progress=False, timeout=FETCH_TIMEOUT)['TotalSize']
		slot = '%s_%s' % (time.strftime('%Y-%m-%d_%H:%M:%S', time.gmtime()), cid)
		kubo.copy(resolved, e['path'] + '/' + slot)
		kubo.copy(resolved, latest)
		st['sizes'][slot] = size
		st.update({'cid': cid, 'latest': slot, 'updated_at': state.now_iso()})
		st.pop('error', None)
		log.info('%s: %s (%d bytes) is in %s' % (e['name'], slot, size, e['path']))
		slots = []
		for entry in sorted(kubo.ls(e['path']), key=lambda x: x['Name']):
			if SLOT_RE.match(entry['Name']):
				size = st['sizes'].get(entry['Name'])
				if size is None:
					size = kubo.call('files/stat', e['path'] + '/' + entry['Name'])['CumulativeSize']
				slots.append((entry['Name'], size))
		for name in keep_slots(slots, e.get('keep_count'), e.get('keep_size')):
			kubo.call('files/rm', e['path'] + '/' + name, recursive=True, force=True)
			st['sizes'].pop(name, None)
			log.info('%s: removed the old version %s' % (e['name'], name))
		st['slots'] = [n for n, _ in slots if n in st['sizes']]
		state.write_json(path, st)

	def follow_status(self):
		out = []
		for e in self.settings.get('IPFS_IPNS_FOLLOW'):
			st = state.read_json(self.follow_state_path(e), {})
			out.append({'entry': e['entry'], 'name': e['name'], 'path': e['path'], 'interval': e['interval'],
				'keep_count': e.get('keep_count'), 'keep_size': e.get('keep_size'),
				'cid': st.get('cid'), 'checked_at': st.get('checked_at'), 'updated_at': st.get('updated_at'),
				'slots': st.get('slots', []), 'error': st.get('error')})
		return out

	# --- wanted CIDs ------------------------------------------------------------------------

	def wanted_path(self):
		return os.path.join(state.home('wanted'), 'wanted.json')

	def wanted_update(self, e, **fields):
		with self.ticker.lock:
			all_ = state.read_json(self.wanted_path(), {})
			st = all_.setdefault(e['entry'], {'cid': e['cid'], 'path': e['path'], 'attempts': 0})
			st.update(fields)
			state.write_json(self.wanted_path(), all_)
			return st

	def same_cid(self, a, b):
		norm = lambda c: kubo.call('cid/format', c, v=1, b='base32')['Formatted']
		return a == b or norm(a) == norm(b)

	def wanted_once(self, e):
		log = self.logs['wanted']
		try:
			have = kubo.call('files/stat', e['path'])['Hash']
		except kubo.KuboError as err:
			if 'does not exist' not in str(err):
				raise
			have = None
		if have:
			if self.same_cid(have, e['cid']):
				self.wanted_update(e, satisfied=True, error=None)
			else:
				self.wanted_update(e, satisfied=False, error='%s holds another CID (%s): remove it or choose another path' % (e['path'], have))
			return
		st = self.wanted_update(e, satisfied=False, asked_at=state.now_iso())
		self.wanted_update(e, attempts=st['attempts'] + 1)
		try:
			size = kubo.call('dag/stat', e['cid'], progress=False, timeout=WANTED_TIMEOUT)['TotalSize']
		except (kubo.KuboError, OSError) as err:
			self.wanted_update(e, error='not complete yet: %s' % err)
			return
		kubo.copy('/ipfs/' + e['cid'], e['path'])
		self.wanted_update(e, satisfied=True, size=size, satisfied_at=state.now_iso(), error=None)
		log.info('%s arrived (%d bytes) and is in %s' % (e['cid'], size, e['path']))

	def wanted_status(self):
		all_ = state.read_json(self.wanted_path(), {})
		items = []
		for e in self.settings.get('IPFS_WANTED_CIDS'):
			st = all_.get(e['entry'], {})
			items.append({'entry': e['entry'], 'cid': e['cid'], 'path': e['path'], 'satisfied': bool(st.get('satisfied')),
				'attempts': st.get('attempts', 0), 'size': st.get('size'), 'satisfied_at': st.get('satisfied_at'),
				'error': st.get('error')})
		return {'pending': sum(1 for i in items if not i['satisfied']), 'satisfied': sum(1 for i in items if i['satisfied']), 'items': items}

	# --- IPNS publish -----------------------------------------------------------------------

	def publish_once(self, e):
		log = self.logs['ipns_publish']
		path = os.path.join(state.home('ipns_publish'), 'published.json')
		keys = {k['Name']: k['Id'] for k in kubo.call('key/list')['Keys']}
		if e['key'] not in keys:
			keys[e['key']] = kubo.call('key/gen', e['key'], type='ed25519')['Id']
			log.info('Created the key %s: %s' % (e['key'], keys[e['key']]))
		cid = kubo.call('files/stat', e['path'])['Hash']
		opts = {'key': e['key'], 'allow_offline': True, 'timeout': 600}
		if e.get('lifetime'):
			opts['lifetime'] = '%ds' % e['lifetime']
		record = {'path': e['path'], 'key': e['key'], 'name': keys[e['key']], 'value': '/ipfs/' + cid, 'at': state.now_iso()}
		try:
			kubo.call('name/publish', '/ipfs/' + cid, **opts)
			record['error'] = None
		except kubo.KuboError as err:
			record['error'] = str(err)
			raise
		finally:
			with self.ticker.lock:
				all_ = state.read_json(path, {})
				all_[e['entry']] = record
				state.write_json(path, all_)
		log.info('Published %s (%s) as /ipns/%s' % (e['path'], cid, keys[e['key']]))

	def publish_status(self):
		all_ = state.read_json(os.path.join(state.home('ipns_publish'), 'published.json'), {})
		return [dict(all_.get(e['entry'], {}), entry=e['entry'], path=e['path'], key=e['key'], interval=e['interval'])
			for e in self.settings.get('IPFS_IPNS_PUBLISH')]

	# --- forced peering ---------------------------------------------------------------------

	def peering_sync(self):
		"""Makes the peering list of the running node the one of the setting."""
		wanted = {p['id']: p for p in self.settings.get('IPFS_FORCED_PEERS')}
		current = {p['ID'] for p in (kubo.call('swarm/peering/ls') or {}).get('Peers') or []}
		for pid in current - set(wanted):
			kubo.call('swarm/peering/rm', pid)
			self.logs['peering'].info('No longer peering with %s' % pid)
		for pid, p in wanted.items():
			if pid not in current:
				kubo.call('swarm/peering/add', *[a + '/p2p/' + pid for a in p['addrs']] or ['/p2p/' + pid])
				self.logs['peering'].info('Peering with %s' % pid)

	def connected_peers(self):
		return {p['Peer'] for p in (kubo.call('swarm/peers') or {}).get('Peers') or []}

	def peering_once(self):
		connected = self.connected_peers()
		for p in self.settings.get('IPFS_FORCED_PEERS'):
			if p['id'] in connected:
				continue
			for addr in p['addrs'] or ['']:
				try:
					kubo.call('swarm/connect', addr + '/p2p/' + p['id'], timeout=30)
					self.logs['peering'].info('Connected to %s' % p['id'])
					break
				except kubo.KuboError as err:
					self.logs['peering'].error('Can not reach the forced peer %s: %s' % (p['id'], err))

	def peering_status(self):
		connected = self.connected_peers() if self.node.online else set()
		return [{'id': p['id'], 'addrs': p['addrs'], 'connected': p['id'] in connected} for p in self.settings.get('IPFS_FORCED_PEERS')]

	# --- garbage collection -----------------------------------------------------------------

	def gc_once(self):
		log = self.logs['gc']
		log.info('Garbage collection started')
		removed = kubo.call_lines('repo/gc', timeout=3600)
		errors = [r['Error'] for r in removed if r.get('Error')]
		for err in errors:
			log.error(err)
		state.write_json(os.path.join(state.home('gc'), 'last.json'), {'at': state.now_iso(), 'removed': len(removed) - len(errors)})
		log.info('Garbage collection removed %d blocks' % (len(removed) - len(errors)))

	# --- p2p --------------------------------------------------------------------------------

	def p2p_apply(self, extra=()):
		"""Closes every p2p listener and forward of the node and opens those of the settings, and
		the extra ones ((protocol, target, report_peer_id) listeners, the chat)."""
		log = self.logs['p2p']
		kubo.call('p2p/close', all=True)
		for protocol, target, report in extra:
			kubo.call('p2p/listen', protocol, target, report_peer_id=report)
		for e in self.settings.get('IPFS_P2P_LISTEN'):
			try:
				kubo.call('p2p/listen', e['protocol'], e['target'])
				log.info('Listening on %s for %s' % (e['protocol'], e['target']))
			except kubo.KuboError as err:
				log.error('P2P listen %s: %s' % (e['entry'], err))
		for e in self.settings.get('IPFS_P2P_FORWARD'):
			try:
				kubo.call('p2p/forward', e['protocol'], e['listen'], e['target'])
				log.info('Forwarding %s to %s of %s' % (e['listen'], e['protocol'], e['target']))
			except kubo.KuboError as err:
				log.error('P2P forward %s: %s' % (e['entry'], err))

	# --- cron -------------------------------------------------------------------------------

	def tick_cron(self):
		minute = int(time.time() // 60)
		if minute == self.last_minute:
			return
		self.last_minute = minute
		for job in self.settings.get('IPFS_SCRIPT_CRON'):
			if job['match'](minute * 60):
				threading.Thread(target=self.run_cron, args=(job,), daemon=True).start()

	def run_cron(self, job):
		log = self.logs['cron']
		key = ('cron-running', job['entry'])
		with self.ticker.lock:
			if key in self.ticker.running:
				log.error('%s is still running from its previous time: skipped this time' % job['script'])
				return
			self.ticker.running.add(key)
		try:
			node.run_command(job['script'], 'IPFS_SCRIPT_CRON', log)
		finally:
			with self.ticker.lock:
				self.ticker.running.discard(key)
