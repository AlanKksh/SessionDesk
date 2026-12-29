// A byte stream (a WebSocket, in the app) seen two ways: first line-delimited JSON for
// the relay handshake (login / view), then reassembled pack_message frames for the secure
// channel. Mirrors relay_client.py's read_line-then-binary switch on one connection.
//
// Lines are parsed only while a readLine() is pending, so binary frame bytes that happen to
// contain 0x0A are never mistaken for a line: the caller switches to frame mode (beginFrames)
// before any frame byte can arrive.
import { FrameReader, concat, type RawTransport } from "./securechannel.ts";

const enc = new TextEncoder();
const dec = new TextDecoder();

export class StreamTransport implements RawTransport {
  frames = new FrameReader();
  private sendRaw: (data: Uint8Array) => void;
  private lineBuf = new Uint8Array(0);
  private lineWaiters: Array<(line: string) => void> = [];
  private framesMode = false;

  constructor(send: (data: Uint8Array) => void) {
    this.sendRaw = send;
  }

  // RawTransport: raw bytes out (secure channel + pack_message frames)
  send(data: Uint8Array): void {
    this.sendRaw(data);
  }

  sendLine(obj: unknown): void {
    this.sendRaw(enc.encode(JSON.stringify(obj) + "\n"));
  }

  /** Feed bytes arriving from the socket. */
  feed(chunk: Uint8Array): void {
    if (this.framesMode) {
      this.frames.feed(chunk);
      return;
    }
    this.lineBuf = concat(this.lineBuf, chunk);
    this.pump();
  }

  private pump(): void {
    while (this.lineWaiters.length) {
      const nl = this.lineBuf.indexOf(10); // '\n'
      if (nl < 0) break;
      const line = dec.decode(this.lineBuf.slice(0, nl));
      this.lineBuf = this.lineBuf.slice(nl + 1);
      const w = this.lineWaiters.shift();
      if (w) w(line);
    }
  }

  readLine(): Promise<string> {
    return new Promise((resolve) => {
      this.lineWaiters.push(resolve);
      this.pump();
    });
  }

  /** After the relay accepts 'view', everything else is secure-channel frames. */
  beginFrames(): void {
    this.framesMode = true;
    if (this.lineBuf.length) {
      this.frames.feed(this.lineBuf);
      this.lineBuf = new Uint8Array(0);
    }
  }
}
