// Relay protocol in the browser (mirrors relay_client.py): line-JSON login/view over the
// same connection, then the connection becomes a byte pipe to the host and the secure channel
// takes over. The relay only forwards sealed bytes — it cannot read the session.
import { SecureChannel, clientHandshake } from "./securechannel.ts";
import { StreamTransport } from "./transport.ts";

const ERRORS: Record<string, string> = {
  offline: "Esse ID não está online agora (programa fechado ou PC desligado).",
  busy: "Servidor lotado, tente de novo.",
  no_answer: "O PC remoto não respondeu.",
  rate_limited: "Muitas tentativas seguidas. Aguarde um minuto.",
  auth: "Sua sessão expirou. Entre na sua conta novamente.",
  wrong: "Usuário ou senha incorretos.",
  disabled: "Esta conta foi desativada pelo administrador.",
  locked: "Muitas tentativas erradas. Aguarde um pouco.",
};

export class RelayError extends Error {
  code: string;
  constructor(code: string) {
    super(ERRORS[code] || code || "Erro no servidor.");
    this.code = code;
  }
}

async function requestLine(t: StreamTransport, obj: unknown): Promise<Record<string, unknown>> {
  t.sendLine(obj);
  const reply = JSON.parse(await t.readLine());
  if (!reply.ok) throw new RelayError(String(reply.error || ""));
  return reply;
}

export async function relayLogin(t: StreamTransport, user: string, password: string): Promise<string> {
  const r = await requestLine(t, { role: "login", user, password });
  return String(r.token || "");
}

/** Ask the relay to connect us to a host ID; after this the stream carries host bytes. */
export async function relayView(t: StreamTransport, peerId: string, token: string): Promise<void> {
  await requestLine(t, { role: "view", id: peerId, token });
  t.beginFrames();
}

/**
 * Full viewer connect over an open StreamTransport (the caller wires it to the socket:
 * `new StreamTransport(ws.send)` and `ws.onmessage = e => t.feed(new Uint8Array(e.data))`).
 * Returns the sealed SecureChannel, ready for the viewer loop (SCREEN_INFO / TILES / INPUT…).
 */
export async function connectViewer(
  transport: StreamTransport,
  opts: {
    peerId: string;
    token: string;
    accessPassword: string;
    clientName: string;
    clientId: string;
    visitorToken?: string;
    appVersion?: string;
  }
): Promise<SecureChannel> {
  await relayView(transport, opts.peerId, opts.token);
  return handshake(transport, opts);
}

type HandshakeOpts = {
  accessPassword: string;
  clientName: string;
  clientId: string;
  visitorToken?: string;
  appVersion?: string;
};

/** Straight to a PC's phone bridge (no relay): the stream carries host bytes from the start. */
export async function connectDirect(transport: StreamTransport, opts: HandshakeOpts): Promise<SecureChannel> {
  transport.beginFrames();
  return handshake(transport, opts);
}

function handshake(transport: StreamTransport, opts: HandshakeOpts): Promise<SecureChannel> {
  return clientHandshake(
    transport,
    opts.accessPassword,
    opts.clientName,
    opts.clientId,
    opts.visitorToken || "",
    {},
    opts.appVersion || ""
  );
}
