// Available apps: the catalogue (config/catalog.ts) filtered by getAppLoadStatus, since a
// sideloaded web app is not allowed to list installed apps.

import {APP_CATALOG, type CatalogApp} from '../config/catalog';
import {isWebOS} from './luna';
import {appExists} from './launch';

export interface AppEntry {
	id: string;
	title: string;
	/** image URL (relative asset path); undefined → monogram */
	iconUrl?: string;
	color?: string;
}

const ICON_DIR = 'icons/apps/';

export function listApps (): Promise<AppEntry[]> {
	if (!isWebOS()) return Promise.resolve(entries(APP_CATALOG));
	return Promise.all(APP_CATALOG.map((a) => appExists(a.id)))
		.then((present) => entries(APP_CATALOG.filter((_, i) => present[i])));
}

function entries (apps: CatalogApp[]): AppEntry[] {
	return apps.map((a) => ({id: a.id, title: a.title, iconUrl: a.icon ? ICON_DIR + a.icon : undefined, color: a.color}));
}
