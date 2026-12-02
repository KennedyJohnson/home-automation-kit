import {useCallback, useEffect, useMemo, useRef, useState} from 'preact/hooks';
import {Home, type HomeRow} from './screens/Home';
import {Settings, type SettingsTab} from './screens/Settings';
import {Toast, type ToastMessage} from './components/Toast';
import {Screensaver} from './components/Clock';
import type {TileModel} from './components/Tile';
import {listApps, type AppEntry} from './lib/apps';
import {listInputs, MOCK_INPUTS, type InputSource} from './lib/inputs';
import {launchApp, launchLgHome} from './lib/launch';
import {isWebOS} from './lib/luna';
import {HOME_API, loadHome, lockDoor, photoUrl, setThermostat, switchLabel, toggle, type HomeState, type Switch} from './lib/home';
import {hidePointerOnForeground} from './lib/pointer';
import {loadConfig, saveConfig, toggleId, type UserConfig} from './lib/storage';
import {appTile, inputTile, pickInOrder} from './lib/tiles';
import {SOUND_SETTINGS_PARAMS, SYSTEM_APP, TIMING} from './config/constants';

type Screen = 'home' | 'settings';

const ROW = {apps: 'apps', home: 'home', sources: 'sources', dock: 'dock'} as const;
const HOME_ON = '#c98a2b', HOME_OFF = '#2c2c2e', HOME_LOCKED = '#2e6b4a', HOME_UNLOCKED = '#a3402e';
const AC_MODES = ['off', 'cool', 'heat'];  // OK on the AC tile steps through these
const AC_SEND_MS = 1500;  // AC presses within this are sent as one change
const MISC = {lgHome: 'lg-home', sound: 'sound', settings: 'settings'} as const;

const MISC_TILES: TileModel[] = [
	{key: MISC.lgHome, label: 'LG Home', glyph: 'house'},
	{key: MISC.sound, label: 'Sound', glyph: 'speaker'},
	{key: MISC.settings, label: 'Settings', glyph: 'gear'}
];
const MISC_KEYS = MISC_TILES.map((t) => t.key);

