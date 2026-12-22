# The respawner: initialises and configures the repository, runs "ipfs daemon", waits until it
# answers, and starts it again when it exits, at once when a restart was asked for, after a pause
# when it crashed. Settings that Kubo reads only at its start are written into its config before
# each start; need_restart tells when they differ from those the running daemon started with.

import json
import os
import subprocess
import threading
import time

from . import kubo, settings as S, state

CRASH_PAUSE = 10


def run_command(value, what, log):
	"""Runs a script: the path of an executable file, or shell commands (one line or many) that
	bash runs. Its output goes into the log; False when it failed. what: the setting it came from."""
	value = value.strip()
	if not value:
		return True
	if '\n' not in value and not any(c.isspace() for c in value) and value.startswith('/'):
		if not os.access(value, os.X_OK):
			log.error('%s: %s is not an executable file: mount it into the container and chmod +x it, or write the shell commands themselves' % (what, value))
			return False
		name, argv = os.path.basename(value), [value]
	else:
		lines = [l.strip() for l in value.splitlines() if l.strip()]
		first = next((l for l in lines if not l.startswith(('#', 'set '))), lines[0])
		name, argv = first if len(first) <= 40 else first[:37] + '...', ['/bin/bash', '-c', value]
	log.info('%s: running %s' % (what, name if argv[0] != '/bin/bash' else 'the shell commands: ' + name))
	with subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace') as proc:
		for line in proc.stdout:
			log.info('%s: %s' % (name, line.rstrip()))
	if proc.returncode != 0:
		log.error('%s (%s) exited with %d, see its output above' % (what, name, proc.returncode))
		return False
	return True


def run_script(env_key, log):
	"""Runs the script of the environment variable, if it is set."""
	return run_command(os.environ.get(env_key, ''), env_key, log)


def ipfs(*args, log):
	proc = subprocess.run(['ipfs'] + list(args), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
	if proc.returncode != 0:
		raise RuntimeError('ipfs %s failed: %s' % (' '.join(args), proc.stdout.strip()))
	return proc.stdout


class Node:
	def __init__(self, settings, log):
		self.settings = settings
		self.log = log
		self.proc = None
		self.online = False
		self.peer_id = None
		self.started_at = None
		self.restarts = 0
		self.applied = None
		self.stopping = False
		self.restart_requested = False
		self.last_exit = None
		self.on_online = []
		self.lock = threading.Lock()

	def status(self):
		signature = S.restart_signature(self.settings.snapshot())
		return {
			'online': self.online,
			'peer_id': self.peer_id,
			'pid': self.proc.pid if self.proc and self.proc.poll() is None else None,
			'started_at': state.now_iso(self.started_at) if self.started_at else None,
			'restarts': self.restarts,
			'last_exit': self.last_exit,
			'need_restart': self.applied is not None and signature != self.applied,
			'changed_since_start': sorted(k for k in signature if self.applied and signature[k] != self.applied.get(k)),
		}

	def prepare(self):
		if not os.path.exists(os.path.join(state.ipfs_path(), 'config')):
			self.log.info('No repository in %s yet: ipfs init' % state.ipfs_path())
			self.log.info(ipfs('init', '--empty-repo', log=self.log).strip())
		values = self.settings.snapshot()
		expose = S.parse_bool(values['IPFS_EXPOSE_API']) if 'IPFS_EXPOSE_API' not in self.settings.errors else False
		announce = []
		for ip in self.settings.get('IPFS_ADVERTISE_IPS'):
			v = 6 if ':' in ip else 4
			announce += ['/ip%d/%s/tcp/4001' % (v, ip), '/ip%d/%s/udp/4001/quic-v1' % (v, ip)]
		peering = [{'ID': p['id'], 'Addrs': p['addrs']} for p in self.settings.get('IPFS_FORCED_PEERS')]
		config = [
			('Addresses.API', json.dumps('/ip4/%s/tcp/5001' % ('0.0.0.0' if expose else '127.0.0.1'))),
			('Addresses.AppendAnnounce', json.dumps(announce)),
			('Peering.Peers', json.dumps(peering)),
			('Experimental.FilestoreEnabled', 'true'),
			('Experimental.Libp2pStreamMounting', 'true'),
		]
		for key, value in config:
			ipfs('config', '--json', key, value, log=self.log)
		self.applied = S.restart_signature(values)

	def run(self):
		while not self.stopping:
			try:
				self.prepare()
			except RuntimeError as e:
				hint = ''
				if 'permission denied' in str(e):
					hint = ' Files of %s belong to another user than %d: restart the container, which hands them over, or chown -R them.' % (state.ipfs_path(), os.getuid())
				self.log.error('Preparing the repository failed: %s.%s Trying again in %ds' % (e, hint, CRASH_PAUSE))
				time.sleep(CRASH_PAUSE)
				continue
			run_script('IPFS_SCRIPT_BEFORE', state.Log('scripts'))
			if self.stopping:
				break
			flags = self.settings.get('IPFS_DAEMON_FLAGS')
			cmd = ['ipfs', 'daemon', '--migrate=true'] + flags
			self.log.info('Starting: %s' % ' '.join(cmd))
			with self.lock:
				self.restart_requested = False
				self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace')
			self.started_at = time.time()
			threading.Thread(target=self._pipe_output, args=(self.proc,), daemon=True).start()
			threading.Thread(target=self._wait_online, args=(self.proc,), daemon=True).start()
			code = self.proc.wait()
			self.online = False
			self.last_exit = {'code': code, 'at': state.now_iso()}
			if self.stopping:
				self.log.info('The daemon stopped (%d)' % code)
				break
			self.restarts += 1
			if self.restart_requested:
				self.log.info('The daemon stopped for a restart (%d)' % code)
				continue
			self.log.error('The daemon exited with %d, see the kubo log above; starting it again in %ds' % (code, CRASH_PAUSE))
			time.sleep(CRASH_PAUSE)

	def _pipe_output(self, proc):
		for line in proc.stdout:
			self.log.info(line.rstrip())

	def _wait_online(self, proc):
		while proc.poll() is None and not self.stopping:
			try:
				self.peer_id = kubo.call('id', timeout=5)['ID']
				break
			except (kubo.KuboError, OSError):
				time.sleep(1)
		if proc.poll() is not None or self.stopping:
			return
		self.online = True
		self.log.info('Online as %s' % self.peer_id)
		run_script('IPFS_SCRIPT_ONLINE', state.Log('scripts'))
		for callback in self.on_online:
			try:
				callback()
			except Exception as e:
				self.log.error('Setting up after the start failed: %s' % e)

	def restart(self):
		with self.lock:
			if not self.proc or self.proc.poll() is not None:
				return False
			self.restart_requested = True
			self.log.info('Restart requested')
			self.proc.terminate()
			return True

	def stop(self, timeout=60):
		self.stopping = True
		with self.lock:
			proc = self.proc
		if proc and proc.poll() is None:
			proc.terminate()
			try:
				proc.wait(timeout)
			except subprocess.TimeoutExpired:
				self.log.error('The daemon did not stop in %ds: killing it' % timeout)
				proc.kill()
				proc.wait()
