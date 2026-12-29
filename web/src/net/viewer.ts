// Viewer-side protocol helpers: build the INPUT payloads the host expects (see
// input_inject.apply_input_payload) and parse the host's SCREEN_INFO / TILES / MONITORS.
// x/y are pixels in the streamed frame (0..frameW, 0..frameH); the host maps them to the
// selected monitor. Keeps the pixel/byte details in one tested place; the React layer only
// wires touch/keys to these and paints the tiles.
const enc = new TextEncoder();
const dec = new TextDecoder();

export const Msg = {
  PING: 4,
  PONG: 5,
  INPUT: 7,
  SCREEN_INFO: 8,
  TILES: 13,
  PERMS: 15,
  DENIED: 16,
  AUDIO: 18,
  AUDIO_CTRL: 19,
  CLIPBOARD: 17,
  MONITORS: 20,
  SELECT_MONITOR: 21,
} as const;

export function moveInput(x: number, y: number): Uint8Array {
  const b = new Uint8Array(9);
  const d = new DataView(b.buffer);
  d.setUint8(0, 1);
  d.setInt32(1, x | 0, false);
  d.setInt32(5, y | 0, false);
  return b;
}

export function clickInput(button: number, down: boolean, x: number, y: number): Uint8Array {
  const b = new Uint8Array(11);
  const d = new DataView(b.buffer);
  d.setUint8(0, 2);
  d.setUint8(1, button & 0xff);
  d.setUint8(2, down ? 1 : 0);
  d.setInt32(3, x | 0, false);
  d.setInt32(7, y | 0, false);
  return b;
}

export function wheelInput(delta: number): Uint8Array {
  const b = new Uint8Array(5);
  const d = new DataView(b.buffer);
  d.setUint8(0, 3);
  d.setInt32(1, delta | 0, false);
  return b;
}

export function keyInput(vk: number, down: boolean): Uint8Array {
  const b = new Uint8Array(4);
  const d = new DataView(b.buffer);
  d.setUint8(0, 4);
  d.setUint16(1, vk & 0xffff, false);
  d.setUint8(3, down ? 1 : 0);
  return b;
}

export function textInput(text: string): Uint8Array {
  const body = enc.encode(text.slice(0, 5000));
  const b = new Uint8Array(1 + body.length);
  b[0] = 5;
  b.set(body, 1);
  return b;
}

export function selectMonitorPayload(index: number): Uint8Array {
  return enc.encode(JSON.stringify({ index: Math.max(0, index | 0) }));
}

export interface ScreenInfo {
  w: number;
  h: number;
  frameW: number;
  frameH: number;
}

export function parseScreenInfo(payload: Uint8Array): ScreenInfo {
  const d = new DataView(payload.buffer, payload.byteOffset, payload.byteLength);
  return { w: d.getUint32(0, false), h: d.getUint32(4, false), frameW: d.getUint32(8, false), frameH: d.getUint32(12, false) };
}

export interface Tile {
  x: number;
  y: number;
  w: number;
  h: number;
  jpeg: Uint8Array;
}

/** TILES payload: [u16 count] then per tile [u16 x][u16 y][u16 w][u16 h][u32 len][jpeg]. */
export function parseTiles(payload: Uint8Array): Tile[] {
  const d = new DataView(payload.buffer, payload.byteOffset, payload.byteLength);
  const count = d.getUint16(0, false);
  const tiles: Tile[] = [];
  let o = 2;
  for (let i = 0; i < count; i++) {
    const x = d.getUint16(o, false);
    const y = d.getUint16(o + 2, false);
    const w = d.getUint16(o + 4, false);
    const h = d.getUint16(o + 6, false);
    const len = d.getUint32(o + 8, false);
    o += 12;
    tiles.push({ x, y, w, h, jpeg: payload.subarray(o, o + len) });
    o += len;
  }
  return tiles;
}

export interface Monitors {
  count: number;
  current: number;
  sizes: number[][];
}

export function parseMonitors(payload: Uint8Array): Monitors {
  const info = JSON.parse(dec.decode(payload));
  return { count: Number(info.count) || 0, current: Number(info.current) || 0, sizes: info.sizes || [] };
}

export function parseJson(payload: Uint8Array): Record<string, unknown> {
  try {
    return JSON.parse(dec.decode(payload));
  } catch {
    return {};
  }
}