export function App () {
	const [screen, setScreen] = useState<Screen>('home');
	const [config, setConfig] = useState<UserConfig>(loadConfig);
	const [apps, setApps] = useState<AppEntry[]>([]);
	const [inputs, setInputs] = useState<InputSource[]>([]);
	const [toast, setToast] = useState<ToastMessage | null>(null);
	const toastTimer = useRef(0);
	const saving = useScreensaver();

	const showToast = useCallback((text: string, kind: ToastMessage['kind'] = 'info') => {
		window.clearTimeout(toastTimer.current);
		setToast({text, kind});
		toastTimer.current = window.setTimeout(() => setToast(null), TIMING.toastMs);
	}, []);

	// Start in remote (5-way) mode: hide the Magic Remote pointer whenever we come to the
	// front. Shaking the remote still brings it back.
	useEffect(() => hidePointerOnForeground(), []);

	// Load apps once; refresh inputs whenever the app comes back to the foreground
	// (labels or connections may have changed).
	useEffect(() => {
		listApps().then(setApps).catch(() => showToast('Could not read the app list', 'error'));
	}, [showToast]);

	useEffect(() => {
		const refresh = () => {
			if (!isWebOS()) { setInputs(MOCK_INPUTS); return; }
			listInputs().then(setInputs).catch(() => showToast('Could not read the inputs', 'error'));
		};
		refresh();
		const onVisibility = () => { if (!document.hidden) refresh(); };
		document.addEventListener('visibilitychange', onVisibility);
		return () => document.removeEventListener('visibilitychange', onVisibility);
	}, [showToast]);

	// Home row: lights/groups from the Pi, refreshed every 30 s and whenever the launcher comes back to the front.
	const [switches, setSwitches] = useState<Switch[]>([]);
	const [lock, setLock] = useState<HomeState['lock']>(null);
	const [thermo, setThermo] = useState<HomeState['thermostat']>(null);
	const thermoTimer = useRef(0);
	const thermoHold = useRef(0);  // keep our local thermostat state until this time (SmartRent reports changes late)
	const [photo, setPhoto] = useState<{url: string; by: string} | null>(null);
	const photoName = useRef('');
	const refreshHome = useCallback(() => {
		if (!HOME_API) return;
		loadHome().then(({switches: sw, lock: l, thermostat: th, photo: p}) => {
			setSwitches(sw);
			setLock(l);
			if (Date.now() > thermoHold.current) setThermo(th);
			if (p && p.name !== photoName.current) {
				photoName.current = p.name;
				photoUrl(p).then((url) => setPhoto((old) => { if (old) URL.revokeObjectURL(old.url); return {url, by: p.by}; })).catch(() => { photoName.current = ''; });
			}
		}).catch(() => setSwitches([]));
	}, []);
	useEffect(() => {
		refreshHome();
		const t = window.setInterval(() => { if (!document.hidden) refreshHome(); }, 30000);
		const onVisibility = () => { if (!document.hidden) refreshHome(); };
		document.addEventListener('visibilitychange', onVisibility);
		return () => { window.clearInterval(t); document.removeEventListener('visibilitychange', onVisibility); };
	}, [refreshHome]);
	const homeTiles: TileModel[] = useMemo(() => {
		const tiles: TileModel[] = [];
		if (lock) tiles.push({key: 'home:lock', label: `Door · ${lock.locked ? 'Locked' : lock.locked === false ? 'Unlocked' : '?'}`, color: lock.locked ? HOME_LOCKED : HOME_UNLOCKED});
		if (thermo) {
			const set = thermo.mode === 'cool' ? thermo.cool : thermo.mode === 'heat' ? thermo.heat : undefined;
			const mode = thermo.mode.charAt(0).toUpperCase() + thermo.mode.slice(1);
			tiles.push(
				{key: 'home:ac', label: `AC · ${mode}${set != null ? ` ${set}°` : ''}`, color: thermo.mode === 'off' ? HOME_OFF : HOME_ON},
				{key: 'home:ac-down', label: 'Cooler −', color: HOME_OFF},
				{key: 'home:ac-up', label: 'Warmer +', color: HOME_OFF}
			);
		}
		return tiles.concat(switches.map((s) => ({
			key: `home:${s.kind}:${s.name}`, label: `${switchLabel(s)} · ${s.on ? 'On' : 'Off'}`, color: s.on ? HOME_ON : HOME_OFF
		})));
	}, [switches, lock, thermo]);

	// AC: change locally at once, send after the presses stop.
	const changeThermo = useCallback((fields: {mode?: string; heat?: number; cool?: number}) => {
		if (!thermo) return;
		const next = {...thermo, ...fields};
		setThermo(next);
		thermoHold.current = Date.now() + 60000;
		window.clearTimeout(thermoTimer.current);
		thermoTimer.current = window.setTimeout(() => {
			const body = next.mode === 'cool' ? {mode: next.mode, cool: next.cool} : next.mode === 'heat' ? {mode: next.mode, heat: next.heat} : {mode: next.mode};
			setThermostat(next.name, body).catch(() => { showToast("Couldn't change the AC", 'error'); thermoHold.current = 0; refreshHome(); });
		}, AC_SEND_MS);
	}, [thermo, showToast, refreshHome]);

	const updateConfig = (next: UserConfig) => { setConfig(next); saveConfig(next); };

	// ----- derived rows -----
	const shownApps = useMemo(() => pickInOrder(apps, config.appIds, (a) => a.id), [apps, config.appIds]);
	const shownInputs = useMemo(
		() => (config.sourceIds ? pickInOrder(inputs, config.sourceIds, (s) => s.appId) : inputs),
		[inputs, config.sourceIds]
	);

	const rows: HomeRow[] = useMemo(() => [
		{id: ROW.apps, label: 'Apps', items: shownApps.map(appTile), emptyText: 'No apps selected: add some in Settings'},
		{id: ROW.home, label: 'Home', items: homeTiles, small: true},
		{id: ROW.dock, label: 'Inputs', items: shownInputs.map(inputTile).concat(MISC_TILES), small: true}
	], [shownApps, shownInputs, homeTiles]);

	const tabs: SettingsTab[] = useMemo(() => [
		{id: ROW.apps, label: 'Apps', noun: 'apps', items: apps.map(appTile), shown: shownApps.map(appTile)},
		{id: ROW.sources, label: 'Sources', noun: 'sources', items: inputs.map(inputTile), shown: shownInputs.map(inputTile)}
	], [apps, inputs, shownApps, shownInputs]);

	// ----- actions -----
	const open = (id: string, label: string) => {
		launchApp(id).catch(() => showToast(`Couldn't open ${label}`, 'error'));
	};

	const onActivate = useCallback((rowId: string, item: TileModel) => {
		if (rowId === ROW.home) {
			if (item.key === 'home:lock' && lock) {
				if (lock.locked) { showToast('Already locked (unlock from your phone)'); return; }
				showToast('Locking the door');
				lockDoor(lock.name).then(() => window.setTimeout(refreshHome, 3000), () => showToast("Couldn't lock the door", 'error'));
				return;
			}
			if (item.key === 'home:ac' && thermo) {
				changeThermo({mode: AC_MODES[(AC_MODES.indexOf(thermo.mode) + 1) % AC_MODES.length]});
				return;
			}
			if ((item.key === 'home:ac-down' || item.key === 'home:ac-up') && thermo) {
				const field = thermo.mode === 'cool' ? 'cool' : thermo.mode === 'heat' ? 'heat' : null;
				const now = field && thermo[field];
				if (!field || now == null) { showToast('Turn the AC to Cool or Heat first'); return; }
				const target = Math.max(60, Math.min(80, now + (item.key === 'home:ac-up' ? 1 : -1)));
				changeThermo({[field]: target});
				return;
			}
			const s = switches.find((x) => `home:${x.kind}:${x.name}` === item.key);
			if (!s) return;
			setSwitches((all) => all.map((x) => (x === s ? {...x, on: !x.on} : x)));  // show it at once; the refresh corrects groups
			toggle(s).then(refreshHome, () => { showToast(`Couldn't switch ${switchLabel(s)}`, 'error'); refreshHome(); });
			return;
		}
		if (MISC_KEYS.indexOf(item.key) !== -1) {
			if (item.key === MISC.settings) setScreen('settings');
			else if (item.key === MISC.lgHome) launchLgHome().catch(() => showToast("Couldn't open LG Home", 'error'));
			else if (item.key === MISC.sound) launchApp(SYSTEM_APP.settings, SOUND_SETTINGS_PARAMS).catch(() => showToast("Couldn't open Sound settings", 'error'));
			return;
		}
		open(item.key, item.label);
	}, [showToast, switches, refreshHome, lock, thermo, changeThermo]);

	const onToggle = useCallback((tabId: string, key: string) => {
		if (tabId === ROW.apps) {
			updateConfig({...config, appIds: toggleId(config.appIds, key)});
		} else {
			const current = config.sourceIds || inputs.map((s) => s.appId);
			updateConfig({...config, sourceIds: toggleId(current, key)});
		}
	}, [config, inputs]);

	/** Replace a row's order with `keys` (the full list of what's shown). */
	const onReorder = useCallback((tabId: string, keys: string[]) => {
		if (tabId === ROW.apps) updateConfig({...config, appIds: keys});
		else updateConfig({...config, sourceIds: keys});
	}, [config]);

	return (
		<>
			{/* Home stays mounted under Settings so it keeps its focus position. */}
			<Home rows={rows} active={screen === 'home' && !saving} onActivate={onActivate} photo={photo} />
			{screen === 'settings' && <Settings tabs={tabs} active={!saving} onToggle={onToggle} onReorder={onReorder} onClose={() => setScreen('home')} />}
			<Toast message={toast} />
			{saving && <Screensaver />}
		</>
	);
}

