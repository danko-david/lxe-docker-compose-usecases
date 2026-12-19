import json
import os
import unittest

from common import TempRepo
from interplanetar_lib import settings as S


class Formats(unittest.TestCase):
	def test_ipns_follow_keeps_a_count_or_a_size(self):
		a, b = S.parse_ipns_follow('k51abc:/ipnsfollow/sync_stuffs:600:3,k51def:/ipnsfollow/tinys:100:500Mb,')
		self.assertEqual((a['name'], a['path'], a['interval'], a['keep_count']), ('/ipns/k51abc', '/ipnsfollow/sync_stuffs', 600, 3))
		self.assertEqual((b['interval'], b['keep_size']), (100, 500 * 1024 ** 2))

	def test_ipns_follow_keeps_three_versions_when_not_told(self):
		self.assertEqual(S.parse_ipns_follow('/ipns/example.com:/f:10m')[0]['keep_count'], 3)

	def test_ipns_follow_refuses_a_relative_directory(self):
		with self.assertRaisesRegex(S.SettingError, 'not an MFS path'):
			S.parse_ipns_follow('k51abc:follow:600')

	def test_share_pairs_a_container_directory_with_an_mfs_directory(self):
		self.assertEqual([(e['source'], e['path']) for e in S.parse_share('/mnt/storage/share:/shared/share,/mnt/storage/files/:/shared/files')],
			[('/mnt/storage/share', '/shared/share'), ('/mnt/storage/files', '/shared/files')])

	def test_advertised_ips_refuse_what_is_not_an_address(self):
		self.assertEqual(S.parse_ips('192.168.255.8, 10.0.8.1'), ['192.168.255.8', '10.0.8.1'])
		with self.assertRaisesRegex(S.SettingError, 'not an IP address'):
			S.parse_ips('192.168.255.8,host.example')

	def test_wanted_cids_refuse_what_is_not_a_cid(self):
		cid = 'bafkreicysg23kiwv34eg2d7qweipxwosdo2py4ldv42nbauguluen5v6am'
		self.assertEqual(S.parse_wanted(cid + ':/wanted/rare.pdf')[0]['path'], '/wanted/rare.pdf')
		with self.assertRaisesRegex(S.SettingError, 'is not a CID'):
			S.parse_wanted('hello:/wanted/rare.pdf')

	def test_forced_peers_group_the_addresses_of_a_peer(self):
		peers = S.parse_peers('/ip4/192.168.5.12/tcp/4001/p2p/12D3KooWA,/ip4/192.168.5.12/udp/4001/quic-v1/p2p/12D3KooWA,/ip4/10.0.8.44/udp/4001/p2p/12D3KooWB,')
		self.assertEqual(peers, [{'id': '12D3KooWA', 'addrs': ['/ip4/192.168.5.12/tcp/4001', '/ip4/192.168.5.12/udp/4001/quic-v1']},
			{'id': '12D3KooWB', 'addrs': ['/ip4/10.0.8.44/udp/4001']}])

	def test_ipns_publish_lifetime_is_optional(self):
		a, b = S.parse_ipns_publish('/:mfs_root:400:3600,/wanted:wanteds:600')
		self.assertEqual((a['path'], a['key'], a['interval'], a['lifetime']), ('/', 'mfs_root', 400, 3600))
		self.assertNotIn('lifetime', b)

	def test_ipns_publish_does_not_take_the_key_of_the_node(self):
		with self.assertRaisesRegex(S.SettingError, 'self'):
			S.parse_ipns_publish('/:self:400')

	def test_durations_and_sizes_take_units(self):
		self.assertEqual(S.parse_duration('12h'), 12 * 3600)
		self.assertEqual(S.parse_duration('600'), 600)
		self.assertEqual(S.parse_size('20MB'), 20 * 1024 ** 2)
		self.assertEqual(S.parse_size('100KB'), 100 * 1024)
		with self.assertRaisesRegex(S.SettingError, 'not a duration'):
			S.parse_duration('soon')

	def test_p2p_listen_turns_host_and_port_into_a_multiaddr(self):
		a, b = S.parse_p2p_listen('vpn|vpn.home.intra.net:1194,web|127.0.0.1:80')
		self.assertEqual((a['protocol'], a['target']), ('/x/vpn', '/dns/vpn.home.intra.net/tcp/1194'))
		self.assertEqual(b['target'], '/ip4/127.0.0.1/tcp/80')

	def test_p2p_forward_needs_a_listen_address_and_a_peer(self):
		e = S.parse_p2p_forward('vpn|/ip4/127.0.0.1/tcp/3000|/p2p/12D3KooWA')[0]
		self.assertEqual((e['protocol'], e['listen'], e['target']), ('/x/vpn', '/ip4/127.0.0.1/tcp/3000', '/p2p/12D3KooWA'))
		with self.assertRaisesRegex(S.SettingError, 'listen address'):
			S.parse_p2p_forward('vpn|127.0.0.1:3000|/p2p/12D3KooWA')

	def test_cron_entries_are_separated_by_semicolons(self):
		jobs = S.parse_cron('/scripts/minutes.sh:* *  * * *;/scripts/hours.sh:10 *  * * *;')
		self.assertEqual([(j['script'], j['spec']) for j in jobs], [('/scripts/minutes.sh', '* *  * * *'), ('/scripts/hours.sh', '10 *  * * *')])

	def test_web_users_need_bcrypt_hashes(self):
		h = '$2y$05$' + 'a' * 53
		self.assertEqual(S.parse_auths('user1:%s,user2:%s' % (h, h)), {'user1': h, 'user2': h})
		with self.assertRaisesRegex(S.SettingError, 'interplanetar hash user1'):
			S.parse_auths('user1:secret')

	def test_an_entry_is_added_and_removed_once(self):
		value, changed = S.add_entry('IPFS_ADVERTISE_IPS', '1.1.1.1', '2.2.2.2')
		self.assertEqual((value, changed), ('1.1.1.1,2.2.2.2', True))
		self.assertEqual(S.add_entry('IPFS_ADVERTISE_IPS', value, '2.2.2.2'), (value, False))
		self.assertEqual(S.remove_entry('IPFS_ADVERTISE_IPS', value, '1.1.1.1'), ('2.2.2.2', True))
		self.assertEqual(S.remove_entry('IPFS_ADVERTISE_IPS', '2.2.2.2', '3.3.3.3'), ('2.2.2.2', False))

	def test_only_some_settings_need_a_restart_of_the_daemon(self):
		self.assertEqual(sorted(S.restart_signature({})), ['IPFS_ADVERTISE_IPS', 'IPFS_DAEMON_FLAGS', 'IPFS_EXPOSE_API'])


