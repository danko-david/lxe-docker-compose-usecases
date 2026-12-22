# The settings of the node: one table (SETTINGS) gives every key, its format, its default, its
# help and whether the HTTP API may change it. A value is always kept in the form of its
# environment variable (a string), so the env, the API, the web form and settings.json all speak
# the same language; parse() turns it into what the features use.
#
# At the start of the container, a key whose environment variable is new or changed since the
# previous start takes the value of the environment; otherwise the value last set through the API
# stays (settings.json beside env.json, the environment seen at the previous start).

import ipaddress
import os
import re
import shlex
import threading

from . import state

SIZE_UNITS = {
	'': 1, 'b': 1,
	'k': 1024, 'kb': 1024, 'kib': 1024,
	'm': 1024 ** 2, 'mb': 1024 ** 2, 'mib': 1024 ** 2,
	'g': 1024 ** 3, 'gb': 1024 ** 3, 'gib': 1024 ** 3,
	't': 1024 ** 4, 'tb': 1024 ** 4, 'tib': 1024 ** 4,
}

DURATION_UNITS = {'': 1, 's': 1, 'm': 60, 'h': 3600, 'd': 86400}

CID_RE = re.compile(r'^(Qm[1-9A-HJ-NP-Za-km-z]{44}|b[a-z2-7]{20,}|z[1-9A-HJ-NP-Za-km-z]{20,}|f[0-9a-f]{20,})$')
P2P_NAME_RE = re.compile(r'^[A-Za-z0-9._-]+$')
KEY_NAME_RE = re.compile(r'^[A-Za-z0-9._-]+$')


class SettingError(ValueError):
	pass


def parse_size(text):
	m = re.match(r'^\s*(\d+(?:\.\d+)?)\s*([a-zA-Z]*)\s*$', text)
	if not m or m.group(2).lower() not in SIZE_UNITS:
		raise SettingError('"%s" is not a size: write a number with B, KB, MB, GB or TB (1024-based), like 500MB' % text)
	return int(float(m.group(1)) * SIZE_UNITS[m.group(2).lower()])


def parse_duration(text):
	m = re.match(r'^\s*(\d+)\s*([smhdSMHD]?)\s*$', text)
	if not m:
		raise SettingError('"%s" is not a duration: write seconds (600) or a number with s, m, h or d (12h)' % text)
	seconds = int(m.group(1)) * DURATION_UNITS[m.group(2).lower()]
	if seconds <= 0:
		raise SettingError('"%s" is not a duration longer than zero' % text)
	return seconds


def parse_bool(text):
	t = text.strip().lower()
	if t in ('', '0', 'false', 'no', 'off'):
		return False
	if t in ('1', 'true', 'yes', 'on'):
		return True
	raise SettingError('"%s" is not true or false' % text)


def mfs_path(text, what):
	if not text.startswith('/'):
		raise SettingError('%s "%s" is not an MFS path: it starts with /' % (what, text))
	return '/' + '/'.join(p for p in text.split('/') if p)


def entries(value, separator=','):
	return [e.strip() for e in value.replace('\n', separator).split(separator) if e.strip()]


def fields(entry, separator, minimum, maximum, form):
	parts = [p.strip() for p in entry.split(separator)]
	if not minimum <= len(parts) <= maximum:
		raise SettingError('"%s" does not have the form %s' % (entry, form))
	return parts + [''] * (maximum - len(parts))


def parse_ipns_follow(value):
	out = []
	for e in entries(value):
		name, path, interval, keep = fields(e, ':', 3, 4, '$IPNS_NAME:/mfs/dir:$SECONDS[:$COUNT|$SIZE]')
		if not name:
			raise SettingError('"%s" names no IPNS name' % e)
		name = name if name.startswith('/ipns/') else '/ipns/' + name
		keep = keep or '3'
		item = {'entry': e, 'name': name, 'path': mfs_path(path, 'The directory of'), 'interval': parse_duration(interval)}
		if re.match(r'^\d+$', keep):
			item['keep_count'] = max(1, int(keep))
		else:
			item['keep_size'] = parse_size(keep)
		out.append(item)
	return out


def parse_share(value):
	out = []
	for e in entries(value):
		src, dst = fields(e, ':', 2, 2, '/path/in/container:/mfs/dir')
		if not src.startswith('/'):
			raise SettingError('The shared directory of "%s" is not an absolute path' % e)
		out.append({'entry': e, 'source': src.rstrip('/') or '/', 'path': mfs_path(dst, 'The MFS directory of')})
	return out


