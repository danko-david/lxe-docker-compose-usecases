# Chat between interplanetar nodes over libp2p stream mounting. The node listens on the protocol
# /x/lxe-interplanetar-chat/1 and hands each stream to a TCP server on 127.0.0.1, with the peer ID
# of the sender as the first line (p2p listen --report-peer-id). A message is one JSON object
# {"v": 1, "text": ..., "at": ...} on one line, answered with "ok\n". Sending opens a forward to the peer on
# a free local port for one message. The conversation with each peer is kept in
# chat/<peer ID>.jsonl, trimmed to IPFS_CHAT_KEEP bytes.

import json
import os
import re
import socket
import socketserver
import threading
import time

from . import kubo, state

PROTOCOL = '/x/lxe-interplanetar-chat/1'
PORT = 5081
MAX_TEXT = 4096
PER_MINUTE = 30
PEER_RE = re.compile(r'^[1-9A-HJ-NP-Za-km-z]{30,}$')


class Chat:
	def __init__(self, settings):
		self.settings = settings
		self.log = state.Log('chat')
		self.lock = threading.Lock()
		self.recent = {}

	def path(self, peer):
		return os.path.join(state.home('chat'), peer + '.jsonl')

	def store(self, peer, direction, text, at):
		line = json.dumps({'peer': peer, 'dir': direction, 'text': text, 'at': at}) + '\n'
		keep = self.settings.get('IPFS_CHAT_KEEP')
		with self.lock:
			p = self.path(peer)
			with open(p, 'a') as f:
				f.write(line)
			if os.path.getsize(p) > keep:
				with open(p) as f:
					lines = f.readlines()
				total, kept = 0, []
				for l in reversed(lines):
					total += len(l.encode())
					if total > keep:
						break
					kept.append(l)
				with open(p + '.tmp', 'w') as f:
					f.writelines(reversed(kept))
				os.replace(p + '.tmp', p)

	def peers(self):
		out = []
		for name in os.listdir(state.home('chat')):
			if name.endswith('.jsonl'):
				msgs = self.messages(name[:-6])
				out.append({'peer': name[:-6], 'messages': len(msgs), 'last': msgs[-1] if msgs else None})
		return sorted(out, key=lambda p: (p['last'] or {}).get('at', ''), reverse=True)

	def messages(self, peer):
		if not PEER_RE.match(peer) or not os.path.exists(self.path(peer)):
			return []
		with open(self.path(peer)) as f:
			return [json.loads(l) for l in f if l.strip()]

	def allowed(self, peer):
		now = time.time()
		with self.lock:
			times = [t for t in self.recent.get(peer, []) if now - t < 60]
			if len(times) >= PER_MINUTE:
				return False
			self.recent[peer] = times + [now]
			return True

	def receive(self, peer, data):
		if not PEER_RE.match(peer):
			return 'not a peer ID'
		try:
			msg = json.loads(data)
			text = str(msg['text'])
		except (ValueError, KeyError, TypeError):
			return 'not a chat message'
		if len(text.encode()) > MAX_TEXT:
			return 'longer than %d bytes' % MAX_TEXT
		if not self.allowed(peer):
			return 'too many messages, at most %d a minute' % PER_MINUTE
		self.store(peer, 'in', text, state.now_iso())
		self.log.info('Message from %s (%d bytes)' % (peer, len(text.encode())))
		return None

	def serve(self):
		chat = self

		class Handler(socketserver.StreamRequestHandler):
			def handle(self):
				self.connection.settimeout(30)
				peer = self.rfile.readline(200).decode('ascii', 'replace').strip()
				data = self.rfile.readline(MAX_TEXT * 8).decode('utf-8', 'replace')
				error = chat.receive(peer, data)
				self.wfile.write(b'ok\n' if not error else ('error: %s\n' % error).encode())
				self.wfile.flush()
				# the sender hangs up once it has the answer: closing first could lose the answer
				# in Kubo's stream
				try:
					self.rfile.read()
				except OSError:
					pass

		class Server(socketserver.ThreadingTCPServer):
			daemon_threads = True
			allow_reuse_address = True

		Server(('127.0.0.1', PORT), Handler).serve_forever()

	def send(self, peer, text):
		peer = peer.strip()
		if peer.startswith('/p2p/'):
			peer = peer[5:]
		if not PEER_RE.match(peer):
			raise ValueError('"%s" is not a peer ID (12D3KooW... or Qm...)' % peer)
		if not text or len(text.encode()) > MAX_TEXT:
			raise ValueError('A message has 1 to %d bytes' % MAX_TEXT)
		with socket.socket() as s:
			s.bind(('127.0.0.1', 0))
			port = s.getsockname()[1]
		listen = '/ip4/127.0.0.1/tcp/%d' % port
		kubo.call('p2p/forward', PROTOCOL, listen, '/p2p/' + peer)
		try:
			at = state.now_iso()
			with socket.create_connection(('127.0.0.1', port), timeout=60) as s:
				s.sendall(json.dumps({'v': 1, 'text': text, 'at': at}).encode() + b'\n')
				answer = s.makefile().readline().strip()
		finally:
			kubo.call('p2p/close', listen_address=listen)
		if answer != 'ok':
			raise ValueError('%s did not take the message: %s' % (peer, answer or 'no answer: it can not be reached, or it is not an interplanetar node with chat'))
		self.store(peer, 'out', text, at)
		self.log.info('Message to %s (%d bytes)' % (peer, len(text.encode())))
