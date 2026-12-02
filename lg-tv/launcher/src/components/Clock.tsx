import {useEffect, useState} from 'preact/hooks';
import {TIMING} from '../config/constants';
import {fetchWeather, weatherText} from '../lib/weather';

/** The current time, updated on the minute. */
function useNow (): Date {
	const [now, setNow] = useState(() => new Date());
	useEffect(() => {
		let timer = 0;
		const tick = () => { setNow(new Date()); timer = window.setTimeout(tick, 60000 - Date.now() % 60000); };
		timer = window.setTimeout(tick, 60000 - Date.now() % 60000);
		return () => window.clearTimeout(timer);
	}, []);
	return now;
}

/** Weather line, refreshed every 30 minutes; empty until the first answer (or on failure). */
function useWeather (): string {
	const [text, setText] = useState('');
	useEffect(() => {
		const load = () => fetchWeather().then((w) => setText(weatherText(w))).catch(() => { /* keep the last line */ });
		load();
		const timer = window.setInterval(load, TIMING.weatherMs);
		return () => window.clearInterval(timer);
	}, []);
	return text;
}

/** "Sunday, October 18th" */
function dateText (d: Date): string {
	return `${d.toLocaleDateString(undefined, {weekday: 'long'})}, ${d.toLocaleDateString(undefined, {month: 'long'})} ${ordinal(d.getDate())}`;
}

function timeText (d: Date): string {
	return d.toLocaleTimeString(undefined, {hour: 'numeric', minute: '2-digit'});
}

/** 1 → 1st, 2 → 2nd, 11 → 11th, 22 → 22nd */
function ordinal (n: number): string {
	const s = n % 100 >= 11 && n % 100 <= 13 ? 'th' : ['th', 'st', 'nd', 'rd'][n % 10] || 'th';
	return n + s;
}

/** Day and time, top right of the home screen. Its own state so the minute tick
 *  re-renders only this. */
export function Clock () {
	const now = useNow();
	const weather = useWeather();
	return (
		<div class="clock">
			<div><span class="clock__day">{dateText(now)}</span>{timeText(now)}</div>
			{weather && <div class="clock__weather">{weather}</div>}
		</div>
	);
}

/** OLED screensaver: black, with a dim clock that moves every minute so nothing stays lit
 *  in one place. */
export function Screensaver () {
	const now = useNow();
	const weather = useWeather();
	// a different spot each minute, kept clear of the screen edges
	const x = 160 + (now.getMinutes() * 397) % 1000;
	const y = 140 + (now.getMinutes() * 211) % 640;
	return (
		<div class="saver">
			<div class="saver__clock" style={{transform: `translate(${x}px, ${y}px)`}}>
				<div class="saver__time">{timeText(now)}</div>
				<div class="saver__date">{dateText(now)}</div>
				{weather && <div class="saver__date">{weather}</div>}
			</div>
		</div>
	);
}
