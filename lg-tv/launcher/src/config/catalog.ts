// Catalogue of apps the launcher knows how to show without any privileged access.
//
// A sideloaded web app on webOS 6 is not allowed to list installed apps, and it
// cannot read other apps' icon files, so we ship our own list and icon copies
// (public/icons/apps/<id>.png). At runtime the catalogue is filtered with
// applicationManager/getAppLoadStatus, which *is* permitted, so only apps that
// actually exist on the TV are offered. Entries without an icon fall back to a
// monogram tile in their brand colour.
//
// Trimmed to the apps on this TV. To add apps, change the defaults, or both, without
// editing this file, create src/config/catalog.local.ts (git-ignored); see
// catalog.local.example.ts.

export interface CatalogApp {
	id: string;
	title: string;
	/** file name under icons/apps/ (omit for a monogram tile) */
	icon?: string;
	/** brand colour: the monogram background when there is no icon, and the top-shelf tint */
	color?: string;
}

/** Shape of the optional src/config/catalog.local.ts. */
export interface LocalCatalog {
	/** extra apps, or replacements for entries with the same id */
	EXTRA_APPS?: CatalogApp[];
	/** replaces DEFAULT_APP_IDS */
	DEFAULT_APP_IDS?: string[];
}

const BASE_CATALOG: CatalogApp[] = [
	{id: 'youtube.leanback.v4', title: 'YouTube', icon: 'youtube.leanback.v4.png', color: '#ff0033'},
	{id: 'spotify-beehive', title: 'Spotify', icon: 'spotify-beehive.png', color: '#1db954'},
	{id: 'amazon', title: 'Prime Video', icon: 'amazon.png', color: '#1a98ff'},
	{id: 'hulu', title: 'Hulu', color: '#1ce783'},
	{id: 'org.jellyfin.webos', title: 'Jellyfin', icon: 'org.jellyfin.webos.png', color: '#aa5cc3'}
];

/** Apps shown on a fresh install, in row order. Anything not installed is skipped. */
const BASE_DEFAULT_APP_IDS: string[] = BASE_CATALOG.map((a) => a.id);

// Vite resolves this at build time; it's an empty object when the file doesn't exist.
const localModules = import.meta.glob<LocalCatalog>('./catalog.local.ts', {eager: true});
const local: LocalCatalog = localModules['./catalog.local.ts'] || {};

function mergeCatalog (base: CatalogApp[], extra: CatalogApp[]): CatalogApp[] {
	const extraIds = extra.map((a) => a.id);
	return base.filter((a) => extraIds.indexOf(a.id) === -1).concat(extra);
}

export const APP_CATALOG: CatalogApp[] = mergeCatalog(BASE_CATALOG, local.EXTRA_APPS || []);
export const DEFAULT_APP_IDS: string[] = local.DEFAULT_APP_IDS || BASE_DEFAULT_APP_IDS;
