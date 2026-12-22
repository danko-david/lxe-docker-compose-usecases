import hashlib
import http.client
import os
import re
import socket
import unittest

from common import TempRepo
from interplanetar_lib import dav, front, settings as S, web


class Format(unittest.TestCase):
	def test_dav_is_off_by_default(self):
		self.assertIsNone(S.parse_dav(S.BY_KEY['IPFS_DAV']['default']))
		self.assertIsNone(S.parse_dav(''))

	def test_true_alone_serves_mfs_read_only_on_port_5082(self):
		self.assertEqual(S.parse_dav('true'), {'port': 5082, 'write': False, 'mfs': True})

	def test_rw_makes_mfs_writable(self):
		self.assertTrue(S.parse_dav('true,rw')['write'])
		self.assertFalse(S.parse_dav('true,ro')['write'])

	def test_nomfs_leaves_out_mfs(self):
		self.assertFalse(S.parse_dav('true,nomfs')['mfs'])

	def test_port_chooses_another_port_and_options_combine(self):
		self.assertEqual(S.parse_dav('true, rw, port=6000'), {'port': 6000, 'write': True, 'mfs': True})

	def test_an_unknown_option_is_refused_with_the_known_ones(self):
		with self.assertRaisesRegex(S.SettingError, 'ro, rw, nomfs or port=<port>'):
			S.parse_dav('true,readwrite')

	def test_ro_and_rw_together_are_refused(self):
		with self.assertRaisesRegex(S.SettingError, 'both ro and rw'):
			S.parse_dav('true,ro,rw')

	def test_rw_without_mfs_is_refused(self):
		with self.assertRaisesRegex(S.SettingError, 'nomfs turns off'):
			S.parse_dav('true,rw,nomfs')

	def test_a_port_of_the_node_or_no_port_is_refused(self):
		with self.assertRaisesRegex(S.SettingError, 'the web interface'):
			S.parse_dav('true,port=5080')
		with self.assertRaisesRegex(S.SettingError, 'the chat'):
			S.parse_dav('true,port=5081')
		with self.assertRaisesRegex(S.SettingError, 'is not a port'):
			S.parse_dav('true,port=70000')

	def test_options_after_false_are_refused(self):
		with self.assertRaisesRegex(S.SettingError, 'after true'):
			S.parse_dav('false,rw')


def cid(data):
	return 'bafy' + hashlib.sha1(repr(data).encode()).hexdigest()


class FakeStore:
	"""The node as dav sees it, in memory: path -> bytes, or None for a directory."""

	def __init__(self):
		self.mfs = {'/': None, '/docs': None, '/docs/a.txt': b'hello mfs'}
		self.ipfs = {'/ipfs/bafydir': None, '/ipfs/bafydir/hello.txt': b'hello world', '/ipfs/bafydir/sub': None}
		self.names = {'k51self': '/ipfs/bafydir'}

	def table(self, loc):
		return self.mfs if loc.kind == 'mfs' else self.ipfs

	def target(self, loc):
		if loc.kind == 'ipns':
			name, _, rest = loc.path[len('/ipns/'):].partition('/')
			if name not in self.names:
				raise dav.NotFound('could not resolve name')
			return self.names[name] + ('/' + rest if rest else '')
		return loc.path

	def stat(self, loc):
		path, t = self.target(loc), self.table(loc)
		if path not in t:
			raise dav.NotFound('file does not exist')
		return {'dir': t[path] is None, 'size': len(t[path] or b''), 'cid': cid(t[path] if t[path] is not None else path)}

	def list(self, loc):
		path, t = self.target(loc).rstrip('/'), self.table(loc)
		out = []
		for p, v in sorted(t.items()):
			if p != path and p.rpartition('/')[0] == path:
				out.append({'name': p.rpartition('/')[2], 'dir': v is None, 'size': len(v or b''), 'cid': cid(v)})
		return out

	def read(self, loc, offset, length):
		data = self.table(loc)[self.target(loc)]
		return iter([data[offset:offset + length]])

	def keys(self):
		return list(self.names)

	def write(self, loc, fileobj, size):
		self.mfs[loc.path] = fileobj.read(size)

	def mkdir(self, loc):
		self.mfs[loc.path] = None

	def rm(self, loc):
		for p in [p for p in self.mfs if p == loc.path or p.startswith(loc.path + '/')]:
			del self.mfs[p]

	def mv(self, src, dst):
		self.cp(src, dst)
		self.rm(src)

	def cp(self, src, dst):
		path, t = self.target(src), self.table(src)
		for p, v in list(t.items()):
			if p == path or p.startswith(path + '/'):
				self.mfs[dst.path + p[len(path):]] = v


