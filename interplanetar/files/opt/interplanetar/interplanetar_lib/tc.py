# Traffic limits on the main interface of the container (the one of the default route) with tc:
# a token bucket for what it sends, a policer on the ingress qdisc for what it receives.
# Needs the NET_ADMIN capability.

import json
import subprocess

from . import state


def commands(iface, ingress, egress):
	"""The tc commands that make the limits those given (bytes per second, None: no limit)."""
	cmds = []
	if egress:
		burst = max(egress // 10, 32 * 1024)
		cmds.append(['tc', 'qdisc', 'replace', 'dev', iface, 'root', 'tbf', 'rate', '%dbps' % egress,
			'burst', str(burst), 'latency', '400ms'])
	else:
		cmds.append(['tc', 'qdisc', 'del', 'dev', iface, 'root'])
	cmds.append(['tc', 'qdisc', 'del', 'dev', iface, 'ingress'])
	if ingress:
		burst = max(ingress // 10, 32 * 1024)
		cmds.append(['tc', 'qdisc', 'add', 'dev', iface, 'ingress'])
		cmds.append(['tc', 'filter', 'add', 'dev', iface, 'parent', 'ffff:', 'protocol', 'all', 'u32',
			'match', 'u32', '0', '0', 'police', 'rate', '%dbps' % ingress, 'burst', str(burst), 'drop', 'flowid', ':1'])
	return cmds


def main_interface():
	out = subprocess.run(['ip', '-j', 'route', 'show', 'default'], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
	if out.returncode != 0:
		raise RuntimeError('ip route show default failed: %s' % out.stdout.strip())
	routes = json.loads(out.stdout or '[]')
	if not routes:
		raise RuntimeError('The container has no default route, so no main interface to limit')
	return routes[0]['dev']


class TrafficControl:
	def __init__(self, settings):
		self.settings = settings
		self.log = state.Log('tc')
		self.applied = False
		self.status = {'interface': None, 'ingress': None, 'egress': None, 'error': None}

	def apply(self):
		ingress = self.settings.get('IPFS_TC_INGRESS_LIMIT')
		egress = self.settings.get('IPFS_TC_EGRESS_LIMIT')
		if not ingress and not egress and not self.applied:
			return
		try:
			iface = main_interface()
		except RuntimeError as e:
			self.status['error'] = str(e)
			self.log.error(str(e))
			return
		self.status.update({'interface': iface, 'ingress': ingress, 'egress': egress, 'error': None})
		for cmd in commands(iface, ingress, egress):
			out = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
			if out.returncode == 0:
				continue
			if cmd[2] == 'del':
				continue
			error = '%s failed: %s' % (' '.join(cmd), out.stdout.strip())
			if 'Operation not permitted' in out.stdout:
				error += ' (give the container the NET_ADMIN capability: cap_add: [NET_ADMIN])'
			self.status['error'] = error
			self.log.error(error)
			return
		self.applied = True
		self.log.info('Limits on %s: in %s, out %s bytes/s' % (iface, ingress or 'none', egress or 'none'))
