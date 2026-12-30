import type {
  KeepOut, KeepOutDoc,
  AccountChange, AccountNew, AccountsDoc, AssistantChat, AssistantChatEdit, AssistantChats, AssistantHeard, AssistantOverheard, AssistantMemories, AssistantMemory, AssistantModels, AssistantShortcut, AssistantShortcuts, AssistantUploaded, FleetAlign, FleetState, FleetTask, FleetTaskNew, PhoneLinks, PlaceEdit, PlaceNotes, StandingOrder, StandingOrders, Role, CameraInfo, ChannelInfo, ChannelKind, ChannelTest, ChannelUpdate, TelegramChat, KachakaFound, KachakaTry, RobotSetup, Ros2Topic, SetupInfo, SetupSaved, DriveList, DriveRecord, DriveSummary, EvidencePhotos, GuardSession, CaptureArea, CaptureClash, CaptureLeg, CaptureZigzag, CaptureEstimate, CaptureInfo, CaptureLayout, CapturePlan, CaptureRun, CaptureChecks, CaptureForecast, CaptureSettings, CuteSettings, DeliveryRun, DryRunLive, DryRunRequest, FindRun, FollowSettings, GuideSettings, Sim2RealInfo, Sim2RealReport, TwinSyncState, HealthDoc, Location, MapAlignment, MapInfo, MapMoveRequest, MapMoving, PatrolCoverageCells, PatrolRoute, PatrolRun, PatrolSettings, PatrolSettingsUpdate, PatrolTrack,
  RoutePlan, RouteRequest,
  AuditEntry, Incident, IncidentClose, OnboardLive, SentryArea, SentryAreasDoc, SentryEvent, SentryPoints, SentrySession, SessionInfo, Shelf, SlashCommands, Upcoming, VolumeInfo, Zone, ZonesDoc,
} from "./protocol";

/** Says "denied" when the server refuses something to this page's role, wherever it was asked from. */
export const denied = new EventTarget();

async function request<T>(url: string, init?: RequestInit): Promise<T | null> {
  try {
    const r = await fetch(url, init);
    if (r.status === 403) denied.dispatchEvent(new Event("denied"));
    return r.ok ? ((await r.json()) as T) : null;
  } catch {
    return null;
  }
}

/** What the server stored, or why it refused. */
async function saved<T>(url: string, init: RequestInit): Promise<{ saved: T | null; detail: string }> {
  try {
    const r = await fetch(url, init);
    if (r.ok) return { saved: (await r.json()) as T, detail: "" };
    if (r.status === 403) denied.dispatchEvent(new Event("denied"));
    const body = (await r.json().catch(() => ({}))) as { detail?: unknown };
    return { saved: null, detail: typeof body.detail === "string" ? body.detail : `HTTP ${r.status}` };
  } catch {
    return { saved: null, detail: "offline" };
  }
}

const json = (method: string, body: unknown): RequestInit => ({
  method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
});

