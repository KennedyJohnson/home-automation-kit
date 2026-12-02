// Home row: lights and groups from the home-automation Pi (its /dashboard.json), plus today's
// Unsplash nature photo. Needs src/config/home.local.ts (git-ignored, start from home.local.example.ts):
//   export const HOME_API = {url: 'http://<pi>:8765', token: '<TV_TOKEN from the Pi's secrets.env>'};
// Without it the row is simply not shown.

interface HomeConfig { url: string; token: string; }
const local = import.meta.glob<{HOME_API: HomeConfig}>('../config/home.local.ts', {eager: true})['../config/home.local.ts'];
export const HOME_API: HomeConfig | null = local ? local.HOME_API : null;

export interface Switch {
	/** device or group name on the Pi */
	name: string;
	kind: 'device' | 'group';
	on: boolean;
}

export interface Photo { name: string; by: string; }

export interface Thermostat { mode: string; temp?: number; heat?: number; cool?: number; }

interface Dashboard {
	devices: {name: string; type: string; status: {on?: boolean; locked?: boolean} & Thermostat}[];
	groups: {name: string; members: string[]}[];
	photo: Photo | null;
}

const SWITCH_TYPES = ['kasa', 'tuya'];  // lights and plugs (the lock and thermostat get their own tiles)

function call (method: 'GET' | 'POST', path: string, body?: object): Promise<Response> {
	if (!HOME_API) return Promise.reject(new Error('no HOME_API'));
	const headers: Record<string, string> = {Authorization: `Bearer ${HOME_API.token}`};
	if (body) headers['Content-Type'] = 'application/json';
	return fetch(HOME_API.url + path, {method, headers, body: body ? JSON.stringify(body) : undefined}).then((r) => {
		if (!r.ok) throw new Error(`${r.status} ${path}`);
		return r;
	});
}

export interface HomeState {
	switches: Switch[];
	/** door lock name and state; the TV can lock it, never unlock */
	lock: {name: string; locked?: boolean} | null;
	thermostat: ({name: string} & Thermostat) | null;
	photo: Photo | null;
}

export function loadHome (): Promise<HomeState> {
	return call('GET', '/dashboard.json').then((r) => r.json() as Promise<Dashboard>).then((d) => {
		const on: Record<string, boolean> = {};
		const devices = d.devices.filter((x) => SWITCH_TYPES.indexOf(x.type) !== -1);
		devices.forEach((x) => { on[x.name] = !!x.status.on; });
		const groups: Switch[] = d.groups.map((g) => ({name: g.name, kind: 'group', on: g.members.some((m) => on[m])}));
		const lock = d.devices.filter((x) => x.type === 'smartrent_lock')[0];
		const th = d.devices.filter((x) => x.type === 'smartrent_thermostat')[0];
		return {
			switches: groups.concat(devices.map((x) => ({name: x.name, kind: 'device' as const, on: on[x.name]}))),
			lock: lock ? {name: lock.name, locked: lock.status.locked} : null,
			thermostat: th && th.status.mode ? {name: th.name, mode: th.status.mode, temp: th.status.temp, heat: th.status.heat, cool: th.status.cool} : null,
			photo: d.photo
		};
	});
}

/** Group: any member on → all off, else all on. */
export function toggle (s: Switch): Promise<unknown> {
	return call('POST', `/${s.kind}/${encodeURIComponent(s.name)}/${s.on ? 'off' : 'on'}`);
}

export function lockDoor (name: string): Promise<unknown> {
	return call('POST', `/device/${encodeURIComponent(name)}/lock`);
}

/** e.g. {mode: 'cool'} or {cool: 74}; the Pi accepts setpoints 60-80. */
export function setThermostat (name: string, fields: {mode?: string; heat?: number; cool?: number}): Promise<unknown> {
	return call('POST', `/device/${encodeURIComponent(name)}/set`, fields);
}

/** The photo needs the Bearer header, so it is fetched into a blob URL (a plain <img src> can't send it). */
export function photoUrl (p: Photo): Promise<string> {
	return call('GET', `/frame/photo/${encodeURIComponent(p.name)}`).then((r) => r.blob()).then((b) => URL.createObjectURL(b));
}

export function switchLabel (s: Switch): string {
	const name = s.name.replace(/_/g, ' ');
	return name.charAt(0).toUpperCase() + name.slice(1);
}
