import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { api, denied } from "./api/rest";
import { Login } from "./features/auth/Login";
import { useCameraFrames } from "./features/cameras/useCameraFrames";
import { Windshield } from "./features/cameras/Windshield";
import { KeyPad } from "./features/drive/KeyPad";
import { TouchStick } from "./features/drive/TouchStick";
import { useDriveKeys } from "./features/drive/useDriveKeys";
import { useLayout } from "./ui/useLayout";
import { HomePage, Shell } from "./features/home/HomePage";
import { Gauges } from "./features/gauges/Gauges";
import { MapModal } from "./features/map/MapModal";
import { MapStateProvider, useMapState } from "./features/map/mapState";
import { MiniMapCard } from "./features/map/MiniMapCard";
import { NavBanner } from "./features/map/NavBanner";
import { DryRunBanner } from "./features/map/DryRunBanner";
import { CuteBanner, CutePanel } from "./features/cute/CutePanel";
import { FollowBanner, FollowEndToast, FollowPanel } from "./features/follow/FollowPanel";
import { FindBanner, FindPanel } from "./features/follow/FindPanel";
import { SentryBanner, SentryPanel, type SentryFocus } from "./features/sentry/SentryPanel";
import { GuardBanner, GuardPanel } from "./features/guard/GuardPanel";
import { GuideBanner, GuideEndToast } from "./features/follow/GuidePane";
import { DeliveryBanner } from "./features/shelf/DeliveryBanner";
import { CaptureBanner } from "./features/patrol/CaptureBanner";
import { PatrolBanner } from "./features/patrol/PatrolBanner";
import { HealthModal } from "./features/health/HealthModal";
import { PatrolModal, type Tab } from "./features/patrol/PatrolModal";
import { PatrolProvider } from "./features/patrol/patrolState";
import { outcomeChip } from "./features/patrol/RecordsPage";
import { PhotosModal } from "./features/photos/PhotosModal";
import { DrivesModal } from "./features/drives/DrivesModal";
import { Tips } from "./features/tips/Tips";
import { SettingsModal } from "./features/settings/SettingsModal";
import type { UpcomingItem } from "./api/protocol";
import type { Section } from "./features/settings/settings";
import { ShelfPanel } from "./features/shelf/ShelfPanel";
import { Alerts } from "./features/status/Alerts";
import { EStopBanner } from "./features/status/EStopBanner";
import { RecordsPage } from "./features/records/RecordsPage";
import { TaskRecord } from "./features/records/TaskRecord";
import type { Entry } from "./features/records/timeline";
import { TasksPage } from "./features/tasks/TasksPage";
import { Phone } from "./features/phone/Phone";
import { PageHead, Sidebar, Tiles } from "./features/status/Sidebar";
import { setOverCamera } from "./ui/theme";
import { TopBar, type Page, type PanelName } from "./features/status/TopBar";
import { TalkPanel } from "./features/talk/TalkPanel";
import { AssistantBar } from "./features/assistant/AssistantBar";
import { HoldBanner } from "./features/assistant/Hold";
import { AssistantDrawer, PhoneChat } from "./features/assistant/AssistantDrawer";
import { ChatsPage } from "./features/assistant/ChatsPage";
import { ChatProvider, useChat } from "./features/assistant/chatState";
import { download } from "./features/reports/Reports";
import { IncidentsModal } from "./features/incidents/IncidentsModal";
import { TofCard } from "./features/tof/TofCard";
import { useI18n } from "./i18n";
import { useCaps, useLink, useRobot } from "./state/robot";
import { ClosePanel } from "./ui/Panel";
import { useToast } from "./ui/Toast";
import styles from "./app.module.css";

const OUT = ["walking", "looking", "returning", "guarding"]; // the sentry has the robot out: its banner, not the route's

export function App() {
  const { auth, versionMismatch } = useRobot();
  const { t } = useI18n();
  const [signIn, setSignIn] = useState(false);
  if (auth === "required" || auth === "forbidden") return <Login />;
  if (signIn) return <Login onCancel={() => setSignIn(false)} />;
  return (
    <MapStateProvider>
      <PatrolProvider>
        {versionMismatch && <div className={styles.version}>{t("link.version")}</div>}
        <ChatProvider><Cockpit signIn={() => setSignIn(true)} /></ChatProvider>
      </PatrolProvider>
    </MapStateProvider>
  );
}