def parse_ips(value):
	out = []
	for e in entries(value):
		try:
			out.append(str(ipaddress.ip_address(e)))
		except ValueError:
			raise SettingError('"%s" is not an IP address' % e)
	return out


def parse_wanted(value):
	out = []
	for e in entries(value):
		cid, path = fields(e, ':', 2, 2, '$CID:/mfs/path')
		if not CID_RE.match(cid):
			raise SettingError('"%s" in "%s" is not a CID' % (cid, e))
		out.append({'entry': e, 'cid': cid, 'path': mfs_path(path, 'The MFS path of')})
	return out


def parse_peers(value):
	peers = {}
	for e in entries(value):
		m = re.match(r'^(/.*)?/p2p/([1-9A-HJ-NP-Za-km-z]+)$', e)
		if not m:
			raise SettingError('"%s" is not a multiaddr ending in /p2p/<peer ID>' % e)
		peer = peers.setdefault(m.group(2), {'id': m.group(2), 'addrs': []})
		if m.group(1):
			peer['addrs'].append(m.group(1))
	return list(peers.values())


def parse_ipns_publish(value):
	out = []
	for e in entries(value):
		path, key, interval, lifetime = fields(e, ':', 3, 4, '/mfs/path:$KEY_NAME:$SECONDS[:$LIFETIME_SECONDS]')
		if not KEY_NAME_RE.match(key) or key == 'self':
			raise SettingError('"%s" in "%s" is not a key name of its own: letters, digits, . _ - (self is the node\'s key)' % (key, e))
		item = {'entry': e, 'path': mfs_path(path, 'The published path of'), 'key': key, 'interval': parse_duration(interval)}
		if lifetime:
			item['lifetime'] = parse_duration(lifetime)
		out.append(item)
	return out


def parse_optional(parser):
	return lambda value: parser(value) if value.strip() else None


def parse_p2p_listen(value):
	out = []
	for e in entries(value):
		name, target = fields(e, '|', 2, 2, 'name|host:port')
		if not P2P_NAME_RE.match(name):
			raise SettingError('"%s" in "%s" is not a service name: letters, digits, . _ -' % (name, e))
		m = re.match(r'^\[?([^\]]+?)\]?:(\d+)$', target)
		if not m:
			raise SettingError('"%s" in "%s" is not host:port' % (target, e))
		out.append({'entry': e, 'protocol': '/x/' + name, 'target': host_port_multiaddr(m.group(1), m.group(2))})
	return out


def host_port_multiaddr(host, port):
	try:
		ip = ipaddress.ip_address(host)
		return '/ip%d/%s/tcp/%s' % (ip.version, ip, port)
	except ValueError:
		return '/dns/%s/tcp/%s' % (host, port)


def parse_p2p_forward(value):
	out = []
	for e in entries(value):
		name, listen, peer = fields(e, '|', 3, 3, 'name|/ip4/<address>/tcp/<port>|/p2p/<peer ID>')
		if not P2P_NAME_RE.match(name):
			raise SettingError('"%s" in "%s" is not a service name: letters, digits, . _ -' % (name, e))
		if not re.match(r'^/ip[46]/[^/]+/tcp/\d+$', listen):
			raise SettingError('"%s" in "%s" is not a listen address like /ip4/0.0.0.0/tcp/3000' % (listen, e))
		if not re.match(r'^(/.*)?/p2p/[1-9A-HJ-NP-Za-km-z]+$', peer):
			raise SettingError('"%s" in "%s" does not end in /p2p/<peer ID>' % (peer, e))
		out.append({'entry': e, 'protocol': '/x/' + name, 'listen': listen, 'target': peer})
	return out


DAV_PORT = 5082
TAKEN_PORTS = {4001: 'the IPFS swarm', 5001: 'the Kubo API', 5080: 'the web interface', 5081: 'the chat inside the container',
	8080: 'the gateway of Kubo inside the container', 15080: 'the web interface inside the container',
	15082: 'WebDAV inside the container'}