class FakeSettings:
	def __init__(self, value):
		self.value = value

	def get(self, key):
		return S.parse_dav(self.value)


class FakeNode:
	online = True


class DavCase(TempRepo):
	SETTING = 'true,rw'
	TOKEN = 'token'

	def setUp(self):
		super().setUp()
		self.store = FakeStore()
		self.node = FakeNode()
		self.dav = dav.Dav(FakeSettings(self.SETTING), self.node, web.Auth('token'), self.store, port=0)
		self.dav.apply()

	def tearDown(self):
		self.dav.server.shutdown()
		self.dav.server.server_close()
		super().tearDown()

	def req(self, method, path, body=None, **headers):
		conn = http.client.HTTPConnection('127.0.0.1', self.dav.port(), timeout=10)
		conn.request(method, path, body=body, headers=dict(headers, **{'X-Interplanetar-Token': self.TOKEN}))
		resp = conn.getresponse()
		data = resp.read()
		conn.close()
		return resp.status, resp, data

	def hrefs(self, data):
		return re.findall(r'<D:href>([^<]*)</D:href>', data.decode())


class Reading(DavCase):
	SETTING = 'true'

	def test_the_root_lists_ipfs_ipns_and_mfs(self):
		status, _, data = self.req('PROPFIND', '/', Depth='1')
		self.assertEqual(status, 207)
		self.assertEqual(self.hrefs(data), ['/', '/ipfs/', '/ipns/', '/mfs/'])

	def test_a_directory_under_ipfs_lists_its_entries_with_their_cids_as_etags(self):
		status, _, data = self.req('PROPFIND', '/ipfs/bafydir', Depth='1')
		self.assertEqual(status, 207)
		self.assertEqual(self.hrefs(data), ['/ipfs/bafydir/', '/ipfs/bafydir/hello.txt', '/ipfs/bafydir/sub/'])
		self.assertIn('<D:getetag>"%s"</D:getetag>' % cid(b'hello world'), data.decode())
		self.assertIn('<D:getcontentlength>11</D:getcontentlength>', data.decode())

	def test_a_file_under_ipfs_is_read(self):
		status, resp, data = self.req('GET', '/ipfs/bafydir/hello.txt')
		self.assertEqual((status, data), (200, b'hello world'))
		self.assertEqual(resp.getheader('ETag'), '"%s"' % cid(b'hello world'))

	def test_a_range_of_a_file_is_read(self):
		status, resp, data = self.req('GET', '/ipfs/bafydir/hello.txt', Range='bytes=6-')
		self.assertEqual((status, data, resp.getheader('Content-Range')), (206, b'world', 'bytes 6-10/11'))

	def test_a_range_outside_the_file_is_refused(self):
		status, resp, _ = self.req('GET', '/ipfs/bafydir/hello.txt', Range='bytes=20-30')
		self.assertEqual((status, resp.getheader('Content-Range')), (416, 'bytes */11'))

	def test_an_ipns_name_is_read_through_what_it_points_to(self):
		self.assertEqual(self.req('GET', '/ipns/k51self/hello.txt')[2], b'hello world')

	def test_ipns_lists_the_keys_of_the_node(self):
		self.assertEqual(self.hrefs(self.req('PROPFIND', '/ipns', Depth='1')[2]), ['/ipns/', '/ipns/k51self/'])

	def test_a_path_that_is_not_there_is_404(self):
		self.assertEqual(self.req('GET', '/ipfs/bafydir/nope.txt')[0], 404)
		self.assertEqual(self.req('PROPFIND', '/elsewhere', Depth='0')[0], 404)

	def test_mfs_is_read(self):
		self.assertEqual(self.req('GET', '/mfs/docs/a.txt')[2], b'hello mfs')

	def test_a_listing_of_infinite_depth_is_refused(self):
		status, _, data = self.req('PROPFIND', '/mfs', Depth='infinity')
		self.assertEqual(status, 403)
		self.assertIn(b'Depth: 0 or 1', data)

	def test_without_rw_mfs_refuses_writes_and_names_the_option(self):
		status, _, data = self.req('PUT', '/mfs/docs/b.txt', b'new')
		self.assertEqual(status, 403)
		self.assertIn(b'IPFS_DAV=true,rw', data)
		self.assertNotIn('/docs/b.txt', self.store.mfs)

	def test_without_rw_no_lock_is_offered(self):
		status, resp, _ = self.req('OPTIONS', '/')
		self.assertEqual((status, resp.getheader('DAV')), (200, '1'))
		self.assertNotIn('PUT', resp.getheader('Allow'))

	def test_an_offline_node_is_named_as_the_cause(self):
		self.node.online = False
		status, _, data = self.req('GET', '/ipfs/bafydir/hello.txt')
		self.assertEqual(status, 503)
		self.assertIn(b'not running', data)