class Persistence(TempRepo):
	def test_the_environment_sets_the_values_at_the_first_start(self):
		s = S.Settings({'IPFS_GC_INTERVAL': '12h'})
		self.assertEqual(s.get('IPFS_GC_INTERVAL'), 12 * 3600)
		self.assertEqual(s.raw('IPFS_CHAT_KEEP'), '100KB')

	def test_a_value_set_through_the_api_outlives_a_restart_with_the_same_environment(self):
		S.Settings({'IPFS_GC_INTERVAL': '12h'}).set('IPFS_GC_INTERVAL', '1h')
		self.assertEqual(S.Settings({'IPFS_GC_INTERVAL': '12h'}).raw('IPFS_GC_INTERVAL'), '1h')

	def test_a_changed_environment_wins_over_the_api(self):
		S.Settings({'IPFS_GC_INTERVAL': '12h'}).set('IPFS_GC_INTERVAL', '1h')
		self.assertEqual(S.Settings({'IPFS_GC_INTERVAL': '6h'}).raw('IPFS_GC_INTERVAL'), '6h')

	def test_the_api_refuses_a_value_it_can_not_read(self):
		s = S.Settings({})
		with self.assertRaisesRegex(S.SettingError, 'not an IP address'):
			s.set('IPFS_ADVERTISE_IPS', 'nope')
		self.assertEqual(s.raw('IPFS_ADVERTISE_IPS'), '')

	def test_scripts_and_users_are_set_only_by_the_environment(self):
		s = S.Settings({})
		with self.assertRaisesRegex(S.SettingError, 'only by the environment'):
			s.set('IPFS_SCRIPT_BEFORE', '/tmp/x')

	def test_a_wrong_value_in_the_environment_is_reported_and_not_used(self):
		s = S.Settings({'IPFS_ADVERTISE_IPS': 'nope'})
		self.assertIn('not an IP address', s.errors['IPFS_ADVERTISE_IPS'])
		self.assertEqual(s.get('IPFS_ADVERTISE_IPS'), [])

	def test_settings_are_kept_in_a_json_file_of_the_repository(self):
		S.Settings({'IPFS_GC_INTERVAL': '12h'})
		with open(os.path.join(os.environ['IPFS_PATH'], 'lxe-interplanetar', 'settings', 'settings.json')) as f:
			self.assertEqual(json.load(f)['IPFS_GC_INTERVAL'], '12h')


if __name__ == '__main__':
	unittest.main()
