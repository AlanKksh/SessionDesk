// Proves the viewer builders/parsers match the host (input_inject / host_server).
// Run:  node --experimental-strip-types web/test/viewer.test.ts <vectors.json>
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fromB64, toB64 } from "../src/net/securechannel.ts";
import {
  clickInput,
  keyInput,
  moveInput,
  parseMonitors,
  parseScreenInfo,
  parseTiles,
  textInput,
  wheelInput,
} from "../src/net/viewer.ts";

const v = JSON.parse(readFileSync(process.argv[2], "utf-8"));
const dec = new TextDecoder();

function eqB64(a: Uint8Array, b64: string, label: string) {
  assert.equal(toB64(a), b64, label);
  console.log("  ok", label);
}

// input builders -> exact bytes apply_input_payload expects
eqB64(moveInput(100, -200), v.move, "move input (negative y too)");
eqB64(clickInput(1, true, 5, 6), v.click, "click input (right button down)");
eqB64(wheelInput(120), v.wheel, "wheel input");
eqB64(keyInput(0x41, true), v.key, "key input (A down)");
eqB64(textInput("Olá 😀"), v.text, "text input (accents + emoji)");

// parsers <- bytes the host packs
const si = parseScreenInfo(fromB64(v.screen));
assert.deepEqual(si, { w: 1920, h: 1080, frameW: 1920, frameH: 1080 }, "screen info");
console.log("  ok parse SCREEN_INFO");

const tiles = parseTiles(fromB64(v.tiles));
assert.equal(tiles.length, 2, "two tiles");
assert.deepEqual([tiles[0].x, tiles[0].y, tiles[0].w, tiles[0].h], [0, 0, 128, 128], "tile 0 rect");
assert.deepEqual([...tiles[0].jpeg], [0xff, 0xd8, 0xff], "tile 0 jpeg bytes");
assert.deepEqual([tiles[1].x, tiles[1].y, tiles[1].w, tiles[1].h], [128, 0, 64, 128], "tile 1 rect");
assert.deepEqual([...tiles[1].jpeg], [0xaa, 0xbb], "tile 1 jpeg bytes");
console.log("  ok parse TILES (rects + jpeg slices)");

const mon = parseMonitors(fromB64(v.monitors));
assert.equal(mon.count, 3, "monitor count");
assert.equal(mon.current, 1, "current monitor");
assert.equal(mon.sizes.length, 3, "monitor sizes");
assert.equal(dec.decode(textInput("x").subarray(0, 1)), "\x05", "text payload starts with kind 5");
console.log("  ok parse MONITORS");

console.log("\nALL PASS — viewer input/parsing is wire-compatible with the host.");
