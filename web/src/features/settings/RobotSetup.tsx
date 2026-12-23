import { useEffect, useMemo, useState } from "react";
import type { KachakaFound, KachakaTry, RobotSetup as Setup, Ros2Setup, Ros2Topic, SetupInfo } from "../../api/protocol";
import { api } from "../../api/rest";
import { useI18n } from "../../i18n";
import { useToast } from "../../ui/Toast";
import { Card, Item, NumberField, Toggle } from "./parts";
import { actions, bodyOf, cameraInfoFor, ofType, PRESETS, type Preset } from "./ros2Setup";
import s from "./settings.module.css";

type Kind = Setup["adapter"];

/** Settings > Robot: which robot the cockpit drives. Find a Kachaka or read a ROS 2 robot's topics, then save:
 *  the server writes its config file and starts again with that robot, and the page reconnects by itself. */
export function RobotSetup() {
  const { t } = useI18n();
  const [info, setInfo] = useState<SetupInfo | null>(null);
  const [kind, setKind] = useState<Kind>("kachaka");
  const [name, setName] = useState("");
  const [host, setHost] = useState("");
  const [ros2, setRos2] = useState<Ros2Setup | null>(null);
  const [phase, setPhase] = useState<"edit" | "saving" | "restarting">("edit");
  const [error, setError] = useState("");
  useEffect(() => {
    void api.setup().then((i) => {
      if (!i) return;
      setInfo(i);
      if (i.adapter === "kachaka" || i.adapter === "ros2") setKind(i.adapter);
    });
  }, []);

  const ready = kind === "mock" || (kind === "kachaka" ? !!host.trim() : !!ros2?.scan && !!ros2?.odom);
  const save = async () => {
    setPhase("saving"); setError("");
    const { saved, detail } = await api.saveRobot({
      adapter: kind, name: name.trim() || null, kachaka_host: kind === "kachaka" ? host.trim() : null,
      ros2: kind === "ros2" ? ros2 : null,
    });
    if (!saved) { setError(t("connect.saveFail", { detail })); setPhase("edit"); return; }
    setPhase("restarting");
    await backAgain();
    location.reload();
  };

  if (!info) return null;
  if (phase === "restarting") return <p className={s.lead}>{t("connect.restarting")}</p>;
  if (info.fleet) return (
    <>
      <p className={s.lead}>{t("connect.fleet")}</p>
      <p className={s.foot}>{t("connect.file", { path: info.config_path })}</p>
      <Autostart info={info.autostart} />
    </>
  );
  return (
    <>
      <p className={s.lead}>{t(info.configured ? "connect.lead" : "connect.leadDemo")}</p>
      <Card>
        <Item label={t("connect.kind")}>
          <select className="field" value={kind} aria-label={t("connect.kind")} onChange={(e) => setKind(e.target.value as Kind)}>
            <option value="kachaka">Kachaka</option>
            <option value="ros2">{t("connect.kind.ros2")}</option>
            <option value="mock">{t("connect.kind.mock")}</option>
          </select>
        </Item>
        <Item label={t("connect.name")} hint={t("connect.name.hint")}>
          <input className={`field ${s.text}`} value={name} maxLength={80} aria-label={t("connect.name")}
            placeholder={kind === "mock" ? t("connect.kind.mock") : kind === "kachaka" ? "Kachaka" : "ROS 2"}
            onChange={(e) => setName(e.target.value)} />
        </Item>
      </Card>
      {kind === "kachaka" && <KachakaPart info={info} host={host} setHost={setHost} />}
      {kind === "ros2" && <Ros2Part info={info} value={ros2} onChange={setRos2} />}
      <Card>
        <Item label={t("connect.save.hint")}>
          <button className="btn primary" disabled={!ready || phase !== "edit"} onClick={() => void save()}>
            {t("connect.save")}
          </button>
        </Item>
      </Card>
      {error && <div className={s.notice}><span>{error}</span></div>}
      <p className={s.foot}>{t("connect.file", { path: info.config_path })}</p>
      <Autostart info={info.autostart} />
    </>
  );
}

/** Whether the cockpit starts at boot, and the command that makes it (run on the server: the page does not change it). */
function Autostart({ info }: { info: SetupInfo["autostart"] }) {
  const { t } = useI18n();
  const toast = useToast();
  const copy = () => void navigator.clipboard?.writeText(info.command).then(() => toast(t("autostart.copied")));
  return (
    <>
      <h4 className={s.group}>{t("autostart.title")}</h4>
      <Card>
        <Item label={t(`autostart.${info.state}`)} hint={info.by_hand ? t("autostart.byHand") : t(`autostart.${info.state}.hint`)}
          more={info.by_hand || info.state === "unsupported" ? undefined : t(`autostart.${info.state}.hint.more`)} />
        {info.state !== "unsupported" && info.state !== "on" && !info.by_hand && (
          <Item label={t("autostart.run")} stack>
            <code className={s.cmd}>{info.command}</code>
            <button className="btn" onClick={copy}>{t("autostart.copy")}</button>
          </Item>
        )}
      </Card>
    </>
  );
}