/** Which page is open, in the address (#tasks), so the browser's back button and a reload keep to it. */
function usePage(): [Page, (p: Page) => void] {
  const read = (): Page => (["chat", "tasks", "records", "drive"] as const).find((p) => location.hash === `#${p}`) ?? "home";
  const [page, setPage] = useState(read);
  useEffect(() => {
    const onHash = () => setPage(read());
    addEventListener("hashchange", onHash);
    return () => removeEventListener("hashchange", onHash);
  }, []);
  return [page, (p) => { location.hash = p === "home" ? "" : p; }];
}

function Cockpit({ signIn }: { signIn: () => void }) {
  const link = useLink();
  const toast = useToast();
  const { t, note, pick } = useI18n();
  const { state, hello, canAct, connected, mayRun } = useRobot();
  const caps = useCaps();
  const [mapOpen, setMapOpen] = useState(false);
  const [patrolOpen, setPatrolOpen] = useState<{ tab: Tab; record?: string } | null>(null);
  const [healthOpen, setHealthOpen] = useState(false);
  const [settingsAt, setSettingsAt] = useState<{ section?: Section } | null>(null);
  const [photosAt, setPhotosAt] = useState<{ focus: string | null } | null>(null);
  const [drivesAt, setDrivesAt] = useState<{ focus: string | null } | null>(null);
  const [incidentsAt, setIncidentsAt] = useState<{ focus: string | null } | null>(null);
  const [touring, setTouring] = useState(false); // the first-drive tour is open (tips/Tips.tsx)
  const [panel, setPanel] = useState<PanelName>(null);
  const [taskRecord, setTaskRecord] = useState<Entry | null>(null); // a find or a delivery, out of the records
  const [sentryFocus, setSentryFocus] = useState<SentryFocus | null>(null);
  const [tofOn, setTofOn] = useState(false);
  const [flash, setFlash] = useState(false);
  const [reversing, setReversing] = useState(false);
  const modal = mapOpen || !!patrolOpen || healthOpen || !!settingsAt || !!photosAt || !!drivesAt || !!incidentsAt;
  const { compact, narrow, touch } = useLayout();
  const phone = compact || narrow; // the pages one at a time, without the assistant's column
  const [page, goTo] = usePage();
  const driving = page === "drive";
  const { open: openChat } = useChat();
  useLayoutEffect(() => { setOverCamera(driving); return () => setOverCamera(false); }, [driving]);
  const drive = useDriveKeys(driving && !modal && !touring); // on the other pages no key moves the robot
  const cameras = useCameraFrames(driving);
  const ms = useMapState();
  const features = caps?.features ?? [];

  useEffect(() => {
    const say = () => toast(t("toast.denied"), true);
    denied.addEventListener("denied", say);
    return () => denied.removeEventListener("denied", say);
  }, [toast, t]);
  useEffect(() => { // a sentry message's link: ?sentry=<stretch>&event=<id> opens what it saw, over the live camera
    const q = new URLSearchParams(location.search);
    const session = q.get("sentry");
    if (!session) return;
    setSentryFocus({ session, event: q.get("event") ?? "" });
    setPanel("sentry");
    history.replaceState(null, "", location.pathname);
  }, []);

  useEffect(() => { // an incident's message: ?incident=<id> opens it, to take it and close it
    const q = new URLSearchParams(location.search);
    const focus = q.get("incident");
    if (!focus) return;
    setIncidentsAt({ focus });
    history.replaceState(null, "", location.pathname);
  }, []);

  useEffect(() => { // a patrol's message: ?run=<id> opens its record; the morning message: ?records=1 the records
    const q = new URLSearchParams(location.search);
    const run = q.get("run");
    if (!run && !q.has("records")) return;
    history.replaceState(null, "", location.pathname);
    if (run) setPatrolOpen({ tab: "records", record: run }); else goTo("records");
  }, []);

  useEffect(() => { // the assistant's message: ?chat=<id> opens its conversation
    const id = new URLSearchParams(location.search).get("chat");
    if (!id) return;
    openChat(id);
    history.replaceState(null, "", location.pathname);
    goTo("chat");
  }, []);

  useEffect(() => { // a summary message's link: ?report=night/<date> or run/<id> saves that report as a PDF
    const q = new URLSearchParams(location.search);
    const report = q.get("report");
    if (!report || !caps || !/^(night|run)\/[\w.-]+$/.test(report)) return;
    history.replaceState(null, "", location.pathname);
    void download(`${report}.pdf`, (m) => toast(m, true), t);
  }, [caps, toast, t]);

  useEffect(() => link.onResult((m) => {
    if (m.what === "photo" && m.ok) {
      setFlash(true);
      setTimeout(() => setFlash(false), 60);
      const id = m.path?.split("/").pop() ?? null; // photos/<time>
      toast(t("toast.photo"), false, { label: t("toast.view"), run: () => setPhotosAt({ focus: id }) });
      return;
    }
    if (m.ok) return;
    const e = m.error;
    const reason = e?.note ? note(e.note) : (e?.texts && pick(e.texts)) || (e?.code ? t("alert.error", { code: e.code }) : e?.detail ?? "");
    toast(t("toast.failed", { what: t(`cmd.${m.what}` as const), reason }), true);
  }), [link, toast, t, note, pick]);

  // A patrol (or a trial run) ends: how it went, and the way to its record.
  const runNow = state?.patrol?.run ?? null;
  const lastRun = useRef<string | null>(null);
  useEffect(() => {
    const ended = lastRun.current;
    lastRun.current = runNow;
    if (!ended || ended === runNow) return;
    void api.patrolRuns().then((runs) => {
      const run = runs?.find((r) => r.id === ended);
      if (!run || run.outcome === "running") return;
      const how = outcomeChip(run);
      toast(t(run.trial ? "patrol.endedTrial" : "patrol.ended", { name: run.name, how: t(how.key, { n: how.n ?? 0 }) }),
        run.outcome !== "completed", { label: t("patrol.viewRecord"), run: () => setPatrolOpen({ tab: "records" }) });
    });
  }, [runNow, toast, t]);

  // Reversing shows the rear camera big; switch back 0.8 s after, so the view does not flicker.
  const backing = drive.keys.down || (state?.teleop.sent[0] ?? 0) < -0.005;
  useEffect(() => {
    if (backing) { setReversing(true); return; }
    const id = setTimeout(() => setReversing(false), 800);
    return () => clearTimeout(id);
  }, [backing]);

  const takePhoto = () => link.send({ t: "photo" });
  const toggleLights = () => {
    if (!link.canAct) { toast(t(mayRun ? "toast.someoneElse" : "toast.denied"), true); return; }
    const on = !(state?.lights.front || state?.lights.back);
    if (features.includes("lights_front")) link.act({ t: "lights", which: "front", intensity: on ? 255 : 0 });
    if (features.includes("lights_back")) link.act({ t: "lights", which: "back", intensity: on ? 255 : 0 });
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement).closest("input, select, textarea") || e.repeat) return;
      const k = e.key.toLowerCase();
      if (modal) return;
      if (!driving && e.code === "Space" && !(e.target as HTMLElement).closest("button, a, summary, [tabindex]")) { e.preventDefault(); drive.brake(); return; }
      if (k === "escape") { if (panel) setPanel(null); else if (taskRecord) setTaskRecord(null); else ms.setPin(null); return; }
      if (k === "enter" && ms.pin && ms.route && !ms.nav) { ms.goPin(); return; }
      if (k === "p" && mayRun) takePhoto();
      else if (k === "t" && driving && features.includes("depth_camera")) setTofOn((v) => !v);
      else if (k === "m" && features.includes("map")) setMapOpen(true);
      else if (k === "l" && (features.includes("lights_front") || features.includes("lights_back"))) toggleLights();
    };
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  });

  const tp = state?.teleop;
  const keyNote: { text: string; tone: "" | "warn" | "ok" } =
    tp?.note ? { text: note(tp.note), tone: tp.note.code === "retrace_done" ? "ok" : "warn" }
      : reversing && caps?.rear_blind_spot ? { text: t("keys.hint.reverse"), tone: "warn" }
        : state?.patrol && state.patrol.phase !== "paused" ? { text: t("keys.hint.patrol"), tone: "" }
          : !connected ? { text: t("link.lost"), tone: "warn" }
            : state?.guard ? { text: t("keys.hint.guard"), tone: "warn" }
            : { text: t(!mayRun ? (hello?.user.signed_in ? "keys.hint.viewer" : "keys.hint.signIn") : !canAct ? "keys.hint.notOwner" : drive.pad ? "pad.hint" : touch || compact ? "stick.hint" : "keys.hint"), tone: "" };

  const openIncidents = () => setIncidentsAt({ focus: null });
  const openModels = hello?.user.role === "admin" ? () => setSettingsAt({ section: "models" }) : undefined;
  const hasAssistant = !!(hello?.assistant || state?.assistant);
  const running = (
    <>
      {state?.assistant?.hold && (driving || !hasAssistant) ? <HoldBanner hold={state.assistant.hold} />
        : state?.guard ? <GuardBanner onOpen={() => setPanel("guard")} />
        : state?.sentry && OUT.includes(state.sentry.phase) ? <SentryBanner onOpen={() => setPanel("sentry")} /> : state?.patrol ? <PatrolBanner /> : state?.capture || state?.capture_series ? <CaptureBanner /> : state?.follow ? <FollowBanner /> : state?.guide ? <GuideBanner /> : state?.delivery ? <DeliveryBanner /> : state?.find ? <FindBanner /> : state?.cute?.state === "playing" ? <CuteBanner /> : <NavBanner />}
      <DryRunBanner />
    </>
  );
  const banners = (
    <>
      {(driving || !hasAssistant) && <AssistantBar open={panel === "assistant"} onToggle={() => setPanel(panel === "assistant" ? null : "assistant")} />}
      {running}
      <Alerts openIncidents={driving || phone ? openIncidents : undefined} />
    </>
  );
  const openSchedule = (kind: UpcomingItem["kind"]) => {
    if (kind === "sentry") { if (hello?.user.role === "admin") setSettingsAt({ section: "sentry" }); else setPanel("sentry"); }
    else if (kind === "order") setSettingsAt({ section: "orders" });
    else setPatrolOpen({ tab: kind === "capture" ? "capture" : "routes" });
  };
  const openEntry = (e: Entry) => {
    if (e.group === "incident") setIncidentsAt({ focus: e.id });
    else if (e.group === "photo") setPhotosAt({ focus: e.id });
    else if (e.group === "drive") setDrivesAt({ focus: e.id });
    else if (e.tag === "patrol.tab.capture") setPatrolOpen({ tab: "capture", record: e.id });
    else if (e.group === "task") { setPanel(null); setTaskRecord(e); }
    else setPatrolOpen({ tab: "records", record: e.tag === "chip.sentry" ? `sentry:${e.id}` : e.tag === "chip.guard" ? `guard:${e.id}` : e.id });
  };

  const openPage = (p: Page) => { setPanel(null); goTo(p); };
  const tasks = (
    <TasksPage edit={openSchedule} open={(what) => { if (what === "patrol") setPatrolOpen({ tab: "routes" }); else setPanel(what); }}
      running={<><AssistantBar open={false} />{running}</>} />
  );
  const sidebar = <Sidebar page={page} goTo={openPage} openHealth={() => setHealthOpen(true)} openSettings={() => setSettingsAt({})} />;
  const records = <RecordsPage open={openEntry} />;
  const taskPanel = panel && panel !== "assistant";
  const taskPanelRecord = page === "records" && !panel ? taskRecord : null;

  return (
    <>
      {driving ? (
        <>
          <Windshield reversing={reversing} cameras={cameras} />
          <div className={styles.leftStack}>{banners}</div>
        </>
      ) : phone ? (
        <Phone page={page === "chat" ? "home" : page} goTo={openPage} cameras={cameras} openMap={() => setMapOpen(true)} openHealth={() => setHealthOpen(true)}
          openSettings={() => setSettingsAt({})} signIn={signIn} banners={page === "tasks" ? <Alerts openIncidents={openIncidents} /> : banners}
          assistant={hasAssistant && <PhoneChat openModels={openModels} />}>
          {page === "tasks" ? tasks : records}
        </Phone>
      ) : page === "chat" && hasAssistant ? (
        <ChatsPage side={sidebar} cameras={cameras} openMap={() => setMapOpen(true)} drive={() => openPage("drive")} openModels={openModels}
          alerts={<Alerts openIncidents={openIncidents} />} />
      ) : (
        <Shell assistant={hasAssistant && <AssistantDrawer openModels={openModels} openPage={() => openPage("chat")} />} side={sidebar}
          head={(
            <PageHead signIn={signIn} openConnect={() => setSettingsAt({ section: "robot" })}>
              {page === "home" ? <Tiles openHealth={() => setHealthOpen(true)} openTasks={() => openPage("tasks")} openIncidents={openIncidents} />
                : <h1>{t(`nav.${page}`)}</h1>}
            </PageHead>
          )}>
          {page === "tasks" ? tasks : page === "records" ? records : (
            <HomePage cameras={cameras} banners={banners} drive={() => openPage("drive")} openMap={() => setMapOpen(true)} openNext={openSchedule} />
          )}
        </Shell>
      )}
      <div className={`${styles.flash} ${flash ? styles.flashOn : ""}`} />
      {driving && (
        <TopBar goHome={() => openPage("home")} panel={panel} setPanel={setPanel} tofOn={tofOn} toggleTof={() => setTofOn(!tofOn)}
          takePhoto={takePhoto} toggleLights={toggleLights} openHealth={() => setHealthOpen(true)}
          signIn={signIn} openConnect={() => setSettingsAt({ section: "robot" })} drive={drive} compact={phone} />
      )}
      {(driving || phone) && <EStopBanner />}
      {panel === "assistant" && driving && <AssistantDrawer onClose={() => setPanel(null)} openModels={openModels} />}
      <div className={driving || phone ? undefined : styles.middle}>
        {(taskPanel || taskPanelRecord) && <div className={styles.shade} onClick={() => { setPanel(null); setTaskRecord(null); }} />}
        <ClosePanel.Provider value={() => setPanel(null)}>
          {panel === "talk" && <TalkPanel />}
          {panel === "shelf" && <ShelfPanel />}
          {panel === "follow" && <FollowPanel />}
          {panel === "guide" && <FollowPanel start="guide" />}
          {panel === "cute" && <CutePanel />}
          {panel === "find" && <FindPanel />}
          {panel === "guard" && <GuardPanel />}
          {panel === "sentry" && <SentryPanel focus={sentryFocus} openSettings={hello?.user.role === "admin" ? () => setSettingsAt({ section: "sentry" }) : undefined} />}
        </ClosePanel.Provider>
        {taskPanelRecord && (
          <ClosePanel.Provider value={() => setTaskRecord(null)}><TaskRecord entry={taskPanelRecord} /></ClosePanel.Provider>
        )}
      </div>
      <FollowEndToast />
      <GuideEndToast />
      {tofOn && driving && <TofCard />}
      {!driving ? null : compact ? (
        <div className={`${styles.cluster} ${styles.compactCluster}`}>
          {features.includes("map") ? <MiniMapCard onOpen={() => setMapOpen(true)} compact /> : <div />}
          <Gauges drive={drive} compact />
          <TouchStick drive={drive} note={keyNote} locked={!canAct || !!state?.guard} />
        </div>
      ) : (
        <div className={styles.cluster}>
          {features.includes("map") ? <MiniMapCard onOpen={() => setMapOpen(true)} /> : <div />}
          {touch ? <TouchStick drive={drive} note={keyNote} locked={!canAct || !!state?.guard} /> : <KeyPad drive={drive} note={keyNote} locked={!canAct || !!state?.guard} />}
          <Gauges drive={drive} />
        </div>
      )}
      {mapOpen && <MapModal onClose={() => setMapOpen(false)} />}
      {patrolOpen && <PatrolModal start={patrolOpen.tab} record={patrolOpen.record} onClose={() => setPatrolOpen(null)} />}
      {healthOpen && <HealthModal onClose={() => setHealthOpen(false)} />}
      {settingsAt && <SettingsModal start={settingsAt.section} signIn={signIn} onClose={() => setSettingsAt(null)} />}
      {photosAt && <PhotosModal focus={photosAt.focus} onClose={() => setPhotosAt(null)} />}
      {drivesAt && <DrivesModal focus={drivesAt.focus} onClose={() => setDrivesAt(null)} />}
      {incidentsAt && <IncidentsModal focus={incidentsAt.focus} onClose={() => setIncidentsAt(null)} />}
      {driving && <Tips drive={drive} modal={modal} onTour={setTouring} />}
    </>
  );
}
