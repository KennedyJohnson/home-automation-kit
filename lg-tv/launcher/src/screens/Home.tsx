import {memo} from 'preact/compat';
import {useCallback, useMemo, useRef, useState} from 'preact/hooks';
import {Tile, type TileModel} from '../components/Tile';
import {useKeys, clamp, type NavKey} from '../hooks/useKeys';
import {LAYOUT} from '../theme/tokens';
import {Clock} from '../components/Clock';

export interface HomeRow {
	id: string;
	label: string;
	items: TileModel[];
	emptyText?: string;
	/** dock row: smaller tiles, more to a line */
	small?: boolean;
}

interface Props {
	rows: HomeRow[];
	active: boolean;
	onActivate: (rowId: string, item: TileModel) => void;
	/** today's nature photo from the Pi (blob URL), shown behind the top shelf */
	photo?: {url: string; by: string} | null;
}

/** One row of the home screen: a single line that scrolls sideways, under its title. */
interface Line {
	rowId: string;
	label: string;
	items: TileModel[];
	emptyText?: string;
	small?: boolean;
	/** offset from the top of the grid (of the row title) */
	top: number;
}

function toLines (rows: HomeRow[]): Line[] {
	const lines: Line[] = [];
	let top = 0;
	for (const row of rows) {
		if (row.items.length === 0 && !row.emptyText) continue;
		lines.push({rowId: row.id, label: row.label, items: row.items, emptyText: row.emptyText, small: row.small, top});
		top += LAYOUT.homeRowLabel + (row.small ? LAYOUT.homeSmallTileHeight : LAYOUT.homeTileHeight) + LAYOUT.homeLineGap;
	}
	return lines;
}

/** How far a line slides left so its focused tile stays on screen, like Google TV. */
function sideOffset (line: Line, col: number): number {
	const step = line.small ? LAYOUT.homeSmallTileWidth + LAYOUT.homeSmallTileGap : LAYOUT.homeTileWidth + LAYOUT.homeTileGap;
	const visible = LAYOUT.screenWidth - 2 * LAYOUT.homeEdge;
	const max = Math.max(0, line.items.length * step - (line.small ? LAYOUT.homeSmallTileGap : LAYOUT.homeTileGap) - visible);
	return clamp((col - 2) * step, 0, max);
}

/** The home screen, Google TV style: today's photo fills the screen, and each row is one
 *  titled line of tiles that slides sideways to keep focus in view. Moving below the
 *  first row scrolls the rows up over the photo. */
export function Home ({rows, active, onActivate, photo}: Props) {
	const lines = useMemo(() => toLines(rows), [rows]);
	const [focus, setFocus] = useState({line: 0, col: 0});
	// last arrow pressed: the newly focused tile tilts in from that side
	const [dir, setDir] = useState<NavKey>('right');

	// Keep focus on a real tile when the lists change underneath it.
	const focusable = lines.map((l) => l.items.length > 0);
	const lineIndex = nearestFocusable(focusable, clamp(focus.line, 0, Math.max(0, lines.length - 1)), 1);
	const line = lines[lineIndex];
	const col = line ? clamp(focus.col, 0, Math.max(0, line.items.length - 1)) : 0;
	const focused = line && line.items[col];

	const handleKey = useCallback((key: NavKey): boolean => {
		if (!focused) return key === 'back';
		switch (key) {
			case 'up':
			case 'down': {
				const next = nextFocusable(focusable, lineIndex, key === 'up' ? -1 : 1);
				if (next !== -1) { setDir(key); setFocus({line: next, col: clamp(col, 0, lines[next].items.length - 1)}); }
				return true;
			}
			case 'left':
			case 'right':
				setDir(key);
				setFocus({line: lineIndex, col: clamp(col + (key === 'left' ? -1 : 1), 0, line.items.length - 1)});
				return true;
			case 'enter':
				if (focused) onActivate(line.rowId, focused);
				return true;
			case 'back': return true;   // swallow: Back on the home screen does nothing
		}
	}, [lines, lineIndex, col, onActivate]);

	useKeys(handleKey, active);

	// Stable callbacks for the tiles, so a focus move re-renders only the two tiles whose
	// focus changed.
	const latest = useRef({onActivate});
	latest.current.onActivate = onActivate;
	const tileApi = useMemo<TileApi>(() => ({
		hover: (line, col) => setFocus({line, col}),
		activate: (rowId, item) => latest.current.onActivate(rowId, item)
	}), []);

	// Lower lines scroll up to sit near the top, but only when the grid doesn't fit: the
	// last line never rises above the bottom margin.
	const last = lines[lines.length - 1];
	const lastLineBottom = last ? LAYOUT.homeGridTop + last.top + LAYOUT.homeRowLabel + (last.small ? LAYOUT.homeSmallTileHeight : LAYOUT.homeTileHeight) : 0;
	const maxOffset = Math.max(0, lastLineBottom - (LAYOUT.screenHeight - LAYOUT.homeBottomMargin));
	const offset = lineIndex === 0 || !line ? 0 : clamp(LAYOUT.homeGridTop + line.top - LAYOUT.homeFocusTop, 0, maxOffset);

	return (
		<div class={`screen home home--from-${dir}${offset > 0 ? ' home--scrolled' : ''}`}>
			<div class="home__photo" style={photo ? {backgroundImage: `url(${photo.url})`} : undefined} />
			<Clock />
			<div class="home__grid" style={{transform: `translateY(${-offset}px)`}}>
				{lines.map((l, i) => (
					<div key={l.rowId} class={`home__line${l.small ? ' home__line--small' : ''}`} style={{top: `${l.top}px`}}>
						<div class="home__label">{l.label}</div>
						<div class="home__tiles" style={{transform: `translateX(${i === lineIndex ? -sideOffset(l, col) : 0}px)`}}>
						{l.items.length === 0
							? <div class="home__empty">{l.emptyText}</div>
							: l.items.map((item, c) => (
								<HomeTile
									key={item.key}
									item={item}
									rowId={l.rowId}
									line={i}
									col={c}
									small={l.small}
									focused={i === lineIndex && c === col}
									api={tileApi}
								/>
							))}
						</div>
					</div>
				))}
			</div>
		</div>
	);
}

interface TileApi {
	hover: (line: number, col: number) => void;
	activate: (rowId: string, item: TileModel) => void;
}

interface HomeTileProps {
	item: TileModel;
	rowId: string;
	line: number;
	col: number;
	small?: boolean;
	focused: boolean;
	api: TileApi;
}

const HomeTile = memo(function HomeTile ({item, rowId, line, col, small, focused, api}: HomeTileProps) {
	return <Tile model={item} wide small={small} focused={focused} onHover={() => api.hover(line, col)} onActivate={() => api.activate(rowId, item)} />;
});

function nextFocusable (focusable: boolean[], from: number, dir: 1 | -1): number {
	for (let i = from + dir; i >= 0 && i < focusable.length; i += dir) if (focusable[i]) return i;
	return -1;
}

function nearestFocusable (focusable: boolean[], at: number, dir: 1 | -1): number {
	if (focusable[at]) return at;
	const ahead = nextFocusable(focusable, at, dir);
	return ahead !== -1 ? ahead : Math.max(0, nextFocusable(focusable, at, dir === 1 ? -1 : 1));
}