/** Until the server has gone and come back (or 30 s have passed): it starts again a moment after it answered. */
async function backAgain() {
  const end = Date.now() + 30_000;
  let gone = false;
  await new Promise((r) => setTimeout(r, 800));
  while (Date.now() < end) {
    const up = (await api.session()) !== null;
    if (!up) gone = true;
    else if (gone || Date.now() > end - 25_000) return;
    await new Promise((r) => setTimeout(r, 700));
  }
}

function KachakaPart({ info, host, setHost }: { info: SetupInfo; host: string; setHost: (h: string) => void }) {
  const { t } = useI18n();
  const [found, setFound] = useState<KachakaFound[] | null>(null);
  const [searching, setSearching] = useState(false);
  const [tried, setTried] = useState<KachakaTry | null>(null);
  const [trying, setTrying] = useState(false);
  if (!info.kachaka_ready) {
    return <div className={s.notice}><span>{t("connect.kachaka.missing", { cmd: "pipx install 'amr-cockpit[kachaka]'" })}</span></div>;
  }
  const search = async () => {
    setSearching(true); setFound(null);
    setFound((await api.findKachakas()) ?? []);
    setSearching(false);
  };
  const test = async (h = host) => {
    if (!h.trim()) return;
    setTrying(true); setTried(null);
    setTried(await api.tryKachaka(h.trim()) ?? { ok: false, detail: "no_answer", serial: null, version: null, picture: null });
    setTrying(false);
  };
  const nets = info.networks.map((a) => a.replace(/\.\d+$/, ".0/24")).join(", ");
  return (
    <>
      <p className={s.foot}>{t("connect.kachaka.api")}</p>
      <Card>
        <Item label={t("connect.kachaka.find")} hint={searching ? t("connect.kachaka.finding", { nets }) : undefined}>
          <button className="btn" disabled={searching} onClick={() => void search()}>{t("connect.kachaka.find")}</button>
        </Item>
        {found?.length === 0 && <Item label={t("connect.kachaka.none")} />}
        {found?.map((k) => (
          <Item key={k.host} label={k.serial} hint={k.host}>
            <button className={`btn ${host === k.host ? "primary" : ""}`}
              onClick={() => { setHost(k.host); void test(k.host); }}>{t("connect.kachaka.pick")}</button>
          </Item>
        ))}
        <Item label={t("connect.kachaka.host")}>
          <span className={`${s.inline} ${s.times}`}>
            <input className={`field ${s.address}`} value={host} placeholder="192.168.1.20" aria-label={t("connect.kachaka.host")}
              onChange={(e) => { setHost(e.target.value); setTried(null); }}
              onKeyDown={(e) => { if (e.key === "Enter") void test(); }} />
            <button className="btn" disabled={!host.trim() || trying} onClick={() => void test()}>{t("connect.kachaka.try")}</button>
          </span>
        </Item>
      </Card>
      {tried && (
        <Card>
          <Item label={tried.ok ? t("connect.kachaka.ok", { serial: tried.serial ?? "", version: tried.version ?? "" })
            : t("connect.kachaka.fail")} stack={!!tried.picture}>
            {tried.picture && <img className={s.preview} src={`data:image/jpeg;base64,${tried.picture}`} alt="" />}
          </Item>
        </Card>
      )}
    </>
  );
}