class Writing(DavCase):
	def test_a_file_put_into_mfs_is_read_back(self):
		self.assertEqual(self.req('PUT', '/mfs/docs/b.txt', b'new file')[0], 201)
		self.assertEqual(self.req('GET', '/mfs/docs/b.txt')[2], b'new file')
		self.assertEqual(self.req('PUT', '/mfs/docs/b.txt', b'changed')[0], 204)
		self.assertEqual(self.store.mfs['/docs/b.txt'], b'changed')

	def test_a_chunked_put_is_taken(self):
		conn = http.client.HTTPConnection('127.0.0.1', self.dav.port(), timeout=10)
		conn.request('PUT', '/mfs/docs/c.txt', body=iter([b'one ', b'two']), encode_chunked=True, headers={'X-Interplanetar-Token': 'token'})
		self.assertEqual(conn.getresponse().status, 201)
		conn.close()
		self.assertEqual(self.store.mfs['/docs/c.txt'], b'one two')

	def test_a_put_into_a_missing_directory_is_a_conflict(self):
		status, _, data = self.req('PUT', '/mfs/nowhere/b.txt', b'x')
		self.assertEqual(status, 409)
		self.assertIn(b'MKCOL', data)

	def test_ipfs_stays_read_only_with_rw(self):
		status, _, data = self.req('PUT', '/ipfs/bafydir/new.txt', b'x')
		self.assertEqual(status, 403)
		self.assertIn(b'copy it into /mfs', data)

	def test_mkcol_makes_a_directory(self):
		self.assertEqual(self.req('MKCOL', '/mfs/new')[0], 201)
		self.assertIsNone(self.store.mfs['/new'])
		self.assertEqual(self.req('MKCOL', '/mfs/new')[0], 405)

	def test_move_renames_in_mfs(self):
		status = self.req('MOVE', '/mfs/docs/a.txt', Destination='http://localhost/mfs/docs/renamed.txt')[0]
		self.assertEqual(status, 201)
		self.assertEqual(self.store.mfs.get('/docs/renamed.txt'), b'hello mfs')
		self.assertNotIn('/docs/a.txt', self.store.mfs)

	def test_copy_takes_a_directory_from_ipfs_into_mfs(self):
		self.assertEqual(self.req('COPY', '/ipfs/bafydir', Destination='/mfs/copied')[0], 201)
		self.assertEqual(self.store.mfs['/copied/hello.txt'], b'hello world')

	def test_copy_keeps_what_is_there_when_overwrite_is_f(self):
		status = self.req('COPY', '/ipfs/bafydir/hello.txt', Destination='/mfs/docs/a.txt', Overwrite='F')[0]
		self.assertEqual(status, 412)
		self.assertEqual(self.store.mfs['/docs/a.txt'], b'hello mfs')

	def test_delete_removes_a_directory_with_its_files(self):
		self.assertEqual(self.req('DELETE', '/mfs/docs')[0], 204)
		self.assertEqual(set(self.store.mfs), {'/'})

	def test_the_mfs_root_is_not_removed(self):
		self.assertEqual(self.req('DELETE', '/mfs/')[0], 403)

	def test_lock_answers_with_a_token_and_makes_a_missing_file(self):
		status, resp, data = self.req('LOCK', '/mfs/docs/locked.txt', b'<?xml version="1.0"?><D:lockinfo xmlns:D="DAV:"/>')
		self.assertEqual(status, 201)
		self.assertTrue(resp.getheader('Lock-Token').startswith('<opaquelocktoken:'))
		self.assertEqual(self.store.mfs['/docs/locked.txt'], b'')
		self.assertEqual(self.req('UNLOCK', '/mfs/docs/locked.txt', **{'Lock-Token': resp.getheader('Lock-Token')})[0], 204)

	def test_proppatch_answers_each_property_as_set(self):
		body = b'<?xml version="1.0"?><D:propertyupdate xmlns:D="DAV:" xmlns:Z="urn:schemas-microsoft-com:"><D:set><D:prop><Z:Win32LastModifiedTime>x</Z:Win32LastModifiedTime></D:prop></D:set></D:propertyupdate>'
		status, _, data = self.req('PROPPATCH', '/mfs/docs/a.txt', body)
		self.assertEqual(status, 207)
		self.assertIn(b'Win32LastModifiedTime', data)


