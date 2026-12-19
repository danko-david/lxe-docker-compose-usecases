# Shared by the unit tests: the controller's modules on the path, and a temporary IPFS_PATH so
# nothing touches a real repository.

import os
import sys
import tempfile
import unittest

LIB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'files', 'opt', 'interplanetar')
sys.path.insert(0, LIB)


class TempRepo(unittest.TestCase):
	def setUp(self):
		self.tmp = tempfile.TemporaryDirectory()
		self.old_path = os.environ.get('IPFS_PATH')
		os.environ['IPFS_PATH'] = os.path.join(self.tmp.name, 'ipfs')

	def tearDown(self):
		if self.old_path is None:
			os.environ.pop('IPFS_PATH', None)
		else:
			os.environ['IPFS_PATH'] = self.old_path
		self.tmp.cleanup()
