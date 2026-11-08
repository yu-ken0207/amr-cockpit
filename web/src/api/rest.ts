import type { CameraInfo, Location, MapInfo, RoutePlan, RouteRequest, SessionInfo, Shelf, VolumeInfo, Zone, ZonesDoc } from "./protocol";

async function request<T>(url: string, init?: RequestInit): Promise<T | null> {
  try {
    const r = await fetch(url, init);
    return r.ok ? ((await r.json()) as T) : null;
  } catch {
    return null;
  }
}

const json = (method: string, body: unknown): RequestInit => ({
  method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
});

export const api = {
  session: () => request<SessionInfo>("/api/session"),
  login: (token: string) => request<SessionInfo>("/api/login", json("POST", { token })),
  logout: () => request<unknown>("/api/logout", { method: "POST" }),
  map: () => request<MapInfo>("/api/map"),
  locations: () => request<Location[]>("/api/locations"),
  shelves: () => request<Shelf[]>("/api/shelves"),
  cameraInfo: (id: string) => request<CameraInfo>(`/api/camera_info/${encodeURIComponent(id)}`),
  volume: () => request<VolumeInfo>("/api/volume"),
  zones: () => request<ZonesDoc>("/api/zones"),
  saveZones: (zones: Zone[]) => request<ZonesDoc>("/api/zones", json("PUT", { zones })),
  route: (body: RouteRequest) => request<RoutePlan>("/api/route", json("POST", body)),
};
