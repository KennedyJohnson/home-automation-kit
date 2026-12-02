// Current weather from the US National Weather Service (no key; allows cross-origin).

import {WEATHER_LOCATION} from '../config/constants';

interface Period {
	isDaytime: boolean;
	temperature: number;
	shortForecast: string;
	probabilityOfPrecipitation?: {value: number | null};
}

export interface Weather {
	temp: number;
	summary: string;
	high?: number;
	low?: number;
	rain?: number;
}

let points: Promise<{forecast: string; forecastHourly: string}> | null = null;

function getJson<T> (url: string): Promise<T> {
	return fetch(url, {headers: {Accept: 'application/geo+json'}}).then((r) => {
		if (!r.ok) throw new Error(`${r.status} ${url}`);
		return r.json() as Promise<T>;
	});
}

function periods (url: string): Promise<Period[]> {
	return getJson<{properties: {periods: Period[]}}>(url).then((d) => d.properties.periods);
}

export function fetchWeather (): Promise<Weather> {
	if (!points) {
		points = getJson<{properties: {forecast: string; forecastHourly: string}}>(
			`https://api.weather.gov/points/${WEATHER_LOCATION.latitude},${WEATHER_LOCATION.longitude}`
		).then((d) => d.properties);
		points.catch(() => { points = null; });   // retry the lookup next time
	}
	return points.then((p) => Promise.all([periods(p.forecastHourly), periods(p.forecast)])).then(([hourly, daily]) => {
		const now = hourly[0];
		// daily[0] is "Today" in the daytime, "Tonight" in the evening
		const day = daily[0] && daily[0].isDaytime ? daily[0] : undefined;
		const night = daily.find((d) => !d.isDaytime);
		const first = daily[0] && daily[0].probabilityOfPrecipitation;
		return {
			temp: now.temperature,
			summary: now.shortForecast,
			high: day && day.temperature,
			low: night && night.temperature,
			rain: first && first.value != null ? first.value : undefined
		};
	});
}

/** "91° Partly Cloudy · H 96° L 69° · 44% rain" */
export function weatherText (w: Weather): string {
	const parts = [`${w.temp}° ${w.summary}`];
	const hl = [w.high != null && `H ${w.high}°`, w.low != null && `L ${w.low}°`].filter(Boolean).join(' ');
	if (hl) parts.push(hl);
	if (w.rain) parts.push(`${w.rain}% rain`);
	return parts.join(' · ');
}