export const api = {
  session: () => request<SessionInfo>("api/session"),
  setup: () => request<SetupInfo>("api/setup"),
  findKachakas: () => request<KachakaFound[]>("api/setup/kachaka/find", { method: "POST" }),
  tryKachaka: (host: string) => request<KachakaTry>("api/setup/kachaka/try", json("POST", { host })),
  ros2Topics: () => request<Ros2Topic[]>("api/setup/ros2/topics"),
  saveRobot: (setup: RobotSetup) => saved<SetupSaved>("api/setup/save", json("POST", setup)),
  login: (name: string, password: string) => saved<{ ok: boolean }>("api/login", json("POST", { name, password })),
  accounts: () => request<AccountsDoc>("api/accounts"),
  addAccount: (a: AccountNew) => saved<AccountsDoc>("api/accounts", json("POST", a)),
  changeAccount: (name: string, c: AccountChange) => saved<AccountsDoc>(`api/accounts/${encodeURIComponent(name)}`, json("PUT", c)),
  removeAccount: (name: string) => saved<AccountsDoc>(`api/accounts/${encodeURIComponent(name)}`, { method: "DELETE" }),
  setNetworkRole: (role: Role) => saved<AccountsDoc>("api/accounts", json("PUT", { role })),
  changePassword: (old: string, next: string) => saved<{ ok: boolean }>("api/account/password", json("POST", { old, new: next })),
  logout: () => request<unknown>("api/logout", { method: "POST" }),
  phoneLinks: () => request<PhoneLinks>("api/phone", { method: "POST" }),
  loginPhone: (code: string) => saved<{ ok: boolean }>("api/login/phone", json("POST", { code })),
  signOutPhones: () => saved<AccountsDoc>("api/accounts/phones/sign-out", { method: "POST" }),
  assistantModels: () => request<AssistantModels>("api/assistant/models"),
  saveAssistantModels: (m: AssistantModels) => saved<AssistantModels>("api/assistant/models", json("PUT", m)),
  chats: (query: string) => request<AssistantChats>(`api/assistant/chats?q=${encodeURIComponent(query)}`),
  chat: (id: string) => saved<AssistantChat>(`api/assistant/chats/${id}`, {}),
  editChat: (id: string, e: Partial<AssistantChatEdit>) => saved<{ ok: boolean }>(`api/assistant/chats/${id}`, json("PUT", e)),
  deleteChat: (id: string) => saved<{ ok: boolean }>(`api/assistant/chats/${id}`, { method: "DELETE" }),
  restoreChat: (id: string) => saved<{ ok: boolean }>(`api/assistant/chats/${id}/restore`, { method: "POST" }),
  sendChatPhoto: (f: Blob) => saved<AssistantUploaded>("api/assistant/chats/photo", { method: "POST", body: f }),
  /** The answer to "shall I remember that?", asked in line `line`. */
  answerMemory: (chat: string, line: number, keep: boolean) => saved<{ ok: boolean }>(`api/assistant/chats/${chat}/remember/${line}`, json("POST", { keep })),
  memories: () => request<AssistantMemories>("api/assistant/memory"),
  /** Without `id` a new one. */
  saveMemory: (text: string, id = "") => saved<AssistantMemory>(`api/assistant/memory${id && `/${id}`}`, json(id ? "PUT" : "POST", { text })),
  removeMemory: (id: string) => saved<{ ok: boolean }>(`api/assistant/memory/${id}`, { method: "DELETE" }),
  forgetWay: (place: string, undo = false) => saved<{ ok: boolean }>(`api/assistant/ways/${encodeURIComponent(place)}`, { method: undo ? "PUT" : "DELETE" }),
  shortcuts: () => request<AssistantShortcuts>("api/assistant/shortcuts"),
  saveShortcut: (name: string, text: string, id = "") => saved<AssistantShortcut>(`api/assistant/shortcuts${id && `/${id}`}`, json(id ? "PUT" : "POST", { name, text })),
  removeShortcut: (id: string) => saved<{ ok: boolean }>(`api/assistant/shortcuts/${id}`, { method: "DELETE" }),
  placeNotes: () => request<PlaceNotes>("api/places/notes"),
  savePlaceNotes: (n: PlaceNotes) => saved<PlaceNotes>("api/places/notes", json("PUT", n)),
  /** Where the robot stands, or `at` a point on the map. */
  addPlace: (name: string, at?: { x: number; y: number; theta: number }) => saved<PlaceNotes>("api/places/own", json("POST", { name, ...at })),
  editPlace: (id: string, edit: Partial<PlaceEdit>) => saved<PlaceNotes>(`api/places/own/${encodeURIComponent(id)}`, json("PUT", edit)),
  restorePlace: (id: string) => saved<PlaceNotes>(`api/places/own/${encodeURIComponent(id)}/restore`, { method: "POST" }),
  removePlace: (id: string) => saved<PlaceNotes>(`api/places/own/${encodeURIComponent(id)}`, { method: "DELETE" }),
  standingOrders: () => request<StandingOrders>("api/orders"),
  upcoming: () => request<Upcoming>("api/upcoming"),
  switchOrder: (id: string, on: boolean) => saved<StandingOrder>(`api/orders/${encodeURIComponent(id)}`, json("PUT", { on })),
  removeOrder: (id: string) => saved<{ ok: boolean }>(`api/orders/${encodeURIComponent(id)}`, { method: "DELETE" }),
  slashCommands: () => request<SlashCommands>("api/assistant/commands"),
  assistantHear: (audio: Blob, lang: string) => saved<AssistantHeard>(`api/assistant/hear?lang=${encodeURIComponent(lang)}`,
    { method: "POST", headers: { "Content-Type": audio.type || "application/octet-stream" }, body: audio }),
  assistantOverhear: (audio: Blob | null, page: string, lang: string) => saved<AssistantOverheard>(`api/assistant/overhear?page=${encodeURIComponent(page)}&lang=${encodeURIComponent(lang)}`,
    { method: "POST", headers: { "Content-Type": "audio/wav" }, body: audio }),
  map: () => request<MapInfo>("api/map"),
  fleet: () => request<FleetState>("api/fleet"),
  fleetMap: (robot: string) => request<MapInfo>(`r/${encodeURIComponent(robot)}/api/map`),
  addFleetTask: (task: FleetTaskNew) => saved<FleetTask>("api/fleet/tasks", json("POST", task)),
  fleetEstop: () => request<{ failed: string[] }>("api/fleet/estop", { method: "POST" }),
  cancelFleetTask: (id: string) => request<{ ok: boolean }>(`api/fleet/tasks/${encodeURIComponent(id)}`, { method: "DELETE" }),
  setFleetAlign: (robot: string, a: FleetAlign) => saved<FleetAlign>(`api/fleet/align/${encodeURIComponent(robot)}`, json("PUT", a)),
  locations: () => request<Location[]>("api/locations"),
  shelves: () => request<Shelf[]>("api/shelves"),
  cameraInfo: (id: string) => request<CameraInfo>(`api/camera_info/${encodeURIComponent(id)}`),
  volume: () => request<VolumeInfo>("api/volume"),
  zones: () => request<KeepOutDoc>("api/zones"),
  saveZones: (zones: KeepOut[]) => request<KeepOutDoc>("api/zones", json("PUT", { zones })),
  recordOnly: () => request<ZonesDoc>("api/patrol/record-only"),
  saveRecordOnly: (zones: Zone[]) => request<ZonesDoc>("api/patrol/record-only", json("PUT", { zones })),
  onboardTakeBack: () => request<OnboardLive | null>("api/onboard/take-back", { method: "POST" }),
  sentryAreas: () => request<SentryAreasDoc>("api/sentry/areas"),
  saveSentryAreas: (areas: SentryArea[]) => request<SentryAreasDoc>("api/sentry/areas", json("PUT", { areas })),
  sentryPoints: () => request<SentryPoints>("api/sentry/points"),
  sentryRange: () => request<ZonesDoc>("api/sentry/range"),
  saveSentryRange: (zones: Zone[]) => request<ZonesDoc>("api/sentry/range", json("PUT", { zones })),
  sentrySessions: () => request<SentrySession[]>("api/sentry/sessions"),
  incidents: () => request<Incident[]>("api/incidents"),
  audit: (query: string) => request<AuditEntry[]>(`api/audit?${query}`),
  incidentTake: (id: string) => saved<Incident>(`api/incidents/${encodeURIComponent(id)}/take`, { method: "POST" }),
  incidentClose: (id: string, body: IncidentClose) => saved<Incident>(`api/incidents/${encodeURIComponent(id)}/close`, json("POST", body)),
  guardSessions: () => request<GuardSession[]>("api/guard/sessions"),
  /** Somebody told about is a thing standing there (on), or that is taken back: the event as it is now. */
  sentryStanding: (sid: string, eid: string, on: boolean) => request<SentryEvent>(
    `api/sentry/sessions/${encodeURIComponent(sid)}/events/${encodeURIComponent(eid)}/standing?on=${on}`, { method: "PUT" }),
  guardPhoto: (id: string, name: string) => `api/guard/sessions/${encodeURIComponent(id)}/photos/${encodeURIComponent(name)}`,
  guardOriginal: (id: string, name: string) => `api/guard/sessions/${encodeURIComponent(id)}/originals/${encodeURIComponent(name)}`,
  drives: () => request<DriveList>("api/drives"),
  drive: (id: string) => request<DriveRecord>(`api/drives/${encodeURIComponent(id)}`),
  driveFrame: (id: string, name: string) => `api/drives/${encodeURIComponent(id)}/frames/${encodeURIComponent(name)}`,
  keepDrive: (id: string, keep: boolean) => saved<DriveSummary>(`api/drives/${encodeURIComponent(id)}/keep`, json("PUT", { keep })),
  deleteDrive: (id: string) => saved<{ ok: boolean }>(`api/drives/${encodeURIComponent(id)}`, { method: "DELETE" }),
  sentrySession: (id: string) => request<SentrySession>(`api/sentry/sessions/${encodeURIComponent(id)}`),
  route: (body: RouteRequest) => request<RoutePlan>("api/route", json("POST", body)),
  patrolRoutes: () => request<PatrolRoute[]>("api/patrol/routes"),
  savePatrolRoute: (r: PatrolRoute) => request<PatrolRoute>(`api/patrol/routes/${encodeURIComponent(r.id)}`, json("PUT", r)),
  deletePatrolRoute: (id: string) => request<unknown>(`api/patrol/routes/${encodeURIComponent(id)}`, { method: "DELETE" }),
  patrolRuns: () => request<PatrolRun[]>("api/patrol/runs"),
  patrolSettings: () => request<PatrolSettings>("api/patrol/settings"),
  followSettings: () => request<FollowSettings>("api/follow/settings"),
  cuteSettings: () => request<CuteSettings>("api/cute/settings"),
  captureForecast: (plan: CapturePlan) => request<CaptureForecast>("api/capture/forecast", json("POST", plan)),
  captureChecks: (plan: CapturePlan) => request<CaptureChecks>("api/capture/checks", json("POST", plan)),
  saveCuteSettings: (s: CuteSettings) => request<CuteSettings>("api/cute/settings", json("PUT", s)),
  saveFollowSettings: (s: FollowSettings) => request<FollowSettings>("api/follow/settings", json("PUT", s)),
  guideSettings: () => request<GuideSettings>("api/guide/settings"),
  saveGuideSettings: (s: GuideSettings) => request<GuideSettings>("api/guide/settings", json("PUT", s)),
  deliveryRuns: () => request<DeliveryRun[]>("api/delivery/runs"),
  sim2real: () => request<Sim2RealInfo>("api/sim2real"),
  twinSync: (watch = false) => request<TwinSyncState>(`api/twin/sync${watch ? "?watch=1" : ""}`),
  twinSyncAction: (a: "up" | "down") => request<TwinSyncState>(`api/twin/sync/${a}`, { method: "POST" }),
  /** Try a movement on the twin first: the dry run, or the note code of why it cannot start. */
  dryRun: async (req: DryRunRequest): Promise<DryRunLive | string> => {
    try {
      const r = await fetch("api/dry-run", json("POST", req));
      const body = (await r.json()) as DryRunLive | { detail?: string };
      return r.ok ? (body as DryRunLive) : String((body as { detail?: string }).detail ?? "dry_run_failed");
    } catch {
      return "dry_run_failed";
    }
  },
  /** Stop a running dry run, or put away an ended one. */
  endDryRun: () => request<unknown>("api/dry-run", { method: "DELETE" }),
  sim2realReport: (id: string) => request<Sim2RealReport>(`api/sim2real/reports/${encodeURIComponent(id)}`),
  sim2realMap: (id: string) => `api/sim2real/reports/${encodeURIComponent(id)}/map.png`,
  twinPhoto: (run: string, name: string) => `api/sim2real/twin/${encodeURIComponent(run)}/photos/${encodeURIComponent(name)}`,
  health: (hours: number) => request<HealthDoc>(`api/health?hours=${hours}`),
  photos: () => request<EvidencePhotos>("api/photos"),
  photo: (id: string, camera: string) => `api/photos/${encodeURIComponent(id)}/${encodeURIComponent(camera)}.jpg`,
  /** The saved settings, or why they were refused. */
  savePatrolSettings: (u: PatrolSettingsUpdate) => saved<PatrolSettings>("api/patrol/settings", json("PUT", u)),
  channels: () => request<ChannelInfo[]>("api/channels"),
  saveChannel: (kind: ChannelKind, u: ChannelUpdate) => saved<ChannelInfo[]>(`api/channels/${kind}`, json("PUT", u)),
  removeChannel: (kind: ChannelKind) => request<ChannelInfo[]>(`api/channels/${kind}`, { method: "DELETE" }),
  testChannel: (kind: ChannelKind) => request<ChannelTest>(`api/channels/${kind}/test`, { method: "POST" }),
  telegramChats: (secret: string | null) => request<TelegramChat[]>("api/channels/telegram/chats", json("POST", { secret })),
  patrolTrack: (run: string) => request<PatrolTrack>(`api/patrol/runs/${encodeURIComponent(run)}/track`),
  mapsMoving: () => request<MapMoving>("api/maps/moving"),
  alignMaps: (from: string) => request<MapAlignment>("api/maps/align", json("POST", { from_map: from })),
  moveMaps: (m: MapMoveRequest) => request<{ routes: number; zones: number }>("api/maps/move", json("POST", m)),
  patrolCoverage: (run: string) => request<PatrolCoverageCells>(`api/patrol/runs/${encodeURIComponent(run)}/coverage`),
  replanLooks: (route: string) => request<PatrolRoute>(`api/patrol/routes/${encodeURIComponent(route)}/look`, { method: "POST" }),
  changeNormal: (run: string, change: string) =>
    request<PatrolRun>(`api/patrol/runs/${encodeURIComponent(run)}/changes/${encodeURIComponent(change)}/normal`, { method: "POST" }),
  markNormal: (run: string, finding: string) =>
    request<PatrolRun>(`api/patrol/runs/${encodeURIComponent(run)}/findings/${encodeURIComponent(finding)}/normal`, { method: "POST" }),
  patrolRun: (run: string) => request<PatrolRun>(`api/patrol/runs/${encodeURIComponent(run)}`),
  /** Somebody says what the photos beside each other showed: real, or as it should be. */
  seenSaid: (run: string, seen: string, said: "real" | "normal") =>
    request<PatrolRun>(`api/patrol/runs/${encodeURIComponent(run)}/seen/${encodeURIComponent(seen)}`, json("POST", { said })),
  resetBaseline: (route: string) => request<unknown>(`api/patrol/routes/${encodeURIComponent(route)}/baseline`, { method: "DELETE" }),
  captureInfo: () => request<CaptureInfo>("api/capture"),
  captureEstimate: (settings: CaptureSettings, points: [number, number][] = []) =>
    request<CaptureEstimate>("api/capture/estimate", json("POST", { plan: null, settings, points })),
  captureLayout: (area: CaptureArea) => request<CaptureLayout>("api/capture/layout", json("POST", area)),
  capturePrepare: (plan: CapturePlan) => request<CapturePlan>("api/capture/prepare", json("POST", plan)),
  captureEstimatePlan: (plan: CapturePlan) =>
    request<CaptureEstimate>("api/capture/estimate", json("POST", { plan, settings: null, points: [] })),
  captureClashes: (plan: CapturePlan) => request<CaptureClash[]>("api/capture/clashes", json("POST", plan)),
  captureZigzag: (z: CaptureZigzag) => request<CaptureLeg>("api/capture/zigzag", json("POST", z)),
  saveCapturePlan: (plan: CapturePlan) =>
    request<CapturePlan>(`api/capture/plans/${encodeURIComponent(plan.id)}`, json("PUT", plan)),
  deleteCapturePlan: (id: string) => request<unknown>(`api/capture/plans/${encodeURIComponent(id)}`, { method: "DELETE" }),
  captureTrack: (run: string) => request<PatrolTrack>(`api/capture/runs/${encodeURIComponent(run)}/track`),
  captureCells: (run: string) => request<PatrolCoverageCells>(`api/capture/runs/${encodeURIComponent(run)}/cells`),
  captureBuild: (run: string) => request<{ ok: boolean }>(`api/capture/runs/${encodeURIComponent(run)}/build`, { method: "POST" }),
  captureQuality: (run: string, settings: CaptureSettings) =>
    request<CaptureRun>(`api/capture/runs/${encodeURIComponent(run)}/quality`, json("POST", settings)),
  findRuns: () => request<FindRun[]>("api/find/runs"),
  findPhoto: (run: string, name: string) => `api/find/runs/${encodeURIComponent(run)}/photos/${encodeURIComponent(name)}`,
  patrolPhoto: (run: string, name: string) => `api/patrol/runs/${encodeURIComponent(run)}/photos/${encodeURIComponent(name)}`,
};
