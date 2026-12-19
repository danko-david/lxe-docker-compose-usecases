import os
import unittest

from common import TempRepo
from interplanetar_lib import node, settings as S, state


class Scripts(TempRepo):
	def setUp(self):
		super().setUp()
		self.log = state.Log('scripts')
		self.out = os.path.join(self.tmp.name, 'out')

	def read(self):
		with open(self.out) as f:
			return f.read()

	def logged(self):
		return ''.join(state.tail('scripts', 'log', 100))

	def test_a_path_runs_the_executable_file(self):
		script = os.path.join(self.tmp.name, 'before.sh')
		with open(script, 'w') as f:
			f.write('#!/bin/sh\necho from the file > %s\n' % self.out)
		os.chmod(script, 0o755)
		self.assertTrue(node.run_command(script, 'IPFS_SCRIPT_BEFORE', self.log))
		self.assertEqual(self.read(), 'from the file\n')

	def test_a_path_that_is_not_executable_names_the_way_out(self):
		self.assertFalse(node.run_command('/scripts/missing.sh', 'IPFS_SCRIPT_BEFORE', self.log))
		self.assertIn('not an executable file: mount it into the container and chmod +x it, or write the shell commands themselves', self.logged())

	def test_a_command_line_runs_in_bash(self):
		self.assertTrue(node.run_command('echo one line > %s' % self.out, 'IPFS_SCRIPT_BEFORE', self.log))
		self.assertEqual(self.read(), 'one line\n')

	def test_lines_run_as_a_script_and_their_output_is_logged(self):
		value = 'set -e\n# say it\necho first\nfor i in 1 2; do echo "line $i"; done >> %s\n' % self.out
		self.assertTrue(node.run_command(value, 'IPFS_SCRIPT_ONLINE', self.log))
		self.assertEqual(self.read(), 'line 1\nline 2\n')
		self.assertIn('echo first: first', self.logged())

	def test_a_failing_command_is_reported(self):
		self.assertFalse(node.run_command('exit 3', 'IPFS_SCRIPT_EXIT', self.log))
		self.assertIn('IPFS_SCRIPT_EXIT (exit 3) exited with 3', ''.join(state.tail('scripts', 'error.log', 10)))


class CronLines(unittest.TestCase):
	def test_crontab_lines_carry_shell_commands(self):
		jobs = S.parse_cron('# comment\n*/5 * * * * ipfs repo stat; echo done\n0 3 * * 1-5 /scripts/backup.sh --full\n')
		self.assertEqual([(j['spec'], j['script']) for j in jobs],
			[('*/5 * * * *', 'ipfs repo stat; echo done'), ('0 3 * * 1-5', '/scripts/backup.sh --full')])

	def test_crontab_lines_and_path_entries_mix(self):
		jobs = S.parse_cron('* * * * * /builtin/refresh_advertise_ip\n/scripts/a.sh:10 * * * *;/scripts/b.sh:20 * * * *')
		self.assertEqual([j['script'] for j in jobs], ['/builtin/refresh_advertise_ip', '/scripts/a.sh', '/scripts/b.sh'])

	def test_a_line_of_neither_form_is_refused(self):
		with self.assertRaisesRegex(S.SettingError, '<minute> <hour> <day> <month> <weekday> <command>'):
			S.parse_cron('every minute do something')


if __name__ == '__main__':
	unittest.main()