def parse_dav(value):
	"""false (or empty): off; true, then options: ro (the default) or rw, nomfs, port=<port>.
	None, or {'port', 'write', 'mfs'}."""
	words = entries(value)
	if not words:
		return None
	try:
		on = parse_bool(words[0])
	except SettingError:
		raise SettingError('IPFS_DAV "%s" does not start with true or false: true, true,rw, true,nomfs, true,port=6000' % value)
	if not on:
		if words[1:]:
			raise SettingError('IPFS_DAV "%s": options come after true (true,rw), not after false' % value)
		return None
	cfg = {'port': DAV_PORT, 'write': False, 'mfs': True}
	modes = set()
	for o in words[1:]:
		ol = o.lower()
		if ol in ('ro', 'rw'):
			modes.add(ol)
		elif ol == 'nomfs':
			cfg['mfs'] = False
		elif ol.startswith('port='):
			if not re.fullmatch(r'\d{1,5}', ol[5:]) or not 1 <= int(ol[5:]) <= 65535:
				raise SettingError('"%s" in IPFS_DAV is not a port: port=1..65535, like port=6000' % o)
			cfg['port'] = int(ol[5:])
			if cfg['port'] in TAKEN_PORTS:
				raise SettingError('Port %d is %s: choose another for IPFS_DAV, like port=6000' % (cfg['port'], TAKEN_PORTS[cfg['port']]))
		else:
			raise SettingError('"%s" is not an option of IPFS_DAV: ro, rw, nomfs or port=<port>' % o)
	if len(modes) > 1:
		raise SettingError('IPFS_DAV has both ro and rw: choose one')
	cfg['write'] = modes == {'rw'}
	if cfg['write'] and not cfg['mfs']:
		raise SettingError('IPFS_DAV has rw and nomfs: rw makes /mfs writable, which nomfs turns off; /ipfs and /ipns are read-only anyway')
	return cfg


def parse_flags(value):
	try:
		return shlex.split(value)
	except ValueError as e:
		raise SettingError('The daemon flags "%s" can not be split like a shell would: %s' % (value, e))


CRON_FIELD = re.compile(r'^[0-9*/,-]+$')


def parse_cron(value):
	"""Lines in crontab form, "<minute> <hour> <day> <month> <weekday> <shell command>", or
	entries "/path/to/script:<minute> <hour> <day> <month> <weekday>" separated by ";"."""
	from . import cron
	out = []
	for line in value.split('\n'):
		line = line.strip()
		if not line or line.startswith('#'):
			continue
		words = line.split()
		if len(words) > 5 and all(CRON_FIELD.match(w) for w in words[:5]):
			spec = ' '.join(words[:5])
			command = line.split(None, 5)[5]
			out.append({'entry': line, 'script': command, 'spec': spec, 'match': cron.parse(spec)})
			continue
		for e in entries(line, ';'):
			if ':' not in e:
				raise SettingError('"%s" does not have the form <minute> <hour> <day> <month> <weekday> <command>, or /path/to/script:<minute> <hour> <day> <month> <weekday>' % e)
			script, spec = e.split(':', 1)
			out.append({'entry': e, 'script': script.strip(), 'spec': spec.strip(), 'match': cron.parse(spec)})
	return out


def parse_auths(value):
	users = {}
	for e in entries(value):
		if ':' not in e:
			raise SettingError('An entry of IPFS_WEB_AUTHS has no user:hash form')
		user, hashed = e.split(':', 1)
		if not re.match(r'^\$2[aby]\$\d\d\$.{53}$', hashed):
			raise SettingError('The hash of %s in IPFS_WEB_AUTHS is not a bcrypt hash ($2y$...): make one with "interplanetar hash %s" or "htpasswd -nbB %s <password>"' % (user, user, user))
		users[user] = hashed
	return users


def S(key, title, parse, default='', editable=True, restart=False, separator=',', fields=None, example='', help=''):
	return {'key': key, 'title': title, 'parse': parse, 'default': default, 'editable': editable,
		'restart': restart, 'separator': separator, 'fields': fields, 'example': example, 'help': help}