/** True after TIMING.screensaverMs with no remote input while the launcher is in front.
 *  The key that wakes it is swallowed (capture phase), so it never opens an app. */
function useScreensaver (): boolean {
	const [saving, setSaving] = useState(false);
	const state = useRef({saving: false, timer: 0});
	useEffect(() => {
		const s = state.current;
		const set = (v: boolean) => { s.saving = v; setSaving(v); };
		const arm = () => {
			window.clearTimeout(s.timer);
			if (!document.hidden) s.timer = window.setTimeout(() => set(true), TIMING.screensaverMs);
		};
		const onInput = (e: Event) => {
			if (s.saving) {
				if (e.type === 'keydown') { e.preventDefault(); e.stopImmediatePropagation(); }
				set(false);
			}
			arm();
		};
		const onVisibility = () => { if (document.hidden) set(false); arm(); };
		window.addEventListener('keydown', onInput, true);
		window.addEventListener('mousemove', onInput, true);
		document.addEventListener('visibilitychange', onVisibility);
		arm();
		return () => {
			window.clearTimeout(s.timer);
			window.removeEventListener('keydown', onInput, true);
			window.removeEventListener('mousemove', onInput, true);
			document.removeEventListener('visibilitychange', onVisibility);
		};
	}, []);
	return saving;
}