class NoMfs(DavCase):
	SETTING = 'true,nomfs'

	def test_nomfs_leaves_mfs_out_of_the_root(self):
		self.assertEqual(self.hrefs(self.req('PROPFIND', '/', Depth='1')[2]), ['/', '/ipfs/', '/ipns/'])
		status, _, data = self.req('GET', '/mfs/docs/a.txt')
		self.assertEqual(status, 404)
		self.assertIn(b'nomfs', data)


class Token(DavCase):
	TOKEN = 'not the token'

	def test_a_request_that_did_not_come_through_nginx_is_refused(self):
		status, _, data = self.req('PROPFIND', '/', Depth='0')
		self.assertEqual(status, 403)
		self.assertIn(b'nginx', data)


class Restart(TempRepo):
	def test_turning_dav_off_stops_the_server(self):
		settings = FakeSettings('true')
		d = dav.Dav(settings, FakeNode(), web.Auth('t'), FakeStore(), port=0)
		d.apply()
		self.assertTrue(d.status()['listening'])
		settings.value = 'false'
		d.apply()
		self.assertEqual(d.status(), {'enabled': False, 'listening': False, 'port': None, 'mfs': None, 'error': None})


class Front(TempRepo):
	def users(self):
		return {'admin': '$2y$10$' + 'x' * 53}

	def test_nginx_asks_for_the_password_when_there_are_web_users(self):
		conf = front.config('/run/x', 'tok', self.users())
		self.assertIn('auth_basic_user_file /run/x/htpasswd;', conf)
		self.assertNotIn('auth_basic_user_file', front.config('/run/x', 'tok', {}))

	def test_nginx_hands_requests_on_with_the_token_and_without_the_password(self):
		conf = front.config('/run/x', 'tok', self.users())
		self.assertIn('proxy_set_header X-Interplanetar-Token "tok";', conf)
		self.assertIn('proxy_set_header Authorization "";', conf)

	def test_the_health_check_needs_no_password(self):
		conf = front.config('/run/x', 'tok', self.users())
		self.assertRegex(conf, r'location = /healthz \{\s*auth_basic off;')

	def test_api_requests_are_small_and_uploads_are_not_limited(self):
		conf = front.config('/run/x', 'tok', {})
		self.assertIn('client_max_body_size 1m;', conf)
		self.assertRegex(conf, r'location = /api/mfs/write \{\s*client_max_body_size 0;')

	def test_slow_clients_are_cut_off(self):
		conf = front.config('/run/x', 'tok', {})
		self.assertIn('client_header_timeout 30s;', conf)
		self.assertIn('client_body_timeout 60s;', conf)

	def test_webdav_has_a_server_on_its_port_only_when_on(self):
		self.assertIn('listen 6000;', front.config('/run/x', 'tok', {}, 6000))
		self.assertNotIn('proxy_pass http://127.0.0.1:%d' % front.DAV_INTERNAL_PORT, front.config('/run/x', 'tok', {}))

	def test_a_webdav_port_in_use_is_named_with_the_way_out(self):
		os.environ['INTERPLANETAR_RUN'] = os.path.join(self.tmp.name, 'run')
		self.addCleanup(os.environ.pop, 'INTERPLANETAR_RUN')
		with socket.socket() as taken:
			taken.bind(('0.0.0.0', 0))
			taken.listen()
			port = taken.getsockname()[1]

			class Settings:
				def get(self, key):
					return {'port': port, 'write': False, 'mfs': True} if key == 'IPFS_DAV' else {}
			f = front.Front(Settings(), 'tok')
			self.assertIsNone(f.write(f.conf_path()))
		self.assertIn('IPFS_DAV=true,port=<port>', f.dav_error)
		self.assertNotIn('listen %d;' % port, open(f.conf_path()).read())

	def test_the_config_and_the_passwords_are_readable_only_by_interplanetar(self):
		os.environ['INTERPLANETAR_RUN'] = os.path.join(self.tmp.name, 'run')
		self.addCleanup(os.environ.pop, 'INTERPLANETAR_RUN')

		class Settings:
			def get(s, key):
				return None if key == 'IPFS_DAV' else self.users()
		f = front.Front(Settings(), 'tok')
		f.write(f.conf_path())
		for name in ('nginx.conf', 'htpasswd'):
			self.assertEqual(os.stat(os.path.join(front.run_dir(), name)).st_mode & 0o777, 0o600)
