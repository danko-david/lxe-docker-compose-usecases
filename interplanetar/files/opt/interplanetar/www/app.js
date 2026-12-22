// The admin page of interplanetar: every page uses only the HTTP API and shows the curl calls
// that do the same, so it is the developer documentation too.
'use strict';

const PAGES = [
	{ group: 'Node' },
	{ id: 'overview', title: 'Overview' },
	{ id: 'files', title: 'Files (MFS)' },
	{ id: 'chat', title: 'Chat', keys: ['IPFS_CHAT_KEEP'] },
	{ group: 'Features' },
	{ id: 'follow', title: 'Follow IPNS', keys: ['IPFS_IPNS_FOLLOW'], status: '/api/ipns_follow' },
	{ id: 'share', title: 'Shares', keys: ['IPFS_SHARE'], status: '/api/share' },
	{ id: 'wanted', title: 'Wanted CIDs', keys: ['IPFS_WANTED_CIDS'], status: '/api/wanted' },
	{ id: 'publish', title: 'Publish on IPNS', keys: ['IPFS_IPNS_PUBLISH'], status: '/api/ipns_publish' },
	{ id: 'peering', title: 'Forced peering', keys: ['IPFS_FORCED_PEERS'], status: '/api/peers' },
	{ id: 'p2p', title: 'P2P listen & forward', keys: ['IPFS_P2P_LISTEN', 'IPFS_P2P_FORWARD'], status: '/api/p2p' },
	{ id: 'dav', title: 'WebDAV', keys: ['IPFS_DAV'], status: '/api/dav', hint: davHint },
	{ id: 'network', title: 'Addresses & API', keys: ['IPFS_ADVERTISE_IPS', 'IPFS_EXPOSE_API', 'IPFS_DAEMON_FLAGS'] },
	{ id: 'gc', title: 'Garbage collection', keys: ['IPFS_GC_INTERVAL'], status: '/api/gc', run: ['POST', '/api/gc', 'Collect garbage now'] },
	{ id: 'tc', title: 'Traffic limits', keys: ['IPFS_TC_INGRESS_LIMIT', 'IPFS_TC_EGRESS_LIMIT'], status: '/api/tc' },
	{ group: 'Container' },
	{ id: 'scripts', title: 'Scripts & cron', keys: ['IPFS_SCRIPT_BEFORE', 'IPFS_SCRIPT_ONLINE', 'IPFS_SCRIPT_CLEANUP', 'IPFS_SCRIPT_EXIT', 'IPFS_SCRIPT_CRON', 'IPFS_WEB_AUTHS'] },
	{ id: 'logs', title: 'Logs' },
];

let status = {};
let settings = {};
let pageTimer = null; // a page's own refresh, stopped when another page is shown

const $ = (sel, root = document) => root.querySelector(sel);

function h(tag, attrs = {}, ...children) {
	const el = document.createElement(tag);
	for (const [k, v] of Object.entries(attrs)) {
		if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
		else if (v !== undefined && v !== null && v !== false) el.setAttribute(k, v === true ? '' : v);
	}
	for (const c of children.flat(Infinity)) {
		if (c !== null && c !== undefined && c !== false) el.append(c instanceof Node ? c : String(c));
	}
	return el;
}

async function api(method, path, body) {
	const opts = { method, headers: {} };
	if (body !== undefined) {
		opts.body = body;
		if (typeof body === 'string') opts.headers['Content-Type'] = 'text/plain';
	}
	const resp = await fetch(path, opts);
	const text = await resp.text();
	let data = text;
	try { data = JSON.parse(text); } catch (e) { /* plain answer */ }
	if (!resp.ok) throw new Error((data && data.error) || `${method} ${path}: ${resp.status}`);
	return data;
}

// --- curl examples ------------------------------------------------------------------------

