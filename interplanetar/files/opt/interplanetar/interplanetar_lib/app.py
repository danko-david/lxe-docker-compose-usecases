# interplanetar run: the process under tini. Starts the respawner of the daemon, the scheduled
# features, the shares, the chat server, the web interface, WebDAV and nginx in front of both,
# applies a changed setting at once where the running daemon can take it, and on SIGTERM runs the
# cleanup script, stops the daemon and nginx and runs the exit script.

import os
import signal
import sys
import threading

from . import chat, dav, features, front, node, settings as S, shares, state, tc, web


class App:
	def __init__(self):
		self.log = state.Log('interplanetar')
		self.version = self.read_version()
		self.settings = S.Settings()
		for key, error in self.settings.errors.items():
			self.log.error('%s is not used: %s. Fix it in the environment or through the API (PUT /api/settings/%s)' % (key, error, key))
		self.node = node.Node(self.settings, state.Log('kubo'))
		self.features = features.Features(self.settings, self.node)
		self.shares = shares.Shares(self.settings, self.node)
		self.chat = chat.Chat(self.settings)
		self.tc = tc.TrafficControl(self.settings)
		token = web.ensure_token()
		self.front = front.Front(self.settings, token)
		self.dav = dav.Dav(self.settings, self.node, web.Auth(token))
		self.node.on_online.append(self.apply_p2p)
		self.node.on_online.append(lambda: self.when_online(self.features.peering_sync))
		self.settings.listeners.append(self.changed)

	def read_version(self):
		path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'version')
		return open(path).read().strip() if os.path.exists(path) else 'unknown'

	def apply_p2p(self):
		self.features.p2p_apply(extra=[(chat.PROTOCOL, '/ip4/127.0.0.1/tcp/%d' % chat.PORT, True)])

	def when_online(self, fn):
		if self.node.online:
			fn()

	def changed(self, key, value):
		"""A setting changed through the API: what the running daemon can take is applied now."""
		self.log.info('%s changed to "%s"' % (key, value))
		apply = {
			'IPFS_P2P_LISTEN': lambda: self.when_online(self.apply_p2p),
			'IPFS_P2P_FORWARD': lambda: self.when_online(self.apply_p2p),
			'IPFS_FORCED_PEERS': lambda: self.when_online(self.features.peering_sync),
			'IPFS_SHARE': self.shares.restart,
			'IPFS_TC_INGRESS_LIMIT': self.tc.apply,
			'IPFS_TC_EGRESS_LIMIT': self.tc.apply,
			'IPFS_DAV': self.dav_changed,
		}.get(key)
		if apply:
			apply()

	def dav_changed(self):
		self.dav.apply()
		self.front.reload()

	def stop(self, signum, frame):
		if self.node.stopping:
			return
		self.log.info('Stopping (signal %d)' % signum)
		node.run_script('IPFS_SCRIPT_CLEANUP', state.Log('scripts'))
		self.node.stop()

	def run(self):
		self.log.info('interplanetar %s, IPFS_PATH=%s' % (self.version, state.ipfs_path()))
		signal.signal(signal.SIGTERM, self.stop)
		signal.signal(signal.SIGINT, self.stop)
		self.tc.apply()
		self.dav.apply()
		for target in (self.chat.serve, lambda: web.serve(self), self.features.loop, self.front.run):
			threading.Thread(target=target, daemon=True).start()
		runner = threading.Thread(target=self.node.run, daemon=True)
		runner.start()
		while runner.is_alive():
			runner.join(1)
		self.front.stop()
		node.run_script('IPFS_SCRIPT_EXIT', state.Log('scripts'))
		self.log.info('Stopped')
		return 0


def main():
	return App().run()
