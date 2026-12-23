import { useI18n } from "../../i18n";
import { robotPose } from "../../state/poseSmoother";
import { useRobot, useStatic } from "../../state/robot";
import { guardLayers } from "../guard/GuardPanel";
import { liveStops } from "../patrol/PatrolModal";
import { useMapState } from "./mapState";
import type { MapLayers } from "./paint";

/** What a map shows of the robot now: where it is and goes, the places, zones, and what it follows or found. */
export function useLiveLayers(): (dpr: number) => MapLayers | null {
  const { t } = useI18n();
  const { state } = useRobot();
  const { map, locations, shelves } = useStatic();
  const ms = useMapState();
  const guard = guardLayers(state?.guard ?? null);
  const person = state?.follow?.target ?? state?.guide?.target;
  return (dpr) => map && ms.image ? {
    map, image: ms.image, zones: ms.zones, trail: ms.trail, route: ms.route, shelves, place: ms.place,
    locations: ms.draft ? locations.map((l) => (l.id === ms.draft!.id ? ms.draft! : l)) : locations,
    turning: ms.editing && !shelves.some((s) => s.home === ms.place),
    twin: state?.dry_run ? { pose: state.dry_run.pose, trail: state.dry_run.trail } : null,
    placesLeft: (state?.places_left ?? []).map((p) => ({ at: p.at, to: p.to, label: t("map.placeLeft", { name: p.id === "home" ? t("label.charger") : p.name }) })),
    pin: ms.pin, carrying: state?.status?.shelf,
    found: (state?.find?.found ?? []).flatMap((h) => (h.x != null && h.y != null ? [[h.x, h.y] as [number, number]] : [])),
    person: person ? [person.x, person.y] : state?.guard?.target ?? null,
    marks: guard.marks,
    pose: state?.pose ? robotPose.step(performance.now(), state.pose, state.odom) : null, labels: true, dpr,
    font: getComputedStyle(document.body).fontFamily, homeLabel: t("label.charger"),
    stops: [...liveStops(state?.patrol), ...guard.stops],
  } : null;
}