function shq(s) { return "'" + String(s).replace(/'/g, `'\\''`) + "'"; }

function curl(method, path, body, extra = '') {
	const auth = status.auth ? ' -u USER:PASSWORD' : '';
	const m = method === 'GET' ? '' : ` -X ${method}`;
	const data = body === undefined ? '' : ` --data-binary ${shq(body)}`;
	return `curl${auth}${m}${extra} ${shq(location.origin + path)}${data}`;
}

function apiBox(lines) {
	return h('details', {}, h('summary', {}, 'API'),
		lines.map(([text, cmd]) => [h('div', { class: 'help' }, text), h('pre', {}, cmd)]));
}

// --- rendering helpers --------------------------------------------------------------------

function fmtBytes(n) {
	if (n === null || n === undefined) return '';
	const u = ['B', 'KiB', 'MiB', 'GiB', 'TiB'];
	let i = 0;
	while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
	return `${i ? n.toFixed(1) : n} ${u[i]}`;
}

function cell(v) {
	if (v === null || v === undefined) return '';
	if (typeof v === 'boolean') return v ? 'yes' : 'no';
	if (Array.isArray(v)) return v.map(x => typeof x === 'object' ? JSON.stringify(x) : x).join('\n');
	if (typeof v === 'object') return JSON.stringify(v);
	return String(v);
}

function table(rows) {
	if (!Array.isArray(rows)) rows = [rows];
	if (!rows.length) return h('p', { class: 'help' }, 'Nothing yet.');
	const cols = [...new Set(rows.flatMap(r => Object.keys(r)))];
	return h('table', {},
		h('tr', {}, cols.map(c => h('th', {}, c))),
		rows.map(r => h('tr', {}, cols.map(c => h('td', { class: c === 'error' ? 'error' : '', style: 'white-space: pre-wrap' }, cell(r[c]))))));
}

function fields(obj) {
	return h('table', { class: 'fields' }, Object.entries(obj).map(([k, v]) => h('tr', {}, h('th', {}, k), h('td', {}, cell(v)))));
}

function errorBox(e) { return h('p', { class: 'error' }, e.message || String(e)); }

// --- the editor of a setting ---------------------------------------------------------------

function splitEntry(entry, fields) {
	if (fields.length === 1) return [entry];
	const sep = fields[0].sep || ':';
	const parts = entry.split(sep);
	return parts.slice(0, fields.length - 1).concat(parts.slice(fields.length - 1).join(sep));
}

function joinEntry(values, fields) {
	const sep = fields[0].sep || ':';
	const out = values.slice(0, fields.length);
	while (out.length > 1 && !out[out.length - 1] && fields[out.length - 1].optional) out.pop();
	return out.join(sep);
}

function settingEditor(s) {
	const box = h('section', {});
	const msg = h('div', {});
	const head = [h('h2', {}, s.title, ' ', h('span', { class: 'mono help' }, s.key)), h('p', { class: 'help' }, s.help)];
	if (s.error) head.push(h('p', { class: 'error' }, 'Not used now: ' + s.error));
	if (!s.editable) {
		box.append(...head, h('pre', {}, s.value || '(not set)'),
			h('p', { class: 'help' }, 'Set only by the environment of the container.'),
			apiBox([['Read it', curl('GET', `/api/settings/${s.key}`)]]));
		return box;
	}
	let getValue;
	const editor = h('div', {});
	if (s.fields) {
		const sep = s.separator;
		const rows = h('div', {});
		const addRow = (values = []) => {
			const inputs = s.fields.map((f, i) => h('input', { type: 'text', placeholder: f.name + (f.optional ? ' (optional)' : ''), value: values[i] || '' }));
			const row = h('div', { class: 'row' }, inputs, h('button', { class: 'plain', title: 'Remove', onclick: () => row.remove() }, '✕'));
			rows.append(row);
		};
		const current = s.value.split(sep === ';' ? ';' : /[,\n]/).map(x => x.trim()).filter(Boolean);
		current.forEach(e => addRow(splitEntry(e, s.fields)));
		getValue = () => [...rows.children].map(r => joinEntry([...r.querySelectorAll('input')].map(i => i.value.trim()), s.fields))
			.filter(x => x.replace(/[:|]/g, '')).join(sep);
		editor.append(rows, h('button', { class: 'plain', onclick: () => addRow() }, '+ Add'));
	} else {
		const input = h('input', { type: 'text', value: s.value, placeholder: s.example || '' });
		getValue = () => input.value.trim();
		editor.append(input);
	}
	const save = h('button', {
		onclick: async () => {
			msg.replaceChildren();
			try {
				const r = await api('PUT', `/api/settings/${s.key}`, getValue());
				msg.append(h('p', { class: 'help' }, r.need_restart ? 'Saved. Restart the node to put it into effect.' : 'Saved and in effect.'));
				refreshStatus();
				render();
			} catch (e) { msg.append(errorBox(e)); }
		}
	}, 'Save');
	const entryExample = s.fields ? (s.example || '').split(s.separator)[0] : null;
	const lines = [
		['Read it', curl('GET', `/api/settings/${s.key}`)],
		['Set the whole value (the format of the environment variable)', curl('PUT', `/api/settings/${s.key}`, s.example || s.value)],
	];
	if (s.fields) {
		lines.push(['Add one entry', curl('POST', `/api/settings/${s.key}/add`, entryExample)]);
		lines.push(['Remove one entry', curl('POST', `/api/settings/${s.key}/remove`, entryExample)]);
	}
	box.append(...head, editor, h('div', { class: 'actions' }, save, s.restart ? h('span', { class: 'help' }, 'Takes effect after a restart of the node.') : null), msg,
		h('p', { class: 'help' }, 'Example: ', h('span', { class: 'mono' }, s.example)), apiBox(lines));
	return box;
}

// --- pages --------------------------------------------------------------------------------

async function pageOverview(main) {
	const st = await api('GET', '/api/status');
	main.append(h('h1', {}, 'Overview'),
		h('section', {}, fields({
			state: st.online ? 'online' : 'offline', 'peer ID': st.peer_id, peers: st.peers, agent: st.agent,
			'started at': st.started_at, restarts: st.restarts, 'need restart': st.need_restart,
			'wanted pending': st.wanted.pending, version: st.version,
		}),
		st.repo ? h('p', { class: 'help' }, `Repository: ${fmtBytes(st.repo.RepoSize)} of ${fmtBytes(st.repo.StorageMax)}`) : null,
		st.error ? h('p', { class: 'error' }, st.error) : null,
		Object.keys(st.setting_errors || {}).length ? h('div', {}, h('h2', {}, 'Settings not used'), table(Object.entries(st.setting_errors).map(([k, v]) => ({ setting: k, error: v })))) : null,
		h('div', { class: 'actions' }, h('button', { onclick: restart }, 'Restart the node'))),
		h('section', {}, h('h2', {}, 'Addresses'), h('pre', {}, (st.addresses || []).join('\n') || 'none')),
		apiBox([
			['The state of the node', curl('GET', '/api/status')],
			['Restart the IPFS daemon (needed after a change of a setting marked "restart")', curl('POST', '/api/node/restart')],
			['Every setting with its value', curl('GET', '/api/settings')],
			['What the API offers', curl('GET', '/api/')],
		]));
}

async function pageFeature(main, page) {
	main.append(h('h1', {}, page.title));
	if (page.status) {
		const box = h('section', {}, h('h2', {}, 'Status'));
		main.append(box);
		try {
			let data = await api('GET', page.status);
			if (data && data.items) {
				box.append(h('p', {}, `Pending: ${data.pending}, arrived: ${data.satisfied}`));
				data = data.items;
			}
			box.append(table(data));
		} catch (e) { box.append(errorBox(e)); }
		const lines = [['This status', curl('GET', page.status)]];
		if (page.run) {
			const out = h('div', {});
			box.append(h('div', { class: 'actions' }, h('button', {
				onclick: async () => { try { await api(page.run[0], page.run[1]); out.replaceChildren(h('p', { class: 'help' }, 'Started, see the log.')); } catch (e) { out.replaceChildren(errorBox(e)); } }
			}, page.run[2])), out);
			lines.push([page.run[2], curl(page.run[0], page.run[1])]);
		}
		box.append(apiBox(lines));
	}
	if (page.hint) main.append(await page.hint());
	for (const key of page.keys || []) main.append(settingEditor(settings[key]));
}

async function davHint() {
	const st = await api('GET', '/api/dav');
	const url = `${location.protocol}//${location.hostname}:${st.port || 5082}/`;
	const user = status.auth ? 'USER:PASSWORD' : '';
	const box = h('section', {}, h('h2', {}, 'Mount it'),
		h('p', { class: 'help' }, `${url}ipfs/<CID>/… and ${url}ipns/<name>/… are read-only; ${url}mfs/… is the MFS, writable with rw. `,
			'A directory under /ipfs is not listed there: open it by its CID. The port has to be published (127.0.0.1:5082:5082 in the compose file).'));
	if (!st.enabled) box.append(h('p', { class: 'help' }, 'WebDAV is off: set IPFS_DAV below to true.'));
	box.append(apiBox([
		['Mount it with davfs2 (apt install davfs2)', `sudo mount -t davfs ${url} /mnt/ipfs`],
		['rclone, without mounting', `rclone lsd --webdav-url ${url}${user ? ' --webdav-user USER --webdav-pass $(rclone obscure PASSWORD)' : ''} :webdav:mfs`],
		['GNOME Files, KDE Dolphin: type into the address bar', url.replace(/^http/, 'dav')],
		['Read a file with curl', `curl${user ? ' -u ' + user : ''} ${url}ipfs/bafy.../file.txt`],
		['Upload a file into MFS with curl (rw)', `curl${user ? ' -u ' + user : ''} -T file.txt ${url}mfs/file.txt`],
		['List a directory', `curl${user ? ' -u ' + user : ''} -X PROPFIND -H 'Depth: 1' ${url}mfs/`],
	]));
	return box;
}

async function pageFiles(main) {
	const params = new URLSearchParams(location.hash.split('?')[1] || '');
	const path = params.get('path') || '/';
	const go = p => { location.hash = '#/files?path=' + encodeURIComponent(p); };
	const join = name => (path === '/' ? '' : path) + '/' + name;
	const parts = path.split('/').filter(Boolean);
	const crumbs = h('div', { class: 'crumbs mono' }, h('a', { href: '#/files?path=/' }, '/'),
		parts.map((p, i) => [h('a', { href: '#/files?path=' + encodeURIComponent('/' + parts.slice(0, i + 1).join('/')) }, p), i < parts.length - 1 ? '/' : '']));
	const msg = h('div', {});
	const act = async fn => { msg.replaceChildren(); try { await fn(); render(); } catch (e) { msg.append(errorBox(e)); } };
	main.append(h('h1', {}, 'Files'), h('section', {}, crumbs, msg));
	const box = main.lastChild;
	let data;
	try { data = await api('GET', '/api/mfs/ls?path=' + encodeURIComponent(path)); } catch (e) { box.append(errorBox(e)); return; }
	const rows = data.entries.sort((a, b) => (a.type === b.type ? a.name.localeCompare(b.name) : a.type === 'dir' ? -1 : 1)).map(e => {
		const full = join(e.name);
		return h('tr', {},
			h('td', {}, e.type === 'dir' ? h('a', { href: '#/files?path=' + encodeURIComponent(full) }, e.name + '/') : h('a', { href: '/api/mfs/read?download=1&path=' + encodeURIComponent(full) }, e.name)),
			h('td', {}, e.type === 'dir' ? '' : fmtBytes(e.size)),
			h('td', { class: 'mono' }, e.cid),
			h('td', {},
				h('button', { class: 'plain', onclick: () => { const to = prompt('Move or rename to', full); if (to && to !== full) act(() => api('POST', `/api/mfs/mv?from=${encodeURIComponent(full)}&to=${encodeURIComponent(to)}`)); } }, 'Move'),
				h('button', { class: 'plain', onclick: () => { if (confirm(`Remove ${full}?`)) act(() => api('POST', '/api/mfs/rm?path=' + encodeURIComponent(full))); } }, 'Remove')));
	});
	box.append(h('table', {}, h('tr', {}, h('th', {}, 'Name'), h('th', {}, 'Size'), h('th', {}, 'CID'), h('th', {}, '')), rows));
	if (path !== '/') box.prepend(h('p', {}, h('a', { href: '#', onclick: ev => { ev.preventDefault(); go(path.split('/').slice(0, -1).join('/') || '/'); } }, '↑ up')));
	const file = h('input', { type: 'file', multiple: true });
	const dirName = h('input', { type: 'text', placeholder: 'new directory name' });
	const cid = h('input', { type: 'text', placeholder: 'CID or /ipfs/… path' });
	const cidName = h('input', { type: 'text', placeholder: 'name here' });
	box.append(
		h('div', { class: 'actions' }, file, h('button', { onclick: () => act(async () => { for (const f of file.files) await api('POST', '/api/mfs/write?path=' + encodeURIComponent(join(f.name)), f); }) }, 'Upload')),
		h('div', { class: 'row' }, dirName, h('button', { onclick: () => dirName.value && act(() => api('POST', '/api/mfs/mkdir?path=' + encodeURIComponent(join(dirName.value)))) }, 'Make directory')),
		h('div', { class: 'row' }, cid, cidName, h('button', { onclick: () => cid.value && cidName.value && act(() => api('POST', `/api/mfs/cp?from=${encodeURIComponent(cid.value)}&to=${encodeURIComponent(join(cidName.value))}`)) }, 'Copy here')),
		apiBox([
			['List a directory', curl('GET', '/api/mfs/ls?path=' + encodeURIComponent(path))],
			['Download a file', curl('GET', '/api/mfs/read?path=' + encodeURIComponent(join('file.txt')), undefined, ' -o file.txt')],
			['Upload a file (replaces it; the directories are made)', `curl${status.auth ? ' -u USER:PASSWORD' : ''} --data-binary @file.txt ${shq(location.origin + '/api/mfs/write?path=' + encodeURIComponent(join('file.txt')))}`],
			['Make a directory', curl('POST', '/api/mfs/mkdir?path=' + encodeURIComponent(join('new')))],
			['Move or rename', curl('POST', `/api/mfs/mv?from=${encodeURIComponent(join('a'))}&to=${encodeURIComponent(join('b'))}`)],
			['Copy a CID, an /ipfs/ or /ipns/ path or an MFS path here', curl('POST', `/api/mfs/cp?from=bafy...&to=${encodeURIComponent(join('name'))}`)],
			['Remove (recursively)', curl('POST', '/api/mfs/rm?path=' + encodeURIComponent(join('name')))],
			['Size and CID', curl('GET', '/api/mfs/stat?path=' + encodeURIComponent(path))],
		]));
}

async function pageChat(main) {
	const params = new URLSearchParams(location.hash.split('?')[1] || '');
	const peer = params.get('peer') || '';
	main.append(h('h1', {}, 'Chat'));
	const list = h('div', {});
	const log = h('div', { class: 'chat' });
	let shown = -1;
	const load = async () => {
		const peers = await api('GET', '/api/chat');
		list.replaceChildren(peers.length ? h('table', {}, peers.map(p => h('tr', { class: p.peer === peer ? 'selected' : '' },
			h('td', { class: 'mono' }, h('a', { href: '#/chat?peer=' + p.peer }, p.peer)),
			h('td', {}, p.last ? p.last.at : ''), h('td', {}, p.messages + ' messages')))) : h('p', { class: 'help' }, 'No messages yet.'));
		if (!peer) return;
		const messages = await api('GET', '/api/chat/' + peer);
		const last = messages.length ? messages[messages.length - 1].at + messages.length : '';
		if (last === shown) return;
		shown = last;
		const atBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 40;
		log.replaceChildren(...messages.map(m => h('div', { class: 'msg ' + m.dir }, h('small', {}, m.at), m.text)));
		if (atBottom) log.scrollTop = log.scrollHeight;
	};
	await load();
	const every = h('select', { title: 'Refresh the conversations this often' },
		[['0', 'off'], ['2', '2 s'], ['5', '5 s'], ['10', '10 s'], ['30', '30 s'], ['60', '1 min']].map(([v, t]) => h('option', { value: v }, t)));
	every.value = localStorage.getItem('chatRefresh') || '5';
	const schedule = () => {
		clearInterval(pageTimer);
		const sec = Number(every.value);
		if (sec) pageTimer = setInterval(() => load().catch(e => msg.replaceChildren(errorBox(e))), sec * 1000);
	};
	every.addEventListener('change', () => { localStorage.setItem('chatRefresh', every.value); schedule(); });
	main.append(h('section', {}, h('div', { class: 'title-row' }, h('h2', {}, 'Conversations'),
		h('label', { class: 'help' }, 'Refresh every ', every)), list));
	const to = h('input', { type: 'text', placeholder: 'peer ID (12D3KooW…)', value: peer });
	const text = h('textarea', { rows: 3, placeholder: 'message' });
	const msg = h('div', {});
	main.append(h('section', {}, h('h2', {}, peer ? 'With ' + peer : 'New message'), log, to, text,
		h('div', { class: 'actions' }, h('button', {
			onclick: async () => {
				msg.replaceChildren();
				const target = to.value.trim().replace(/^\/p2p\//, '');
				try {
					await api('POST', '/api/chat/' + target, text.value);
					text.value = '';
					if (target === peer) { log.scrollTop = log.scrollHeight; await load(); log.scrollTop = log.scrollHeight; }
					else location.hash = '#/chat?peer=' + target;
				} catch (e) { msg.append(errorBox(e)); }
			}
		}, 'Send')), msg,
		h('p', { class: 'help' }, 'Only interplanetar nodes take messages (the protocol /x/lxe-interplanetar-chat/1). Your peer ID: ', h('span', { class: 'mono' }, status.peer_id || '?')),
		apiBox([
			['Conversations', curl('GET', '/api/chat')],
			['Messages with a peer', curl('GET', '/api/chat/' + (peer || 'PEER_ID'))],
			['Send a message', curl('POST', '/api/chat/' + (peer || 'PEER_ID'), 'Hello from the other side')],
		])));
	main.append(settingEditor(settings.IPFS_CHAT_KEEP));
	schedule();
	setTimeout(() => { log.scrollTop = log.scrollHeight; });
}

async function pageLogs(main) {
	const params = new URLSearchParams(location.hash.split('?')[1] || '');
	const units = await api('GET', '/api/logs');
	const unit = params.get('unit') || units[0];
	const errors = params.get('errors') ? '&errors=1' : '';
	main.append(h('h1', {}, 'Logs'), h('section', {},
		h('div', { class: 'actions' }, units.map(u => h('a', { href: `#/logs?unit=${u}${errors}`, class: 'chip' + (u === unit ? ' selected' : '') }, u)),
			h('a', { href: `#/logs?unit=${unit}${errors ? '' : '&errors=1'}` }, errors ? 'all lines' : 'errors only')),
		unit ? h('pre', { class: 'log' }, (await api('GET', `/api/logs/${unit}?lines=500${errors}`)).join('\n') || '(empty)') : null,
		apiBox([['The logs there are', curl('GET', '/api/logs')], ['The last lines of a log', curl('GET', `/api/logs/${unit || 'kubo'}?lines=200`)], ['Its errors only', curl('GET', `/api/logs/${unit || 'kubo'}?errors=1`)]])));
	const pre = $('pre.log', main);
	if (pre) pre.scrollTop = pre.scrollHeight;
}

// --- frame --------------------------------------------------------------------------------

async function restart() {
	try { await api('POST', '/api/node/restart'); } catch (e) { alert(e.message); }
	setTimeout(refreshStatus, 1500);
}

async function refreshStatus() {
	try {
		status = await api('GET', '/api/status');
		const s = $('#state');
		s.textContent = status.online ? `online · ${status.peers || 0} peers` : 'offline';
		s.className = 'chip ' + (status.online ? 'good' : 'bad');
		$('#restart-banner').hidden = !status.need_restart;
	} catch (e) {
		$('#state').textContent = 'no answer';
		$('#state').className = 'chip bad';
	}
}

async function render() {
	clearInterval(pageTimer);
	const id = (location.hash.match(/^#\/([a-z0-9]+)/) || [])[1] || 'overview';
	const page = PAGES.find(p => p.id === id) || PAGES[1];
	$('#nav').replaceChildren(...PAGES.map(p => p.group ? h('div', { class: 'group' }, p.group)
		: h('a', { href: '#/' + p.id, class: p.id === page.id ? 'active' : '' }, p.title)));
	const main = h('main', { id: 'main' });
	try {
		settings = Object.fromEntries((await api('GET', '/api/settings')).map(s => [s.key, s]));
		if (page.id === 'overview') await pageOverview(main);
		else if (page.id === 'files') await pageFiles(main);
		else if (page.id === 'chat') await pageChat(main);
		else if (page.id === 'logs') await pageLogs(main);
		else await pageFeature(main, page);
	} catch (e) { main.append(errorBox(e)); }
	$('#main').replaceWith(main);
}

$('#restart-now').addEventListener('click', restart);
window.addEventListener('hashchange', render);
refreshStatus().then(render);
setInterval(refreshStatus, 5000);