function Ros2Part({ info, value, onChange }: { info: SetupInfo; value: Ros2Setup | null; onChange: (v: Ros2Setup | null) => void }) {
  const { t } = useI18n();
  const [topics, setTopics] = useState<Ros2Topic[] | null>(null);
  const [reading, setReading] = useState(false);
  const [preset, setPreset] = useState<Preset>("custom");
  const [size, setSize] = useState({ front: 0.3, rear: 0.3, width: 0.5 });
  const lists = useMemo(() => topics && {
    scan: ofType(topics, ["sensor_msgs/msg/LaserScan"]),
    odom: ofType(topics, ["nav_msgs/msg/Odometry"]),
    cmd: ofType(topics, ["geometry_msgs/msg/Twist", "geometry_msgs/msg/TwistStamped"]),
    map: ofType(topics, ["nav_msgs/msg/OccupancyGrid"]),
    nav: actions(topics, "nav2_msgs/action/NavigateToPose"),
    image: ofType(topics, ["sensor_msgs/msg/Image", "sensor_msgs/msg/CompressedImage"]),
  }, [topics]);
  if (!info.ros2_ready) {
    return <div className={s.notice}><span>{t("connect.ros2.missing", { cmd: "source /opt/ros/<distro>/setup.bash && amr-cockpit" })}</span></div>;
  }
  const read = async () => {
    setReading(true);
    const got = (await api.ros2Topics()) ?? [];
    setTopics(got);
    setReading(false);
    const first = (types: string[]) => ofType(got, types)[0];
    const pick = (types: string[], like: RegExp) => ofType(got, types).find((n) => like.test(n)) ?? first(types);
    const nav = actions(got, "nav2_msgs/action/NavigateToPose");
    const image = pick(["sensor_msgs/msg/CompressedImage", "sensor_msgs/msg/Image"], /front|color|rgb|left/i);
    onChange({
      scan: pick(["sensor_msgs/msg/LaserScan"], /^\/scan$/) ?? "", odom: pick(["nav_msgs/msg/Odometry"], /odom/) ?? "",
      cmd_vel: pick(["geometry_msgs/msg/Twist", "geometry_msgs/msg/TwistStamped"], /^\/cmd_vel$/) ?? "/cmd_vel",
      map: pick(["nav_msgs/msg/OccupancyGrid"], /^\/map$/) ?? "/map", navigate: nav.find((n) => n === "/navigate_to_pose") ?? nav[0] ?? "/navigate_to_pose",
      use_sim_time: got.some((x) => x.name === "/clock"), body: bodyOf("custom", size), lidar_fov: 360,
      front: image ? { image, info: cameraInfoFor(got, image) } : null, back: null,
    });
  };
  const set = (upd: Partial<Ros2Setup>) => value && onChange({ ...value, ...upd });
  const choose = (p: Preset) => {
    setPreset(p);
    set({ body: bodyOf(p, size), ...(p === "custom" ? {} : { lidar_fov: PRESETS[p].lidar_fov }) });
  };
  const resize = (upd: Partial<typeof size>) => { const next = { ...size, ...upd }; setSize(next); set({ body: bodyOf("custom", next) }); };
  const select = (label: string, current: string | undefined, options: string[], onPick: (v: string) => void, none?: string) => (
    <Item label={label}>
      <select className="field" value={current ?? ""} aria-label={label} onChange={(e) => onPick(e.target.value)}>
        {none ? <option value="">{none}</option> : !current && <option value="">{t("connect.ros2.pickFirst")}</option>}
        {current && !options.includes(current) && <option value={current}>{current}</option>}
        {options.map((o) => <option key={o} value={o}>{o}</option>)}
      </select>
    </Item>
  );
  const camera = (role: "front" | "back", topic: string) =>
    set({ [role]: topic ? { image: topic, info: cameraInfoFor(topics ?? [], topic) } : null });
  return (
    <>
      <Card>
        <Item label={t("connect.ros2.read")} hint={reading ? t("connect.ros2.reading") : topics?.length === 0 ? t("connect.ros2.none") : undefined}>
          <button className="btn" disabled={reading} onClick={() => void read()}>{t("connect.ros2.read")}</button>
        </Item>
      </Card>
      {value && lists && (
        <>
          <Card>
            {select(t("connect.ros2.scan"), value.scan, lists.scan, (v) => set({ scan: v }))}
            {select(t("connect.ros2.odom"), value.odom, lists.odom, (v) => set({ odom: v }))}
            {select(t("connect.ros2.cmdVel"), value.cmd_vel, lists.cmd, (v) => set({ cmd_vel: v }))}
            {select(t("connect.ros2.map"), value.map, lists.map, (v) => set({ map: v }))}
            {select(t("connect.ros2.navigate"), value.navigate, lists.nav, (v) => set({ navigate: v }))}
            {select(t("connect.ros2.front"), value.front?.image, lists.image, (v) => camera("front", v), t("connect.ros2.noCamera"))}
            {select(t("connect.ros2.back"), value.back?.image, lists.image, (v) => camera("back", v), t("connect.ros2.noCamera"))}
            <Toggle label={t("connect.ros2.simTime")} hint={t("connect.ros2.simTime.hint")} on={value.use_sim_time}
              onChange={(on) => set({ use_sim_time: on })} />
          </Card>
          <Card>
            <Item label={t("connect.ros2.body")}>
              <select className="field" value={preset} aria-label={t("connect.ros2.body")} onChange={(e) => choose(e.target.value as Preset)}>
                {Object.entries(PRESETS).map(([id, p]) => <option key={id} value={id}>{p.name}</option>)}
                <option value="custom">{t("connect.ros2.body.custom")}</option>
              </select>
            </Item>
            {preset === "custom" && (
              <>
                <Item label={t("connect.ros2.bodyFront")}>
                  <NumberField value={size.front} lo={0.05} hi={3} step={0.01} unit="m" label={t("connect.ros2.bodyFront")} onSave={(v) => resize({ front: v })} />
                </Item>
                <Item label={t("connect.ros2.bodyRear")}>
                  <NumberField value={size.rear} lo={0.05} hi={3} step={0.01} unit="m" label={t("connect.ros2.bodyRear")} onSave={(v) => resize({ rear: v })} />
                </Item>
                <Item label={t("connect.ros2.bodyWidth")}>
                  <NumberField value={size.width} lo={0.1} hi={3} step={0.01} unit="m" label={t("connect.ros2.bodyWidth")} onSave={(v) => resize({ width: v })} />
                </Item>
                <Item label={t("connect.ros2.fov")}>
                  <NumberField value={value.lidar_fov} lo={10} hi={360} step={5} unit="°" label={t("connect.ros2.fov")} onSave={(v) => set({ lidar_fov: v })} />
                </Item>
              </>
            )}
          </Card>
        </>
      )}
    </>
  );
}