SETTINGS = [
	S('IPFS_IPNS_FOLLOW', 'Follow IPNS names', parse_ipns_follow,
		fields=[{'name': 'IPNS name', 'sep': ':'}, {'name': 'MFS directory', 'sep': ':'}, {'name': 'refresh seconds', 'sep': ':'}, {'name': 'keep: count or size', 'sep': ':', 'optional': True}],
		example='k51qzi5uqu5dl...:/ipnsfollow/sync_stuffs:600:3,k51qzi5uqu5dm...:/ipnsfollow/tinys:100:500MB',
		help='Resolves each IPNS name every refresh interval; a new value is fetched completely and copied to <dir>/YYYY-MM-DD_HH:MM:SS_<CID>, and <dir>/latest is the newest. Keeps the newest <count> versions (3 by default), or with a size (500MB) the newest versions whose sizes add up to at most that, each version counted with its own size.'),
	S('IPFS_SHARE', 'Share directories without copying', parse_share,
		fields=[{'name': 'directory in the container', 'sep': ':'}, {'name': 'MFS directory', 'sep': ':'}],
		example='/mnt/storage/share:/shared/share,/mnt/storage/files:/shared/files',
		help='Adds the files of the directory with --nocopy (the filestore: the blocks are read from the file, not copied into the repository) and mirrors them into the MFS directory; inotify adds new and changed files and removes deleted ones. Only files under the parent directory of IPFS_PATH can be shared.'),
	S('IPFS_ADVERTISE_IPS', 'Extra advertised IPs', parse_ips, restart=True,
		fields=[{'name': 'IP address'}],
		example='192.168.255.8,10.0.8.1',
		help='Addresses the node announces besides its own (Addresses.AppendAnnounce), on the swarm port 4001, TCP and QUIC. Takes effect after a restart of the node.'),
	S('IPFS_WANTED_CIDS', 'Wanted CIDs', parse_wanted,
		fields=[{'name': 'CID', 'sep': ':'}, {'name': 'MFS path', 'sep': ':'}],
		example='bafybeigdyrzt5sfp7udm7hu76uh7y26nf3efuylqabf3oclgtqy55fbzdi:/wanted/rare.pdf',
		help='Keeps asking the network for each CID until all of it has arrived, then copies it to the MFS path. The status shows which are still pending.'),
	S('IPFS_FORCED_PEERS', 'Forced peering', parse_peers,
		fields=[{'name': 'multiaddr ending in /p2p/<peer ID>'}],
		example='/ip4/192.168.5.12/tcp/4001/p2p/12D3KooW...,/ip4/10.0.8.44/udp/4001/quic-v1/p2p/12D3KooW...',
		help='Peers the node keeps connected (Peering.Peers), and dials again every minute when they are not.'),
	S('IPFS_EXPOSE_API', 'Expose the Kubo API', parse_bool, default='false', restart=True,
		example='true',
		help='true: the Kubo RPC API listens on port 5001 of every interface instead of only inside the container. Anyone reaching it controls the node completely and without a password: do this only on a network you trust, for a tool that needs it.'),
	S('IPFS_IPNS_PUBLISH', 'Publish MFS paths on IPNS', parse_ipns_publish,
		fields=[{'name': 'MFS path', 'sep': ':'}, {'name': 'key name', 'sep': ':'}, {'name': 'every seconds', 'sep': ':'}, {'name': 'valid for seconds', 'sep': ':', 'optional': True}],
		example='/:mfs_root:400:3600,/wanted:wanteds:600',
		help='Creates the key if it does not exist and publishes the CID of the MFS path under it every interval, valid for the lifetime (Kubo\'s default when not given).'),
	S('IPFS_GC_INTERVAL', 'Garbage collection', parse_optional(parse_duration),
		example='12h',
		help='Runs the garbage collection of the repository (ipfs repo gc) this often, the first time one interval after the start. Empty: never.'),
	S('IPFS_TC_INGRESS_LIMIT', 'Incoming traffic limit', parse_optional(parse_size),
		example='20MB',
		help='Limits what the main interface of the container receives, in bytes per second (20MB = 20 MiB/s). Needs the NET_ADMIN capability. Empty: no limit.'),
	S('IPFS_TC_EGRESS_LIMIT', 'Outgoing traffic limit', parse_optional(parse_size),
		example='20MB',
		help='Limits what the main interface of the container sends, in bytes per second. Needs the NET_ADMIN capability. Empty: no limit.'),
	S('IPFS_P2P_LISTEN', 'P2P listen', parse_p2p_listen,
		fields=[{'name': 'service name', 'sep': '|'}, {'name': 'target host:port', 'sep': '|'}],
		example='vpn|vpn.home.intra.net:1194,web|localhost:80',
		help='Other peers can open the service /x/<name> of this node; each such stream is connected to host:port.'),
	S('IPFS_P2P_FORWARD', 'P2P forward', parse_p2p_forward,
		fields=[{'name': 'service name', 'sep': '|'}, {'name': 'listen address', 'sep': '|'}, {'name': '/p2p/<peer ID>', 'sep': '|'}],
		example='vpn|/ip4/0.0.0.0/tcp/3000|/p2p/12D3KooW...',
		help='Listens on the address in the container and connects each connection to the service /x/<name> of the peer. Use /ip4/0.0.0.0 and publish the port to reach it from outside the container.'),
	S('IPFS_DAV', 'WebDAV', parse_dav, default='false',
		example='true,rw,port=5082',
		help='true: WebDAV on port 5082 with /ipfs/<CID>/... and /ipns/<name>/... (read-only, content addressed) and /mfs/... (the MFS, read-only unless rw). Options after true, separated by commas: ro (the default) or rw, nomfs (no /mfs), port=<port>. Same users as the web interface. false: off.'),
	S('IPFS_DAEMON_FLAGS', 'Daemon flags', parse_flags, restart=True,
		example='--enable-gc --routing=autoclient',
		help='Extra flags of "ipfs daemon". Takes effect after a restart of the node.'),
	S('IPFS_CHAT_KEEP', 'Chat history', parse_size, default='100KB',
		example='100KB',
		help='How much of the conversation with each peer is kept.'),
	S('IPFS_SCRIPT_BEFORE', 'Script before the start', str, editable=False,
		help='Run before every start of the daemon, after the repository is initialised and configured. The path of an executable file, or shell commands (one line or many) that bash runs.'),
	S('IPFS_SCRIPT_ONLINE', 'Script when online', str, editable=False,
		help='Run every time the daemon has started and answers. A path or shell commands, as the script before the start.'),
	S('IPFS_SCRIPT_CLEANUP', 'Script before the stop', str, editable=False,
		help='Run when the container is stopped, while the daemon still runs. A path or shell commands, as the script before the start.'),
	S('IPFS_SCRIPT_EXIT', 'Script after the stop', str, editable=False,
		help='Run after the daemon has stopped, before the container exits. A path or shell commands, as the script before the start.'),
	S('IPFS_SCRIPT_CRON', 'Scheduled scripts', parse_cron, editable=False, separator=';',
		example='* * * * * /builtin/refresh_advertise_ip\n0 3 * * * ipfs repo verify',
		help='Run on a cron schedule (minute hour day month weekday, in UTC) by interplanetar itself; their output is in the cron log. One job per line in crontab form, "<minute> <hour> <day> <month> <weekday> <shell command>", or entries /path/to/script:<minute> <hour> <day> <month> <weekday> separated by ";".'),
	S('IPFS_WEB_AUTHS', 'Web users', parse_auths, editable=False,
		example='admin:$2y$05$...',
		help='user:bcrypt-hash pairs of the web interface and the HTTP API. Empty: no password is asked.'),
]

