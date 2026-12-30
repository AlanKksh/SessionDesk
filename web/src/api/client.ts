export type DeviceInfo = {
  id: string;
  idFormatted: string;
  displayName: string;
  operatorName: string;
  port: number;
  allowIncoming: boolean;
  unattendedAccess: boolean;
  autostart: boolean;
  hosts: string[];
  connectedClients: number;
  hostError?: string;
  relayServer?: string;
  relayStatus?: string;
  relayOnline?: boolean;
  phoneUrl?: string;
  phoneStatus?: string;
  defaultControl?: boolean;
  profileDone?: boolean;
  profileName?: string;
  profileRole?: string;
  profileContact?: string;
  idLength?: number;
  allowDirect?: boolean;
  adminAccess?: boolean;
  agent?: { enabled: boolean; pipe: string; hotkey: string; error: string };
  account?: AccountInfo;
};

export type AccountInfo = {
  loggedIn: boolean;
  user: string;
  name: string;
  admin: boolean;
  mustChange: boolean;
  fixed?: boolean;
  minAccessPassword?: number;
  server: string;
  serverPinned: boolean;
};

export type ServerUser = {
  user: string;
  name: string;
  admin: boolean;
  master?: boolean;
  fixed?: boolean;
  disabled: boolean;
  mustChange: boolean;
  created: string;
  lastLogin: string;
  onlineIds: string[];
};

export type RecentSession = {
  key: string;
  peerId: string;
  peerIdFormatted: string;
  host: string;
  port: number;
  name: string;
  role: string;
  lastAt: string;
  count: number;
  savedId: string;
};

export type SavedConnection = {
  id: string;
  name: string;
  host: string;
  port: number;
  peerId: string;
  peerIdFormatted: string;
  autoLogin: boolean;
  hasPassword: boolean;
  online: boolean;
  route?: "servidor" | "direto";
  favorite?: boolean;
  group?: string;
  thumb?: number;
};

export type UpdateInfo = {
  current: string;
  latest: string;
  available: boolean;
  status: string;
  progress: number;
  working: boolean;
  canInstall: boolean;
};

export type Resolved = {
  host?: string;
  port?: number;
  peerId?: string;
  name?: string;
  error?: string;
  hasPassword?: boolean;
  connectionId?: string;
};

export type ActiveUser = {
  name: string;
  clientId: string;
  clientIdFormatted: string;
  address: string;
  connectedAt: string;
};

export type UserHistoryEntry = {
  name: string;
  address: string;
  clientId: string;
  connectedAt: string;
  disconnectedAt: string;
};

export type UsersPayload = {
  localSession: {
    displayName: string;
    operatorName: string;
    id: string;
    idFormatted: string;
    port: number;
  };
  active: ActiveUser[];
  history: UserHistoryEntry[];
};

export type Visitor = {
  key: string;
  id: string;
  idFormatted: string;
  nickname: string;
  lastName: string;
  role: string;
  contact: string;
  account?: string;
  control: boolean;
  blocked: boolean;
  suspect: boolean;
  firstSeen: string;
  lastSeen: string;
  online: boolean;
  address: string;
  connectedAt: string;
};

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...init,
  });
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      detail = (await res.json()).detail || detail;
    } catch {
      /* not json */
    }
    throw new Error(detail);
  }
  return res.json() as Promise<T>;
}

const post = (body: unknown): RequestInit => ({ method: "POST", body: JSON.stringify(body) });

export type AdminAccess = {
  enabled: boolean;
  installed: boolean;
  agentRunning: boolean;
  agentVersion: string;
  active: boolean;
  canInstall: boolean;
};

export const api = {
  adminAccess: () => request<AdminAccess>("/api/admin-access"),
  installAdminAccess: () => request<{ status: string }>("/api/admin-access/install", post({})),
  uninstallAdminAccess: () => request<{ status: string }>("/api/admin-access/uninstall", post({})),
  account: () => request<AccountInfo>("/api/account"),
  retryRelay: () => request<{ ok: boolean }>("/api/relay/retry", post({})),
  toggleFullscreen: () => request<{ ok: boolean }>("/api/window/fullscreen", post({})),
  login: (user: string, password: string, server?: string) =>
    request<AccountInfo>("/api/account/login", post({ user, password, server: server || null })),
  changeAccountPassword: (old: string, next: string) =>
    request<AccountInfo>("/api/account/change-password", post({ old, new: next })),
  logout: () => request<AccountInfo>("/api/account/logout", post({})),
  adminList: () =>
    request<{ ok: boolean; users: ServerUser[]; idPasswordSet: boolean }>("/api/admin", post({ action: "list" })),
  changeId: (password: string) => request<DeviceInfo>("/api/id/change", post({ password })),
  admin: (action: string, fields: { user?: string; name?: string; password?: string; admin?: boolean; fixed?: boolean } = {}) =>
    request<{ ok: boolean }>("/api/admin", post({ action, ...fields })),
  device: () => request<DeviceInfo>("/api/device"),
  users: () => request<UsersPayload>("/api/users"),
  connections: () => request<SavedConnection[]>("/api/connections"),
  updateConfig: (body: Record<string, unknown>) =>
    request<DeviceInfo>("/api/config", { method: "PUT", body: JSON.stringify(body) }),
  createConnection: (body: Record<string, unknown>) =>
    request<SavedConnection>("/api/connections", { method: "POST", body: JSON.stringify(body) }),
  updateConnection: (id: string, body: Record<string, unknown>) =>
    request<SavedConnection>(`/api/connections/${id}`, {
      method: "PUT",
      body: JSON.stringify(body),
    }),
  renameGroup: (old: string, next: string) =>
    request<{ status: string }>("/api/groups/rename", post({ old, new: next })),
  deleteConnection: (id: string) =>
    request<{ status: string }>(`/api/connections/${id}`, { method: "DELETE" }),
  saveThumb: (id: string, data: string) =>
    request<{ status: string }>(`/api/connections/${id}/thumb`, { method: "PUT", body: JSON.stringify({ data }) }),
  update: () => request<UpdateInfo>("/api/update"),
  checkUpdate: () => request<UpdateInfo>("/api/update/check", { method: "POST" }),
  installUpdate: () => request<UpdateInfo>("/api/update", { method: "POST" }),
  resolve: (target: string) =>
    request<Resolved>("/api/connections/resolve", {
      method: "POST",
      body: JSON.stringify({ target }),
    }),
  saveProfile: (body: { name: string; role: string; contact: string; sessionName: string; password: string }) =>
    request<DeviceInfo>("/api/profile", { method: "PUT", body: JSON.stringify(body) }),
  recent: () => request<RecentSession[]>("/api/recent"),
  deleteRecent: (key: string) =>
    request<{ status: string }>(`/api/recent/${encodeURIComponent(key)}`, { method: "DELETE" }),
  visitors: () => request<{ defaultControl: boolean; visitors: Visitor[] }>("/api/visitors"),
  updateVisitor: (key: string, body: Record<string, unknown>) =>
    request<{ status: string }>(`/api/visitors/${encodeURIComponent(key)}`, {
      method: "PUT",
      body: JSON.stringify(body),
    }),
  disconnectVisitor: (key: string) =>
    request<{ status: string }>(`/api/visitors/${encodeURIComponent(key)}/disconnect`, { method: "POST" }),
  forgetVisitor: (key: string) =>
    request<{ status: string }>(`/api/visitors/${encodeURIComponent(key)}`, { method: "DELETE" }),
  configWithPassword: () =>
    request<{ device: DeviceInfo; password: string }>("/api/config"),
};