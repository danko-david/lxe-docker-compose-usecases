import base64
import json
import os
import unittest

from common import TempRepo
from interplanetar_lib import chat, settings as S, shares, tc, web

try:
	import bcrypt  # noqa: F401
	HAVE_BCRYPT = True
except ImportError:
	HAVE_BCRYPT = False


class SharePlan(unittest.TestCase):
	def test_an_unchanged_file_already_in_mfs_is_not_added_again(self):
		add, remove, _, _ = shares.plan({'a': (1, 5)}, set(), {'a': [1, 5, 'cidA']}, {'a': 'cidA'}, set())
		self.assertEqual((add, remove), ([], []))

	def test_a_changed_or_missing_file_is_added(self):
		add, _, _, _ = shares.plan({'a': (2, 6), 'b': (1, 1)}, set(), {'a': [1, 5, 'cidA']}, {'a': 'cidA'}, set())
		self.assertEqual(add, ['a', 'b'])

	def test_a_file_changed_in_mfs_by_hand_is_added_again(self):
		add, _, _, _ = shares.plan({'a': (1, 5)}, set(), {'a': [1, 5, 'cidA']}, {'a': 'other'}, set())
		self.assertEqual(add, ['a'])

	def test_what_is_gone_from_the_disk_is_removed_from_mfs_deepest_first(self):
		_, remove, remove_dirs, create_dirs = shares.plan({}, {'keep'}, {}, {'x/y/f': 'c'}, {'x', 'x/y', 'keep'})
		self.assertEqual(remove, ['x/y/f'])
		self.assertEqual(remove_dirs, ['x/y', 'x'])
		self.assertEqual(create_dirs, [])

	def test_an_empty_directory_is_made_in_mfs(self):
		_, _, _, create_dirs = shares.plan({}, {'empty'}, {}, {}, set())
		self.assertEqual(create_dirs, ['empty'])


class ShareCheck(TempRepo):
	def test_a_share_outside_the_parent_of_ipfs_path_is_refused_with_the_way_out(self):
		os.environ['IPFS_PATH'] = os.path.join(self.tmp.name, 'a', 'ipfs')
		outside = os.path.join(self.tmp.name, 'b')
		os.makedirs(outside)
		s = shares.Share({'entry': outside + ':/s', 'source': outside, 'path': '/s'}, None)
		self.assertIn('set IPFS_PATH one level under /', s.check())

	def test_a_share_that_is_not_mounted_names_the_mount(self):
		s = shares.Share({'entry': '/nowhere:/s', 'source': '/nowhere', 'path': '/s'}, None)
		self.assertIn('mount it there', s.check())

	def test_the_walk_does_not_follow_symbolic_links(self):
		src = os.path.join(self.tmp.name, 'src')
		os.makedirs(os.path.join(src, 'd'))
		with open(os.path.join(src, 'd', 'f'), 'w') as f:
			f.write('x')
		os.symlink('/etc', os.path.join(src, 'etc'))
		os.symlink('/etc/hostname', os.path.join(src, 'h'))
		files, dirs = shares.walk(src)
		self.assertEqual((list(files), dirs), (['d/f'], {'d'}))


class TrafficControl(unittest.TestCase):
	def test_limits_become_a_token_bucket_and_an_ingress_policer(self):
		cmds = [' '.join(c) for c in tc.commands('eth0', 1024 ** 2, 2 * 1024 ** 2)]
		self.assertIn('tc qdisc replace dev eth0 root tbf rate 2097152bps', cmds[0])
		self.assertTrue(any('police rate 1048576bps' in c for c in cmds))

	def test_no_limit_removes_what_was_there(self):
		self.assertEqual([' '.join(c) for c in tc.commands('eth0', None, None)],
			['tc qdisc del dev eth0 root', 'tc qdisc del dev eth0 ingress'])


class Chat(TempRepo):
	PEER = '12D3KooWHkubKDbi4NLgkKCarcGtF7nrevFCR8n2p5Ueyy6ZwPBj'

	def chat(self, keep='100KB'):
		return chat.Chat(S.Settings({'IPFS_CHAT_KEEP': keep}))

	def test_a_message_from_a_peer_is_kept(self):
		c = self.chat()
		self.assertIsNone(c.receive(self.PEER, json.dumps({'v': 1, 'text': 'hello'})))
		self.assertEqual([(m['dir'], m['text']) for m in c.messages(self.PEER)], [('in', 'hello')])

	def test_only_the_newest_messages_within_the_limit_are_kept(self):
		c = self.chat('1KB')
		for i in range(30):
			c.store(self.PEER, 'in', 'message %02d %s' % (i, 'x' * 50), 'now')
		msgs = c.messages(self.PEER)
		self.assertLess(len(msgs), 30)
		self.assertEqual(msgs[-1]['text'][:10], 'message 29')

	def test_a_peer_sending_too_often_is_refused(self):
		c = self.chat()
		answers = [c.receive(self.PEER, json.dumps({'text': 'x'})) for _ in range(chat.PER_MINUTE + 1)]
		self.assertIn('too many messages', answers[-1])

	def test_what_is_not_a_message_is_refused(self):
		self.assertEqual(self.chat().receive(self.PEER, 'hello'), 'not a chat message')
		self.assertEqual(self.chat().receive('../etc', json.dumps({'text': 'x'})), 'not a peer ID')


class Auth(unittest.TestCase):
	def header(self, user, password):
		return {'Authorization': 'Basic ' + base64.b64encode(('%s:%s' % (user, password)).encode()).decode()}

	def test_without_users_no_password_is_asked(self):
		self.assertTrue(web.Auth({}, 'token').check({}))

	@unittest.skipUnless(HAVE_BCRYPT, 'python3-bcrypt is not installed (apt install python3-bcrypt)')
	def test_a_user_logs_in_with_the_password_of_the_hash(self):
		import bcrypt
		hashed = bcrypt.hashpw(b'secret', bcrypt.gensalt(4)).decode().replace('$2b$', '$2y$')
		auth = web.Auth({'admin': hashed}, 'token')
		self.assertTrue(auth.check(self.header('admin', 'secret')))
		self.assertTrue(auth.check(self.header('admin', 'secret')))
		self.assertFalse(auth.check(self.header('admin', 'wrong')))
		self.assertFalse(auth.check(self.header('nobody', 'secret')))
		self.assertFalse(auth.check({}))

	def test_scripts_in_the_container_use_the_token(self):
		auth = web.Auth({'admin': '$2y$05$' + 'a' * 53}, 'token')
		self.assertTrue(auth.check({'X-Interplanetar-Token': 'token'}))
		self.assertFalse(auth.check({'X-Interplanetar-Token': 'other'}))


if __name__ == '__main__':
	unittest.main()