BY_KEY = {s['key']: s for s in SETTINGS}


def parse(key, value):
	return BY_KEY[key]['parse'](value)


def restart_signature(values):
	return {k: values.get(k, '') for k, s in BY_KEY.items() if s['restart']}


def add_entry(key, value, entry):
	s = BY_KEY[key]
	current = entries(value, s['separator'])
	entry = entry.strip()
	if entry in current:
		return value, False
	return s['separator'].join(current + [entry]), True


def remove_entry(key, value, entry):
	s = BY_KEY[key]
	current = entries(value, s['separator'])
	if entry.strip() not in current:
		return value, False
	return s['separator'].join(e for e in current if e != entry.strip()), True


class Settings:
	"""The current values, saved to settings.json on every change. Listeners get (key, value)."""

	def __init__(self, environ=None):
		self.lock = threading.Lock()
		self.listeners = []
		environ = os.environ if environ is None else environ
		directory = state.home('settings')
		self.path = os.path.join(directory, 'settings.json')
		self.env_path = os.path.join(directory, 'env.json')
		stored = state.read_json(self.path, {})
		seen = state.read_json(self.env_path, {})
		self.values = {}
		self.errors = {}
		env = {}
		for key, s in BY_KEY.items():
			env[key] = environ.get(key, s['default'])
			if not s['editable'] or key not in stored or env[key] != seen.get(key):
				self.values[key] = env[key]
			else:
				self.values[key] = stored[key]
			try:
				s['parse'](self.values[key])
			except SettingError as e:
				self.errors[key] = str(e)
		state.write_json(self.path, {k: v for k, v in self.values.items() if BY_KEY[k]['editable']})
		state.write_json(self.env_path, {k: v for k, v in env.items() if BY_KEY[k]['editable']})

	def get(self, key):
		with self.lock:
			value = self.values[key]
		try:
			return BY_KEY[key]['parse'](value)
		except SettingError:
			return BY_KEY[key]['parse'](BY_KEY[key]['default'])

	def raw(self, key):
		with self.lock:
			return self.values[key]

	def snapshot(self):
		with self.lock:
			return dict(self.values)

	def set(self, key, value):
		if key not in BY_KEY:
			raise SettingError('There is no setting %s' % key)
		if not BY_KEY[key]['editable']:
			raise SettingError('%s is set only by the environment of the container: change it there and recreate the container' % key)
		value = value.strip()
		BY_KEY[key]['parse'](value)
		with self.lock:
			self.values[key] = value
			self.errors.pop(key, None)
			state.write_json(self.path, {k: v for k, v in self.values.items() if BY_KEY[k]['editable']})
		for listener in self.listeners:
			listener(key, value)
