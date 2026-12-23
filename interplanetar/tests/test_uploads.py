import io
import socket
import threading
import time
import unittest
from unittest import mock

from common import TempRepo
from interplanetar_lib import kubo


class FakeMfs:
	"""files/write, mv, rm and mkdir of Kubo, in memory. As Kubo does, a write that breaks off
	leaves what had arrived."""

	def __init__(self, **files):
		self.files = {'/' + k: v for k, v in files.items()}
		self.dirs = {'/'}

	def call(self, cmd, *args, http_body=None, **opts):
		if cmd == 'files/write':
			self.files[args[0]] = b''
			for chunk in http_body:
				self.files[args[0]] += chunk
			self.files[args[0]] = self.files[args[0]][len(http_body.head):-len(http_body.tail)]
		elif cmd == 'files/mv':
			self.files[args[1]] = self.files.pop(args[0])
		elif cmd == 'files/rm':
			if self.files.pop(args[0], None) is None:
				raise kubo.KuboError('file does not exist')
		elif cmd == 'files/mkdir':
			self.dirs.add(args[0])

	def ls(self, path):
		return [{'Name': p.strip('/'), 'Type': t} for t, paths in ((1, self.dirs), (2, self.files)) for p in paths if p != '/']


class Uploads(unittest.TestCase):
	def write(self, mfs, path, data, size):
		with mock.patch.object(kubo, 'call', mfs.call), mock.patch.object(kubo, 'ls', mfs.ls):
			kubo.write_file(path, io.BytesIO(data), size)

	def test_an_upload_replaces_the_file_and_leaves_nothing_else(self):
		mfs = FakeMfs(a=b'old')
		self.write(mfs, '/a', b'new one', 7)
		self.assertEqual(mfs.files, {'/a': b'new one'})

	def test_an_upload_that_breaks_off_keeps_the_old_file_and_leaves_nothing_else(self):
		mfs = FakeMfs(a=b'old')
		with self.assertRaisesRegex(kubo.KuboError, 'ended 97 bytes early'):
			self.write(mfs, '/a', b'new', 100)
		self.assertEqual(mfs.files, {'/a': b'old'})

	def test_a_file_does_not_replace_a_directory(self):
		mfs = FakeMfs()
		mfs.dirs.add('/docs')
		with self.assertRaisesRegex(kubo.KuboError, '/docs is a directory.*choose another name'):
			self.write(mfs, '/docs', b'x', 1)
		self.assertEqual(mfs.files, {})


class Cancelling(TempRepo):
	def test_cancel_breaks_off_a_request_kubo_does_not_answer(self):
		with socket.create_server(('127.0.0.1', 0)) as silent:
			with mock.patch.object(kubo, 'api_address', lambda: silent.getsockname()):
				cancel = kubo.Cancel()
				threading.Timer(0.3, cancel.cancel).start()
				start = time.time()
				with self.assertRaises(kubo.KuboError):
					kubo.call('files/stat', '/ipfs/bafy', timeout=30, cancel=cancel)
				self.assertLess(time.time() - start, 5)


if __name__ == '__main__':
	unittest.main()
